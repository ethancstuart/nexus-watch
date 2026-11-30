import copy
from types import SimpleNamespace
import unittest
from api._live import refresh

T1 = '2026-11-30T13:00:00Z'
T2 = '2026-11-30T13:30:00Z'


def item(at=T1, **extra):
    return dict({'id': 'alert-1', 'issuer': 'nws', 'issuer_id': '1',
        'domain': 'hazards', 'kind': 'FACT', 'title': 'Warning',
        'provenance': 'live', 'sample': False, 'read_at': at,
        'geo': {'type': 'none', 'precision': 'none'},
        'evidence_ids': ['ev-1'], 'evidence_row': {'evidence_id': 'ev-1'},
        'time': {'iso': '2026-11-30T12:00:00Z', 'text': 'issuer time verbatim'},
        'as_read': {'at': at}, 'source': {'fetched': at}}, **extra)


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.state = {'items': {}}

    def run_read(self, items, name='nws', at=T1, **kwargs):
        mod = SimpleNamespace(parse=lambda raw, read_at: items)
        return refresh.process_read(name, mod, b'[]', at, self.state, **kwargs)

    def test_read_time_and_as_read_do_not_increment_revision(self):
        self.assertEqual(self.run_read([item()])['items'][0]['status'], 'NEW')
        self.assertEqual(self.run_read([item(T2)], at=T2)['items'][0]['status'], 'NEW')
        self.assertEqual(self.run_read([item(T2, title='Changed')], at=T2)['items'][0]['status'], 'REVISED v2')

    def test_parser_change_is_not_issuer_revision(self):
        self.run_read([item(parser_version='1')])
        result = self.run_read([item(T2, parser_version='2', title='New parsing')], at=T2)
        self.assertEqual(result['items'][0]['status'], 'NEW')
        self.assertIn('re-baselined', result['items'][0]['revision_note'])

    def test_failed_read_carries_stale_and_never_expires(self):
        self.run_read([item()])
        result = self.run_read([], at=T2, error=TimeoutError('timeout'), stage='read')
        self.assertTrue(result['items'][0]['stale'])
        self.assertEqual(result['items'][0]['status'], 'NEW')
        self.assertEqual(result['report']['health'], 'could_not_read')
        self.assertEqual(result['coverage'][0]['read_health'], 'network_error')
        self.assertEqual(self.state['items']['nws|1']['last_seen'], T1)

    def test_successful_absence_expires_once_but_nonactive_feed_ages_out(self):
        self.run_read([item()])
        self.assertEqual(self.run_read([], at=T2)['items'][0]['status'], 'EXPIRED')
        self.assertEqual(self.run_read([], at=T2)['items'], [])
        self.run_read([item()], name='usgs')
        self.assertEqual(self.run_read([], name='usgs', at=T2)['items'], [])

    def test_explicit_cancel_and_reappearance_reset_version(self):
        self.run_read([item()])
        self.assertEqual(self.run_read([item(T2, status='CANCELLED')], at=T2)['items'][0]['status'], 'CANCELLED')
        self.assertEqual(self.run_read([item(T2)], at=T2)['items'][0]['status'], 'NEW')

    def test_rejected_record_and_coverage_error_keep_last_good(self):
        self.run_read([item()])
        result = self.run_read([item(T2, sample=True)], at=T2)
        self.assertTrue(result['items'][0]['stale'])
        self.assertEqual(result['report']['health'], 'degraded')
        mod = SimpleNamespace(parse=lambda *args: [], coverage=lambda *args: 1/0)
        result = refresh.process_read('nws', mod, b'[]', T2, self.state)
        self.assertTrue(result['items'][0]['stale'])

    def test_partial_bundle_failure_only_carries_affected_issuer(self):
        self.run_read([item(issuer='good'), item(id='alert-2', issuer='bad')], name='ai_feeds')
        mod = SimpleNamespace(parse=lambda *args: [], coverage=lambda *args: [
            {'source_id': 'ai-live-bad', 'read_health': 'http_error'}])
        result = refresh.process_read('ai_feeds', mod, b'[]', T2, self.state)
        self.assertEqual([x['issuer'] for x in result['items']], ['bad'])
        self.assertTrue(result['items'][0]['stale'])
        self.assertEqual(result['report']['health'], 'degraded')
