"""Scheduled issuer reads followed by atomic edition publication."""
from datetime import datetime, timezone
import hashlib
import importlib
import queue
import re
import threading
import time

from .build_edition import build_edition
from .db import Database
from .refresh import now_iso, process_read

FETCH_BUDGET_SECONDS = 220


def fetch_one(name):
    """No state writes here; exception text and HTTP log URLs are never published."""
    result = {'adapter': name, 'module': None, 'raw': None, 'read_at': now_iso(),
              'error': None, 'stage': None, 'http_status': None}
    def log(line):
        status = re.search(r'\bGET\b.*? -> (\d{3})\b', str(line))
        if status:
            result['http_status'] = int(status.group(1))
    try:
        result['module'] = importlib.import_module('.adapters.' + name, __package__)
    except Exception as exc:
        result.update(error=exc, stage='load')
        return result
    try:
        raw = result['module'].fetch(log)
        result['raw'] = raw.encode('utf-8') if isinstance(raw, str) else raw
    except Exception as exc:
        result.update(error=exc, stage='read', raw=getattr(exc, 'raw', None),
                      http_status=getattr(exc, 'code', result['http_status']))
    return result


def fetch_all(names):
    """Bound the whole read phase, leaving 80 seconds to build and commit.

    Adapters keep their own request spacing and timeouts. Daemon readers only
    return issuer bytes: late results cannot mutate state or publish editions.
    """
    finished = queue.Queue()
    started = now_iso()
    def read(name):
        finished.put(fetch_one(name))
    for name in names:
        threading.Thread(target=read, args=(name,), daemon=True).start()
    deadline, results = time.monotonic() + FETCH_BUDGET_SECONDS, {}
    while len(results) < len(names):
        try:
            result = finished.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            break
        results[result['adapter']] = result
    for name in names:
        results.setdefault(name, {'adapter': name, 'module': None, 'raw': None,
            'read_at': started, 'error': TimeoutError('Read budget exceeded'), 'stage': 'read', 'http_status': None})
    return [results[name] for name in names]


def publish(outcomes, *, store=None, edition_id=None):
    store = store or Database()
    edition_id = edition_id or datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    with store.transaction() as tx:
        state = tx.load_state()
        snapshots = {s['report']['adapter']: s for s in tx.load_snapshots()}
        for outcome in outcomes:
            name, at = outcome['adapter'], outcome['read_at']
            previous = snapshots.get(name, {}).get('report', {})
            if previous.get('read_at') and previous['read_at'] >= at:
                continue  # A later overlapping invocation already committed.
            raw = outcome.get('raw')
            ref = ('live-read:' + name + ':' + at + ':' + hashlib.sha256(raw).hexdigest()) if raw is not None else None
            snapshot = process_read(name, outcome['module'], raw, at, state,
                error=outcome.get('error'), stage=outcome.get('stage'), raw_ref=ref)
            successful_reads = [r.get('last_read') for r in snapshot['coverage']
                                if r.get('read_health') in ('ok', 'unchanged') and r.get('last_read')]
            snapshot['report']['last_success_at'] = (
                at if snapshot['report']['health'] == 'ok' else
                max(successful_reads) if successful_reads else previous.get('last_success_at'))
            snapshots[name] = snapshot
            tx.insert_read(outcome, snapshot)
        edition = build_edition(list(snapshots.values()), edition_id=edition_id)
        tx.save_state(state)
        tx.insert_edition(edition)
        tx.retain()
    return {'edition_id': edition['meta']['edition_id'], 'as_of': edition['meta']['as_of'],
            'adapters': edition['meta']['adapters']}


def run(names):
    return publish(fetch_all(names))
