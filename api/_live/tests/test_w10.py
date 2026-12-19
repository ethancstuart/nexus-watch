"""W10 regressions: issuer failures, public scope, corrections and counts."""
import copy
import importlib
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from api._live.adapters import nws, fedreg
from api._live.build_edition import build_edition, load_curated
from api._live.refresh import process_read
from api._live.tests.test_refresh import item, T1, T2

DATA = Path(__file__).parent / 'testdata'


def saved(name):
    row = next(r for r in json.loads((DATA / 'manifest.json').read_text()) if r['adapter'] == name)
    return json.loads((DATA / row['file']).read_bytes()), row['read_at']


def encoded(doc):
    return json.dumps(doc).encode()


def collection(features):
    return {'type': 'FeatureCollection', 'features': features}


def alert(id='alert', zone='CAZ001', severity='Moderate', status='Actual'):
    return {'type': 'Feature', 'id': 'https://api.weather.gov/alerts/' + id, 'geometry': None,
            'properties': {'id': id, 'sent': '2026-11-30T12:00:00Z', 'status': status,
                'event': 'Weather warning', 'severity': severity, 'messageType': 'Alert',
                'geocode': {'UGC': [zone], 'SAME': []}}}


class IssuerValidationTests(unittest.TestCase):
    def test_malformed_records_preserve_last_good_through_reducer(self):
        for name, array in [('nws', 'features'), ('usgs', 'features'), ('kev', 'vulnerabilities')]:
            mod = importlib.import_module('api._live.adapters.' + name)
            good, at = saved(name)
            mutations = [{}, {array: None}, {**good, array: [{}]}, {**good, array: good[array] + [{}]}]
            first = copy.deepcopy(good[array][0])
            if name == 'kev':
                first.pop('dateAdded')
            elif name == 'nws':
                first['properties'].pop('sent')
            else:
                first['geometry']['coordinates'] = [None, 34]
            mutations.append({**good, array: [first]})
            for bad in mutations:
                with self.subTest(adapter=name, bad=str(bad)[:60]):
                    state = {'items': {}}
                    process_read(name, mod, encoded(good), at, state)
                    before = copy.deepcopy(state)
                    result = process_read(name, mod, encoded(bad), T2, state)
                    self.assertEqual(result['report']['health'], 'could_not_read')
                    self.assertEqual(state, before)
                    self.assertTrue(result['items'])
                    self.assertTrue(all(i['stale'] and i['status'] != 'EXPIRED' for i in result['items']))
                    self.assertTrue(all(r['health'] == 'could_not_read' for r in result['coverage']))

    def test_valid_empty_and_test_exclusions_are_not_errors(self):
        for name, body in [('nws', collection([])), ('usgs', collection([])), ('kev', {'vulnerabilities': []})]:
            mod = importlib.import_module('api._live.adapters.' + name)
            r = process_read(name, mod, encoded(body), T1, {'items': {}})
            self.assertEqual(r['report']['health'], 'ok')
            self.assertEqual(r['items'], [])
        for status in ('Test', 'Exercise', 'System', 'Draft'):
            self.assertEqual(nws.parse(encoded(collection([alert(status=status)])), T1), [])


class NwsScopeTests(unittest.TestCase):
    def test_public_union_and_issuer_zone_keys(self):
        features = [alert('north-ca'), alert('tx-severe', 'TXC001', 'Severe'),
                    alert('ny-extreme', 'NYZ001', 'Extreme'), alert('tx-moderate', 'TXC001')]
        rows = nws.parse(encoded(collection(features)), T1)
        self.assertEqual({r['issuer_id'] for r in rows}, {'north-ca', 'tx-severe', 'ny-extreme'})
        for row in rows:
            self.assertIn('zone:' + row['issuer_zones'][0], row['watch_keys'])
            self.assertEqual('region:california' in row['watch_keys'], row['issuer_id'] == 'north-ca')

    def test_fetch_uses_public_queries_and_deduplicates_overlap(self):
        ca = alert('ca', 'CAZ001', 'Severe')
        with patch.object(nws, '_get', side_effect=[encoded(collection([ca])), encoded(collection([ca, alert('tx', 'TXC001', 'Extreme')]))]) as get:
            raw = nws.fetch(None)
        urls = [c.args[0] for c in get.call_args_list]
        self.assertEqual(urls, ['https://api.weather.gov/alerts/active?area=CA',
                                'https://api.weather.gov/alerts/active?severity=Severe,Extreme'])
        self.assertEqual(len(nws.parse(raw, T1)), 2)
        self.assertNotIn('zone=', ' '.join(urls))
        result = process_read('nws', nws, raw, T1, {'items': {}})
        scope = json.dumps(result['coverage'])
        for word in ('California', 'Severe', 'Extreme'):
            self.assertIn(word, scope)
        self.assertEqual(nws.UA, 'Mozilla/5.0 (compatible; source-check/1.0)')

    def test_one_missing_scope_or_incomplete_page_fails_entire_read(self):
        for body in ({'california': collection([])},
                     {'california': collection([]), 'national': collection([{}])},
                     {**collection([]), 'pagination': {'next': 'https://api.weather.gov/next'}}):
            with self.assertRaises(ValueError):
                nws.parse(encoded(body), T1)


