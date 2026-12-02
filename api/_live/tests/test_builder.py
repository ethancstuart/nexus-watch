import copy
import json
from pathlib import Path
import unittest
from api._live.build_edition import build_edition, load_curated

NOW = '2026-11-30T13:30:00Z'


class BuilderTests(unittest.TestCase):
    def test_snapshot_is_public_and_complete(self):
        doc = build_edition([], edition_id=NOW)
        self.assertEqual(set(doc['files']), {'domains', 'brief', 'events', 'evidence', 'links', 'coverage', 'forecasts', 'guidance', 'readiness-rules'})
        self.assertEqual(doc['meta']['contract'], 'edition/1')
        self.assertEqual(len(doc['meta']['adapters']), 7)
        self.assertTrue(all(r['health'] == 'could_not_read' for r in doc['meta']['adapters']))
        self.assertGreater(len(doc['files']['events']['events']), 50)
        def scan(value):
            if isinstance(value, dict):
                self.assertIsNot(value.get('sample'), True)
                self.assertNotIn('owner_stated', value)
                self.assertFalse(value.get('watch_hits'))
                self.assertFalse(value.get('watch_hits_detail'))
                for v in value.values(): scan(v)
            elif isinstance(value, list):
                for v in value: scan(v)
        scan(doc)
        serialized = json.dumps(doc)
        for word in ('WATCHLIST-ETHAN', 'KIT-ETHAN', 'KIT-FROM-ALFRED', 'Ethan', 'R10-SAT'):
            self.assertNotIn(word, serialized)
        ev = {x['evidence_id'] for x in doc['files']['evidence']['evidence']}
        for name, key in [('events', 'events'), ('brief', 'lines'), ('forecasts', 'forecasts')]:
            for row in doc['files'][name][key]:
                self.assertTrue(set(row['evidence_ids']).issubset(ev), row['id'])
        for f in doc['files']['forecasts']['forecasts']:
            self.assertIn(f['status'].lower(), ('registered', 'approved', 'lapsed'))
            if f['status'] != 'APPROVED':
                self.assertRegex(f['body_sha256'], '^[a-f0-9]{64}$')
            else:
                self.assertIsNone(f['body_sha256'])
                self.assertTrue(f['body_sha256_note'])

    def test_latest_successful_read_defines_window_and_failures_remain_visible(self):
        snapshots = [dict(adapter='usgs', items=[], evidence=[], coverage=[], report={
            'adapter': 'usgs', 'read_at': NOW, 'health': 'ok', 'items': 0}),
            dict(adapter='nws', items=[], evidence=[], coverage=[{
                'source_id': 'nws-failed', 'domain': 'hazards', 'read_health': 'network_error',
                'sample': False, 'last_read': '2026-11-30T14:00:00Z', 'note': 'timeout'}],
                report={'adapter': 'nws', 'read_at': '2026-11-30T14:00:00Z', 'health': 'could_not_read', 'items': 0})]
        d = build_edition(snapshots, edition_id='2026-11-30T14:01:00Z')
        self.assertEqual(d['meta']['as_of'], NOW)
        self.assertEqual(d['meta']['window']['from'], '2026-11-29T13:30:00Z')
        self.assertEqual(d['files']['brief']['lens_windows']['markets']['from'], '2026-11-23T13:30:00Z')
        self.assertGreater(d['files']['brief']['counts']['hazards']['could_not_read'], 0)

    def test_sample_or_private_input_is_rejected_before_publication(self):
        for extra in ({'sample': True}, {'owner_stated': True}, {'watch_hits': ['private-watch']}):
            curated = load_curated()
            curated['events'][0].update(extra)
            with self.assertRaises(ValueError):
                build_edition([], edition_id=NOW, curated=curated)

    def test_merge_holds_unverified_claims_and_keeps_as_read(self):
        d = build_edition([], edition_id=NOW)
        rows = {x['id']: x for x in d['files']['events']['events']}
        for held in ('ai-I9', 'ai-I13', 'mk-I03', 'mk-I04', 'av-B5', 'av-F1'):
            self.assertNotIn(held, rows)
        self.assertIn('as_read', rows['av-L1'])
        self.assertNotIn('airport_status', rows['av-L1'])
        self.assertTrue(rows['mk-I10']['title'].startswith('Nvidia announced'))
        self.assertIn('translation', rows['mk-I09']['title'])

    def test_live_kev_fields_reach_events_and_brief(self):
        from api._live.adapters import kev
        from api._live.refresh import process_read
        data = Path(__file__).parent / 'testdata'
        row = next(r for r in json.loads((data / 'manifest.json').read_text()) if r['adapter'] == 'kev')
        snapshot = process_read('kev', kev, (data / row['file']).read_bytes(), row['read_at'], {'items': {}})
        doc = build_edition([snapshot], edition_id=NOW)
        event = next(e for e in doc['files']['events']['events'] if e.get('provenance') == 'live' and e.get('patch'))
        self.assertIn('kev', event)
        self.assertEqual(event['kev']['due_date'], event['patch']['kev_due_date'])
        self.assertEqual(event['kev']['date_added'], event['patch']['kev_date_added'])
        line = next(l for l in doc['files']['brief']['lines'] if l.get('event_id') == event['id'])
        self.assertEqual(line['kev'], event['kev'])

    def test_public_connection_chains_keep_only_retained_links(self):
        doc = build_edition([], edition_id=NOW)
        links = doc['files']['links']
        ids = {l['id'] for l in links['links']}
        self.assertEqual(len(links['chains']), 4)
        self.assertTrue(all(set(c['link_ids']).issubset(ids) and c['sample'] is False for c in links['chains']))
        self.assertEqual(len(doc['files']['forecasts']['record']), 1)
