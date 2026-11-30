from contextlib import contextmanager
import copy
import gzip
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from api._live import db, worker
from api._live.tests.test_refresh import item, T1, T2


class MemoryStore:
    def __init__(self):
        self.state = {'items': {}}
        self.snapshots = []
        self.editions = []
        self.reads = []

    @contextmanager
    def transaction(self):
        before = copy.deepcopy(self.__dict__)
        try:
            yield self
        except BaseException:
            self.__dict__ = before
            raise

    def load_state(self):
        return copy.deepcopy(self.state)

    def load_snapshots(self):
        return copy.deepcopy(self.snapshots)

    def save_state(self, state):
        self.state = copy.deepcopy(state)

    def insert_read(self, outcome, snapshot):
        self.reads.append(outcome['adapter'])
        self.snapshots = [s for s in self.snapshots if s['report']['adapter'] != outcome['adapter']] + [copy.deepcopy(snapshot)]

    def insert_edition(self, body):
        self.editions.append(copy.deepcopy(body))

    def retain(self):
        pass


def outcome(at=T1, error=None):
    row = item(at)
    row.update(source={'name': 'NWS', 'url': 'https://api.weather.gov', 'published': T1, 'fetched': at},
               status='NEW', lenses=['all'], relevance=0.5, so_what=None, watch_keys=[],
               **{'class': 'Warning'})
    return {'adapter': 'nws', 'module': SimpleNamespace(parse=lambda *args: [row]),
            'raw': b'[]', 'read_at': at, 'error': error,
            'stage': 'read' if error else None, 'http_status': None if error else 200}


class WorkerTests(unittest.TestCase):
    def test_cadence_merges_all_feeds_and_preserves_last_success_on_failure(self):
        store = MemoryStore()
        worker.publish([outcome()], store=store, edition_id=T1)
        worker.publish([outcome(T2, TimeoutError('private error details'))], store=store, edition_id=T2)
        latest = store.editions[-1]
        self.assertEqual(latest['meta']['as_of'], T1)
        row = next(e for e in latest['files']['events']['events'] if e['id'] == 'alert-1')
        self.assertTrue(row['stale'])
        self.assertNotIn('private error details', json.dumps(latest))
        self.assertEqual(store.state['items']['nws|1']['last_seen'], T1)

    def test_builder_failure_rolls_back_read_and_revision(self):
        store = MemoryStore()
        with patch.object(worker, 'build_edition', side_effect=ValueError('bad edition')):
            with self.assertRaises(ValueError):
                worker.publish([outcome()], store=store, edition_id=T1)
        self.assertEqual(store.reads, [])
        self.assertEqual(store.state['items'], {})
        self.assertEqual(store.editions, [])

    def test_late_overlapping_read_does_not_replace_newer_read(self):
        store = MemoryStore()
        worker.publish([outcome(T2)], store=store, edition_id=T2)
        worker.publish([outcome(T1)], store=store, edition_id=T2)
        self.assertEqual(store.state['items']['nws|1']['last_seen'], T2)
        self.assertEqual(store.reads, ['nws'])

    def test_raw_capture_is_gzip_and_oversize_body_is_not_stored(self):
        body = b'issuer data'
        self.assertEqual(gzip.decompress(db.pack_raw(body)), body)
        with patch.object(db, 'MAX_RAW_BYTES', 4):
            self.assertIsNone(db.pack_raw(body))


class AuthTests(unittest.TestCase):
    def handler(self, cadence):
        path = Path('api/cron') / ('live-' + cadence + '.py')
        spec = importlib.util.spec_from_file_location('test_cron_' + cadence, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        instance = object.__new__(mod.handler)
        instance.wfile = io.BytesIO()
        instance.headers = {}
        instance.send_response = lambda status: setattr(instance, 'status', status)
        instance.send_header = lambda *args: None
        instance.end_headers = lambda: None
        return instance

    def test_all_routes_fail_closed_before_worker_io(self):
        for cadence in ('30m', '2h', '6h'):
            for secret, header, status in [(None, None, 500), ('', 'Bearer anything', 500),
                ('test-secret', None, 401), ('test-secret', 'Bearer wrong', 401),
                ('test-secret', 'test-secret', 401), ('test-secret', 'Bearer ☃', 401)]:
                with self.subTest(cadence=cadence, status=status):
                    h = self.handler(cadence)
                    if header is not None: h.headers['Authorization'] = header
                    env = {} if secret is None else {'CRON_SECRET': secret}
                    with patch.dict('os.environ', env, clear=True), patch.object(worker, 'run', side_effect=AssertionError('IO before auth')):
                        h.do_GET()
                    self.assertEqual(h.status, status)

    def test_authorized_route_runs_only_its_cadence(self):
        for cadence, feeds in [('30m', ('usgs', 'nws', 'faa_nas')), ('2h', ('fedreg', 'ai_feeds')), ('6h', ('kev', 'eia'))]:
            h = self.handler(cadence)
            h.headers['Authorization'] = 'Bearer test-secret'
            def run(names):
                self.assertEqual(tuple(names), feeds)
                return {'edition_id': T1}
            with patch.dict('os.environ', {'CRON_SECRET': 'test-secret'}, clear=True), patch.object(worker, 'run', side_effect=run):
                h.do_GET()
            self.assertEqual(h.status, 200)
            self.assertEqual(json.loads(h.wfile.getvalue())['edition_id'], T1)


class FullReplayTests(unittest.TestCase):
    def test_all_saved_feeds_publish_one_public_edition(self):
        import importlib
        data = Path(__file__).parent / 'testdata'
        outcomes = []
        for row in json.loads((data / 'manifest.json').read_text()):
            outcomes.append({'adapter': row['adapter'],
                'module': importlib.import_module('api._live.adapters.' + row['adapter']),
                'raw': (data / row['file']).read_bytes(), 'read_at': row['read_at'],
                'error': None, 'stage': None, 'http_status': 200})
        store = MemoryStore()
        worker.publish(outcomes, store=store, edition_id='2026-11-30T14:00:00Z')
        doc = store.editions[0]
        self.assertEqual(len(doc['meta']['adapters']), 7)
        self.assertGreater(len(doc['files']['events']['events']), 300)
        self.assertEqual(doc['meta']['as_of'], '2026-11-30T13:30:41Z')
        encoded = json.dumps(doc)
        self.assertLess(len(encoded.encode()), 4_000_000)
        self.assertFalse('w-hz-mb' in encoded, 'Private watch identifier')
        self.assertFalse('Ethan' in encoded, 'Private owner attribution')
        self.assertFalse('owner_stated' in encoded, 'Private owner fields')
        self.assertFalse(any(e.get('sample') for e in doc['files']['events']['events']))