class EditionRegressionTests(unittest.TestCase):
    def test_curated_identity_never_suppresses_live_revision_terminal_or_stale(self):
        good, at = saved('kev')
        mod = importlib.import_module('api._live.adapters.kev')
        state = {'items': {}}
        process_read('kev', mod, encoded(good), at, state)
        curated = load_curated()
        historical = next(e for e in curated['events'] if e['id'] == 'cy-E3')
        next(v for v in good['vulnerabilities'] if v['cveID'] == historical['issuer_id'])['dueDate'] = '2026-12-31'
        revised = process_read('kev', mod, encoded(good), T2, state)
        target = next(i for i in revised['items'] if i['issuer_id'] == historical['issuer_id'])
        self.assertEqual(target['status'], 'REVISED v2')
        failed = process_read('kev', mod, None, T2, state, error=TimeoutError(), stage='read')
        terminal = copy.deepcopy(revised)
        next(i for i in terminal['items'] if i['id'] == target['id'])['status'] = 'CANCELLED'
        for snapshot, status, stale in [(revised, 'REVISED v2', False), (terminal, 'CANCELLED', False), (failed, 'REVISED v2', True)]:
            doc = build_edition([snapshot], edition_id=T2)
            events = {e['id']: e for e in doc['files']['events']['events']}
            self.assertEqual(events['cy-E3']['patch'], historical['patch'])
            self.assertEqual(events['cy-E3']['provenance'], historical['provenance'])
            live = events[target['id']]
            self.assertEqual(live['status'], status)
            self.assertEqual(live.get('stale', False), stale)
            self.assertEqual(live['kev']['due_date'], '2026-12-31')
            line = next(l for l in doc['files']['brief']['lines'] if l.get('event_id') == live['id'])
            self.assertEqual(line['status'], status)
            self.assertEqual(line['kev']['due_date'], '2026-12-31')

    def test_faa_membership_reaches_events_brief_and_evidenced_summary(self):
        mod = importlib.import_module('api._live.adapters.faa_nas')
        good, at = saved('faa_nas')
        state = {'items': {}}
        empty_programmes = process_read('faa_nas', mod, encoded(good), at, state)
        programme = item(at, id='av-nas-gs-EWR-1234', issuer='faa_nas', issuer_id='1234',
                         domain='aviation', airport='EWR', thread_key='EWR:groundStop', status='NEW')
        for health, extra, expected in [('ok', [], False), ('ok', [programme], True),
            ('ok', [{**programme, 'stale': True}], False), ('ok', [{**programme, 'read_at': T1}], False),
            ('ok', [{**programme, 'status': 'EXPIRED'}], False),
            ('ok', [{**programme, 'status': 'CANCELLED'}], False), ('could_not_read', [programme], None)]:
            snap = copy.deepcopy(empty_programmes)
            snap['report']['health'] = health
            snap['items'].extend(extra)
            if extra: snap['evidence'].append(programme['evidence_row'])
            doc = build_edition([snap], edition_id=T2)
            e = next(e for e in doc['files']['events']['events'] if e['id'] == 'av-L1')
            self.assertEqual(e['live_check']['listed'], expected)
            self.assertEqual(e['live_check']['read_at'], at)
            line = next(l for l in doc['files']['brief']['lines'] if l.get('event_id') == 'av-L1')
            self.assertEqual(line['live_check'], e['live_check'])
            summaries = [l for l in doc['files']['brief']['lines'] if l.get('nas_listing')]
            self.assertEqual(len(summaries), 1 if health == 'ok' else 0)
            if summaries:
                summary = summaries[0]
                evidence = {e['evidence_id']: e for e in doc['files']['evidence']['evidence']}
                self.assertTrue(summary['evidence_ids'])
                self.assertEqual(summary['nas_listing']['read_at'], at)
                self.assertTrue(all(evidence[id]['fetched_at'] == at for id in summary['evidence_ids']))

    def test_stale_counts_match_real_client_after_failed_read(self):
        curated = load_curated()
        curated.update(events=[], lines=[])
        mod = SimpleNamespace(parse=lambda raw, at: [item(at, status='NEW')])
        state = {'items': {}}
        good = process_read('nws', mod, b'[]', T1, state)
        failed = process_read('nws', mod, None, T2, state, error=TimeoutError(), stage='read')
        failed['report']['last_success_at'] = T1
        for snap, expected, carried in [(good, 1, 0), (failed, 0, 1)]:
            doc = build_edition([snap], edition_id=T2, curated=curated)
            counts = doc['files']['brief']['counts']['hazards']
            self.assertEqual((counts['events'], counts['new'], counts['carried']), (expected, expected, carried))
            # Execute the actual TypeScript consumer against this generated edition.
            code = "import {parseEdition,currentItems} from './src/live/model.ts'; let s=''; for await (const c of process.stdin) s+=c; const m=parseEdition(JSON.parse(s)); console.log(JSON.stringify(Object.fromEntries(m.lenses.map(l=>[l.id,currentItems(m.events,m,l.id).filter(e=>e.domain==='hazards').length]))));"
            result = subprocess.run(['node', '--import', 'tsx', '--input-type=module', '-e', code],
                                    input=json.dumps(doc), text=True, capture_output=True, check=True)
            client = json.loads(result.stdout)
            for lens, n in client.items():
                self.assertEqual(doc['files']['brief']['counts_by_lens'][lens]['hazards']['events'], n)


