"""Build edition/1 from public curated inputs and persisted adapter snapshots.

Derived from prototype/tools/gen_mock.py's public merge, lens and window rules.
No sample generator, private-file loader, or browser-owned state is present.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from .refresh import DOMAIN_OF

CURATED = Path(__file__).resolve().parents[2] / 'data' / 'live' / 'curated'
PODS = ('aviation', 'ai', 'markets', 'cyber-w2', 'checked')
FILES = ('domains', 'brief', 'events', 'evidence', 'links', 'coverage', 'forecasts', 'guidance', 'readiness-rules')
PRIVATE_FIELDS = {'owner_stated', 'owner_basis', 'owner_words', 'watch_hits_detail', 'alert_rule'}


def iso(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def utc(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def assert_public(value):
    """Reject contaminated inputs before they can reach a database write."""
    if isinstance(value, dict):
        if value.get('sample') is True or value.get('owner_stated') is not None:
            raise ValueError('Non-public row in edition input')
        if value.get('watch_hits') or value.get('watch_hits_detail'):
            raise ValueError('Private watch matches in edition input')
        if PRIVATE_FIELDS.intersection(value):
            raise ValueError('Private field in edition input')
        for v in value.values():
            assert_public(v)
    elif isinstance(value, list):
        for v in value:
            assert_public(v)
    elif isinstance(value, str) and any(s in value for s in ('WATCHLIST-ETHAN', 'KIT-ETHAN', 'KIT-FROM-ALFRED')):
        raise ValueError('Private source in edition input')


def load_curated():
    """Explicit filenames only: never discover arbitrary data files."""
    out = {'events': [], 'lines': [], 'evidence': [], 'links': [], 'coverage': [], 'forecasts': [], 'chains': [], 'record': []}
    for pod in PODS:
        data = json.loads((CURATED / (pod + '.json')).read_text())
        out['events'].extend(data['items'])
        for key in ('lines', 'evidence', 'links', 'coverage', 'forecasts', 'chains', 'record'):
            out[key].extend(data.get(key, []))
    for name in ('domains', 'guidance', 'readiness-rules'):
        out[name] = json.loads((CURATED / (name + '.json')).read_text())
    return out


def in_lens(event, lens):
    name = lens['id']
    if name == 'all' or not isinstance(event.get('lenses'), list) or name in event['lenses']:
        return True
    if name == 'readiness' or lens.get('match') == 'tagged':
        return False
    return event['domain'] in lens['domains']


def build_edition(snapshots, *, edition_id, curated=None):
    curated = copy.deepcopy(curated if curated is not None else load_curated())
    snapshots = copy.deepcopy(snapshots)
    assert_public(curated)
    assert_public(snapshots)
    reports, coverage = [], curated['coverage']
    by_adapter = {s['report']['adapter']: s for s in snapshots}
    for name, domain in DOMAIN_OF.items():
        snapshot = by_adapter.get(name)
        if snapshot:
            reports.append(snapshot['report'])
            coverage.extend(snapshot['coverage'])
        else:
            reports.append({'adapter': name, 'health': 'could_not_read', 'read_at': None,
                            'items': 0, 'note': 'No read has completed yet.'})
            coverage.append({'source_id': 'live-src-' + name, 'name': name, 'domain': domain,
                'url': None, 'last_read': None, 'read_health': 'outside_retention',
                'health': 'could_not_read', 'cadence': 'scheduled live refresh', 'sample': False,
                'live': True, 'adapter': name, 'note': 'No read has completed yet.'})
    successes = [r.get('last_success_at') or (r.get('read_at') if r['health'] == 'ok' else None) for r in reports]
    successes = [s for s in successes if s]
    # On the first failed run, retain the actual curated read time, never claim
    # that a failed attempt or the build timestamp was a successful read.
    curated_reads = [e.get('fetched_at') for e in curated['evidence'] if e.get('read_health') in ('ok', 'unchanged') and e.get('fetched_at')]
    as_of = max(successes or curated_reads)
    window = {'from': iso(utc(as_of) - timedelta(hours=24)), 'to': as_of}
    events = curated['events']
    evidence = curated['evidence'] + curated['guidance']['evidence']
    identities = {(e.get('issuer'), e.get('issuer_id')): e for e in events if e.get('issuer') and e.get('issuer_id')}
    for snapshot in snapshots:
        evidence.extend(snapshot['evidence'])
        for item in snapshot['items']:
            if item.get('sample') is not False or item.get('provenance') != 'live':
                raise ValueError('Invalid live provenance')
            key = (item.get('issuer'), item.get('issuer_id'))
            if key in identities:
                identities[key]['live_seen'] = {'read_at': item['read_at'], 'status_as_read': item['status'],
                    'live_item_id': item['id'], 'stale': item.get('stale', False),
                    'note': 'Also in the live read; the checked or verified item is shown instead.'}
                continue
            item.pop('evidence_row', None)
            item.update(checked=False, verified=False, watch_hits=[])
            item.setdefault('so_what', None)
            item.setdefault('strength', None)
            item.setdefault('relevance', 0.5)
            item.setdefault('watch_keys', [])
            item['lenses'] = list(dict.fromkeys(['all'] + [l['id'] for l in curated['domains']['lenses'] if l['id'] != 'readiness' and item['domain'] in l['domains']] + item.get('lenses', [])))
            events.append(item)
    evidence = list({e['evidence_id']: e for e in evidence}.values())
    evidence_ids = {e['evidence_id'] for e in evidence}
    event_ids = set()
    for e in events:
        if e.get('sample') is not False or e.get('provenance') not in ('live', 'checked', 'verified'):
            raise ValueError('Invalid event provenance')
        if e['id'] in event_ids:
            raise ValueError('Duplicate event id')
        event_ids.add(e['id'])
        e.setdefault('so_what', None)
        if e.get('patch'):
            patch = e['patch']
            e['kev'] = {'due_date': patch.get('kev_due_date'), 'date_added': patch.get('kev_date_added'),
                        'known_ransomware': patch.get('known_ransomware'), 'cve': patch.get('cve'),
                        'evidence_id': patch.get('evidence_id')}
        if e.get('geo', {}).get('type') != 'none':
            hint = {'event_id': e['id'], 'label': e['geo'].get('label') or e['title']}
            layer = {'quake': 'quake', 'airport': 'airport', 'weather': 'warning', 'chokepoint': 'choke', 'area': 'area'}.get(e.get('layer'))
            if layer:
                hint['layer'] = layer
            for field in ('mag', 'airport_status'):
                if field in e:
                    hint[field] = e[field]
            if e.get('as_read'):
                hint.update(badge=e['as_read']['label'], as_read_at=e['as_read']['at'])
            e['map'] = hint
    lines = curated['lines']
    covered = {l.get('event_id') for l in lines}
    for e in events:
        if e['id'] in covered or e.get('brief_skip'):
            continue
        line = copy.deepcopy(e)
        line.update(id='b-' + e['id'], event_id=e['id'], section=e['domain'], text=e['title'],
                    question_id=None, geo={'type': 'none', 'precision': 'none'})
        line.pop('map', None)
        lines.append(line)
    forecasts = []
    for card in curated['forecasts']:
        if card.get('sample') is not False or card['status'].lower() not in ('registered', 'approved', 'lapsed'):
            raise ValueError('Unregistered forecast in curated inputs')
        forecasts.append(card)
    for row in events + lines + forecasts + curated['links']:
        if not set(row.get('evidence_ids', [])).issubset(evidence_ids):
            raise ValueError('Missing public evidence')
    domains, lenses = curated['domains']['domains'], curated['domains']['lenses']
    windows = {l['id']: {'from': iso(utc(as_of) - timedelta(hours=168 if l['id'] == 'markets' else 24)),
                       'to': as_of, 'hours': 168 if l['id'] == 'markets' else 24,
                       'label': 'This week' if l['id'] == 'markets' else None,
                       **({'days': 7} if l['id'] == 'markets' else {})} for l in lenses}
    counts_by_lens = {}
    for lens in lenses:
        counts_by_lens[lens['id']] = {}
        w = windows[lens['id']]
        for d in domains:
            es = [e for e in events if e['domain'] == d['id'] and in_lens(e, lens) and utc(w['from']) <= utc(e['time']['iso']) <= utc(w['to'])]
            counts_by_lens[lens['id']][d['id']] = {'events': len(es), 'new': sum(e['status'] == 'NEW' for e in es),
                'revised': sum(e['status'].startswith('REVISED') for e in es)}
    counts = copy.deepcopy(counts_by_lens['all'])
    for d in domains:
        rows = [r for r in coverage if r['domain'] == d['id']]
        d['sources'] = [{**r, 'last_read_at': r.get('last_read')} for r in rows]
        c = counts[d['id']]
        c.update(items=c['events'], real_items=c['events'], sample_items=0,
                 could_not_read=sum(r['read_health'] not in ('ok', 'unchanged') for r in rows))
    top, seen = [], set()
    for line in sorted((l for l in lines if l.get('so_what')), key=lambda l: (-l['relevance'], l['id'])):
        if line['domain'] not in seen and len(top) < 5:
            top.append(line['id'])
            seen.add(line['domain'])
    meta = {'edition_id': edition_id, 'as_of': as_of, 'window': window,
            'adapters': [{k: r.get(k) for k in ('adapter', 'health', 'read_at', 'items', 'note')} for r in reports],
            'generator': 'live-build/1', 'contract': 'edition/1'}
    file_meta = {'built_at': edition_id, 'generator': 'live-build/1', 'schema': 'data/SCHEMA.md v1.6'}
    files = {'domains': {'domains': domains, 'lenses': lenses},
        'brief': {'edition_id': utc(as_of).astimezone(ZoneInfo('America/Los_Angeles')).strftime('%Y-%m-%d'),
            'as_of': as_of, 'built_at': edition_id, 'window': {**window, 'hours': 24},
            'lens_windows': windows, 'live': {'adapters': reports}, 'top5': top,
            'counts': counts, 'counts_by_lens': counts_by_lens,
            'sections': [d['id'] for d in domains] + ['connections', 'forecasts'],
            'lines': lines, 'action_blocks': [], 'status_lines': []},
        'events': {'events': events}, 'evidence': {'evidence': evidence},
        'links': {'links': curated['links'], 'chains': curated['chains']},
        'coverage': {'sources': coverage}, 'forecasts': {'forecasts': forecasts, 'record': curated['record']},
        'guidance': curated['guidance'], 'readiness-rules': curated['readiness-rules']}
    for file in files.values():
        file['meta'] = dict(file_meta)
    result = {'meta': meta, 'files': files}
    assert_public(result)
    return result