class FedregFingerprintTests(unittest.TestCase):
    def test_fixed_size_page_eviction_preserves_known_thread_versions(self):
        good, at = saved('fedreg')
        state = {'items': {}}
        first = process_read('fedreg', fedreg, encoded(good), at, state)
        thread = next(i for i in first['items'] if any(v['document_number'] == '2025-19846' for v in i['revisions']))
        old = next(d for d in good['results'] if d['document_number'] == '2025-19846')
        unrelated = copy.deepcopy(good['results'][0])
        unrelated.update(document_number='2099-99999', regulation_id_numbers=['9999-ZZ99'])
        page = copy.deepcopy(good)
        page['results'] = [unrelated] + [d for d in page['results'] if d['document_number'] != old['document_number']]
        page['count'] += 1
        self.assertEqual(len(page['results']), len(good['results']))
        for data in (page, good, page):
            result = process_read('fedreg', fedreg, encoded(data), T2, state)
            self.assertEqual(result['report']['revised'], 0)
            retained = next(i for i in result['items'] if i['issuer_id'] == thread['issuer_id'])
            self.assertEqual(retained['issuer_version'], thread['issuer_version'])
        corrected = copy.deepcopy(good)
        next(d for d in corrected['results'] if d['document_number'] == old['document_number'])['title'] += ' correction'
        self.assertEqual(process_read('fedreg', fedreg, encoded(corrected), T2, state)['report']['revised'], 1)

    def test_page_changes_do_not_revise_threads_but_document_changes_do(self):
        good, at = saved('fedreg')
        state = {'items': {}}
        first = process_read('fedreg', fedreg, encoded(good), at, state)
        self.assertTrue(first['items'])
        metadata = copy.deepcopy(good)
        metadata.update(count=good['count'] + 1, description='Changed query description')
        unrelated = copy.deepcopy(good['results'][0])
        unrelated.update(document_number='2099-99999', regulation_id_numbers=['9999-ZZ99'])
        added = copy.deepcopy(metadata)
        added['results'].append(unrelated)
        for doc in (good, metadata, added, metadata):
            result = process_read('fedreg', fedreg, encoded(doc), T2, state)
            self.assertEqual(result['report']['health'], 'ok')
            self.assertEqual(result['report']['revised'], 0)
        changed = copy.deepcopy(metadata)
        changed['results'][0]['title'] += ' issuer correction'
        revised = process_read('fedreg', fedreg, encoded(changed), T2, state)
        self.assertEqual(revised['report']['revised'], 1)
        version = copy.deepcopy(changed['results'][0])
        version['document_number'] = '2099-99998'
        changed['results'].append(version)
        changed['count'] += 1
        self.assertEqual(process_read('fedreg', fedreg, encoded(changed), T2, state)['report']['revised'], 1)
