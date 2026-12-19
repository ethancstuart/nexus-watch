#!/usr/bin/env python3
"""AI developers' official public feeds: a W7 live-refresh adapter (stdlib only).

Owner: seat "NW — AI Developments" (t4d).
Contract: BUILD-PLAN.md W7.
- fetch(log) -> bytes: the live read.
- parse(raw, read_at) -> list[item]: pure, testable offline.
- coverage(raw) -> list[row]: per-feed read health, the same shape as coverage.json sources[].

Feeds read. These are the ones the AI seat used on 29 Nov 2026; every one is
an unauthenticated GET:

| feed_id        | issuer's record                                         | time precision                       |
|----------------|---------------------------------------------------------|--------------------------------------|
| openai-news    | https://openai.com/news/rss.xml (RSS 2.0)               | instant, except 00:00:00 (date)      |
| openai-dsh     | https://deploymentsafety.openai.com/rss.xml (RSS 2.0)   | date: every item is 00:00:00 GMT     |
| deepmind-blog  | https://deepmind.google/blog/rss.xml (RSS 2.0)          | instant                              |
| google-ai-blog | https://blog.google/innovation-and-ai/technology/ai/rss/ (RSS 2.0) | instant                   |
| anthropic-news | https://www.anthropic.com/news (HTML listing; no feed seen) | date; time zone not stated       |

The raw that fetch() returns is ONE JSON bundle (UTF-8 bytes), not a single feed body.
- It holds one record per feed, with the HTTP status, the times, the sha256 of the
  body bytes and the body itself.
- The body is gzip-compressed and then base64-encoded. That is lossless, so
  unbundle() gives back every feed's bytes exactly as received.
- A feed that fails is still a record, with its read_health. Failures are never
  dropped: coverage(raw) turns each record into a coverage row. A failed feed yields
  no items, and its row says "could not read". **refresh.py must call coverage(raw).**
  Otherwise a failed feed would look quiet.
- If every feed fails, fetch() raises AllReadsFailed; the bundle is in .raw.

Item rules (BUILD-PLAN §3 envelope, plus issuer, issuer_id, provenance 'live', read_at, sample:false):
- kind FACT. The fact is that the issuer's own feed lists this entry, with this
  title and this date. The title is quoted verbatim, and claims inside it are the
  issuer's.
  - The RSS description is not stored, only hashed, so no marketing claims and no
    threat-report tradecraft are ever rendered (ARCH-INPUT §3, G8).
- The identity is (issuer, issuer_id):
  - issuer is the feed_id;
  - issuer_id is the entry's link, with any query string and fragment removed and a
    trailing "/" dropped. This is the forecast card's counting rule 2.
- time.text is the issuer's string, verbatim. A literal clock time of 00:00:00 is a
  placeholder, so prec is "date" and iso is that calendar date at T00:00:00Z
  (the precedent in events.json). Precision is only ever lowered, never invented.
- status is always "NEW" here. refresh.py assigns the real status against the last
  snapshot.
  - `fingerprint` changes when the issuer edits the entry: its title, date,
    description or categories. That is a REVISED signal.
  - **CANCEL_ON_ABSENCE is False.** An entry missing from a later read has aged out of
    the window or the feed, or was unlisted. None of these is an issuer withdrawal
    (ARCH-INPUT §2), so it must not become CANCELLED.
  - OpenAI system-card revisions do NOT change the hub feed entry (FACT, 22 Nov 2026).
    This adapter cannot see them; only the card's change log shows them.
- Each item carries `evidence_row` (the evidence.json shape) for live.json's evidence[].
  evidence_ids[0] names it.
- A link listed twice is one identity: the latest-dated entry is kept and coverage counts the duplicate.
- **Held:** an entry that the prototype's product-link guard (tools/lint_truth.py) would fail is held,
  not emitted. Examples: blog.google article paths with /products/, and titles saying "shop" or "buy".
  coverage(raw)['held'] lists each one by link, with the reason. The fix belongs to the QA seat:
  an exemption for official developer article URLs.
- relevance is a fixed per-feed ordering default. It is not a judgment of importance.
- Anthropic items carry `disclosure`: the prototype's seats run on Anthropic models (G9).
"""
import base64
import datetime as dt
import email.utils
import gzip
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ADAPTER = 'ai_feeds'
BUNDLE_VERSION = 1
USER_AGENT = 'Mozilla/5.0 (compatible; source-check/1.0)'  # generic, as in the other adapters; no name, project, email or contact
MIN_GAP_S = 1.2            # at least 1 s between GETs (W7); 1.2 s as in the research pass
TIMEOUT_S = 30
MAX_BYTES = 8 * 1024 * 1024
WINDOW_DAYS = 45           # parse() keeps entries dated within this many days before read_at
CANCEL_ON_ABSENCE = False  # absence from a feed is never a withdrawal (see the docstring)
CADENCE = 'on each local refresh (tools/refresh.py); W7 live adapter ai_feeds'

FEEDS = (
    {'feed_id': 'openai-news', 'developer': 'openai', 'label': 'OpenAI News',
     'url': 'https://openai.com/news/rss.xml', 'format': 'rss',
     'hosts': ('openai.com',), 'relevance': 0.4},
    {'feed_id': 'openai-dsh', 'developer': 'openai', 'label': 'OpenAI Deployment Safety Hub',
     'url': 'https://deploymentsafety.openai.com/rss.xml', 'format': 'rss',
     'hosts': ('deploymentsafety.openai.com', 'openai.com'), 'relevance': 0.5},
    {'feed_id': 'deepmind-blog', 'developer': 'google-deepmind', 'label': 'Google DeepMind News',
     'url': 'https://deepmind.google/blog/rss.xml', 'format': 'rss',
     'hosts': ('deepmind.google',), 'relevance': 0.4},
    {'feed_id': 'google-ai-blog', 'developer': 'google', 'label': 'Google Blog, AI',
     'url': 'https://blog.google/innovation-and-ai/technology/ai/rss/', 'format': 'rss',
     'hosts': ('blog.google',), 'relevance': 0.3},
    {'feed_id': 'anthropic-news', 'developer': 'anthropic', 'label': 'Anthropic News',
     'url': 'https://www.anthropic.com/news', 'format': 'anthropic-html',
     'hosts': ('www.anthropic.com', 'anthropic.com'), 'relevance': 0.4},
)
FEED_BY_ID = {f['feed_id']: f for f in FEEDS}
DISCLOSURE = ("This prototype's seats run on Anthropic models; this Anthropic item is "
              "reported from Anthropic's own page, not featured (ARCH-INPUT G9).")
MONTHS = {m: i for i, m in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug',
                                      'sep', 'oct', 'nov', 'dec'), 1)}


def _load_guard():
    """The prototype's own product-link guard (tools/lint_truth.py, owned by nw-codex-qa), loaded once at import.

    It fails official article URLs whose path has a /products/ segment (blog.google), and any
    URL on an item whose title says "shop", "buy" or "purchase". parse() therefore HOLDS an entry
    the guard would fail. coverage() lists each held entry by link, so nothing is dropped quietly.
    """
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'lint_truth.py')
        spec = importlib.util.spec_from_file_location('_nw_lint_truth', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.lint_document
    except Exception:  # noqa: BLE001 - without the lint there is nothing to mirror
        return None


_LINT = _load_guard()


def _guard_reason(item):
    if _LINT is None:
        return None
    probe = {k: v for k, v in item.items()}
    hits = [f for f in _LINT({'items': [probe]}, [], 'live.json') if 'product/affiliate' in str(f)]
    return 'prototype product-link guard (tools/lint_truth.py): ' + str(hits[0][2]) if hits else None


class AllReadsFailed(RuntimeError):
    """Every feed failed. `.raw` holds the bundle with each failure recorded."""

    def __init__(self, raw):
        super().__init__('ai_feeds: every feed failed; see coverage(e.raw)')
        self.raw = raw


# ---------------------------------------------------------------- fetch (live)

_last_get = [0.0]


def _utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _host_ok(url, hosts):
    p = urllib.parse.urlsplit(url)
    return p.scheme == 'https' and (p.hostname or '').lower() in hosts


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only within the feed's own hosts; otherwise stop and record it."""

    def __init__(self, hosts):
        super().__init__()
        self.hosts = hosts
        self.elsewhere = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        if not _host_ok(newurl, self.hosts):
            self.elsewhere = newurl
            return None  # urllib then raises HTTPError with the 3xx code
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _emit(log, line):
    if log is None:
        return
    if callable(log) and not hasattr(log, 'write'):
        log(line)
    elif hasattr(log, 'write'):
        log.write(line + '\n')
        if hasattr(log, 'flush'):
            log.flush()
    else:
        with open(os.fspath(log), 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


def _looks_like_challenge(body):
    head = body[:4096].lower()
    return any(m in head for m in (b'just a moment', b'cf-challenge', b'challenge-platform',
                                   b'captcha', b'attention required'))


def _get(feed, log):
    """One unauthenticated GET, at least MIN_GAP_S after the previous one. Never raises on HTTP errors."""
    wait = _last_get[0] + MIN_GAP_S - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    rec = {'feed_id': feed['feed_id'], 'url': feed['url'], 'requested_at': _utc_now(),
           'fetched_at': None, 'http_status': None, 'effective_url': None, 'content_type': None,
           'content_encoding': None, 'bytes': 0, 'sha256': None, 'read_health': None, 'note': None,
           'body_gzip_b64': None}
    redirects = _Redirects(feed['hosts'])
    # No cookie processor, no auth handler, no proxy settings from the environment.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), redirects)
    req = urllib.request.Request(feed['url'], method='GET', headers={
        'User-Agent': USER_AGENT,
        'Accept': 'application/rss+xml, application/xml;q=0.9, text/html;q=0.8, */*;q=0.5'})
    body = b''
    try:
        with opener.open(req, timeout=TIMEOUT_S) as resp:
            rec['http_status'] = resp.status
            rec['effective_url'] = resp.geturl()
            rec['content_type'] = resp.headers.get('Content-Type')
            rec['content_encoding'] = resp.headers.get('Content-Encoding')
            body = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        rec['http_status'] = e.code
        rec['effective_url'] = redirects.elsewhere or e.geturl()
        try:
            body = e.read(MAX_BYTES + 1) or b''
        except Exception:  # noqa: BLE001 - the error body is optional
            body = b''
        if redirects.elsewhere:
            rec['read_health'] = 'redirect_elsewhere'
            rec['note'] = 'redirect to an off-list host, not followed: ' + redirects.elsewhere
        else:
            rec['read_health'] = 'http_error'
            rec['note'] = f'HTTP {e.code}'
    except (urllib.error.URLError, OSError, ValueError) as e:
        rec['read_health'] = 'network_error'
        rec['note'] = type(e).__name__ + ': ' + str(getattr(e, 'reason', e))[:200]
    finally:
        _last_get[0] = time.monotonic()
    rec['fetched_at'] = _utc_now()
    if rec['content_encoding'] and rec['content_encoding'].lower() == 'gzip' and body:
        try:
            body = gzip.decompress(body)
            rec['note'] = ((rec['note'] + '; ') if rec['note'] else '') + 'server sent gzip; sha256 is of the decoded body'
        except OSError:
            rec['read_health'] = rec['read_health'] or 'parse_error'
            rec['note'] = 'Content-Encoding gzip did not decode'
    if len(body) > MAX_BYTES:
        body = body[:MAX_BYTES]
        rec['read_health'] = rec['read_health'] or 'parse_error'
        rec['note'] = f'body over {MAX_BYTES} bytes; truncated and not parsed'
    rec['bytes'] = len(body)
    rec['sha256'] = hashlib.sha256(body).hexdigest()
    rec['body_gzip_b64'] = base64.b64encode(gzip.compress(body, mtime=0)).decode('ascii')
    if rec['read_health'] is None:
        if not body.strip():
            rec['read_health'] = 'empty_body'
        elif _looks_like_challenge(body) and not body.lstrip().startswith((b'<?xml', b'<rss')):
            rec['read_health'] = 'challenge'
        else:
            rec['read_health'] = 'ok'  # parse may still downgrade it to parse_error in coverage()
    _emit(log, '\t'.join([rec['fetched_at'], 'GET', feed['url'], f"status={rec['http_status']}",
                          f"bytes={rec['bytes']}", f"sha256={rec['sha256']}",
                          f"effective={rec['effective_url']}", f"health={rec['read_health']}",
                          f'adapter={ADAPTER}'] + ([f"note={rec['note']}"] if rec['note'] else [])))
    return rec


def fetch(log, feeds=None):
    """Read every feed live, logging one line per GET to `log`.

    `log` can be a path, an open text file or a callable that takes the line.
    Returns the bundle as bytes.
    """
    reads = [_get(FEED_BY_ID[f] if isinstance(f, str) else f, log) for f in (feeds or FEEDS)]
    raw = json.dumps({'adapter': ADAPTER, 'bundle_version': BUNDLE_VERSION,
                      'user_agent': USER_AGENT, 'reads': reads}, indent=1).encode('utf-8')
    if not any(r['read_health'] == 'ok' for r in reads):
        raise AllReadsFailed(raw)
    return raw


def pack(records):
    """Build a bundle from bodies already on disk, for offline tests.

    `records` is a list of dicts: {feed_id, body: bytes, fetched_at, http_status?, effective_url?}.
    """
    reads = []
    for r in records:
        body = r['body']
        reads.append({'feed_id': r['feed_id'], 'url': FEED_BY_ID[r['feed_id']]['url'],
                      'requested_at': r.get('requested_at', r['fetched_at']), 'fetched_at': r['fetched_at'],
                      'http_status': r.get('http_status', 200), 'effective_url': r.get('effective_url'),
                      'content_type': None, 'content_encoding': None, 'bytes': len(body),
                      'sha256': hashlib.sha256(body).hexdigest(), 'read_health': r.get('read_health', 'ok'),
                      'note': r.get('note'), 'body_gzip_b64': base64.b64encode(gzip.compress(body, mtime=0)).decode('ascii')})
    return json.dumps({'adapter': ADAPTER, 'bundle_version': BUNDLE_VERSION, 'user_agent': None,
                       'reads': reads}, indent=1).encode('utf-8')


# ---------------------------------------------------------------- parse (pure)

def _load(raw):
    doc = json.loads(raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else raw)
    if not isinstance(doc, dict) or doc.get('adapter') != ADAPTER or doc.get('bundle_version') != BUNDLE_VERSION:
        raise ValueError('not an ai_feeds bundle (adapter/bundle_version mismatch)')
    return doc


def _body(rec):
    b = rec.get('body_gzip_b64')
    body = gzip.decompress(base64.b64decode(b)) if b else b''
    if rec.get('sha256') and hashlib.sha256(body).hexdigest() != rec['sha256']:
        raise ValueError(f"{rec.get('feed_id')}: body does not match its recorded sha256")
    return body


def unbundle(raw):
    """Return {feed_id: body bytes, exactly as received}."""
    return {r['feed_id']: _body(r) for r in _load(raw)['reads']}


def _iso_utc(value):
    if not isinstance(value, str):
        raise ValueError('read_at must be an ISO UTC string')
    d = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('read_at must carry a UTC offset or Z')
    return d.astimezone(dt.timezone.utc)


def _key(link):
    """Canonical issuer_id: no query string or fragment; trailing '/' dropped (card counting rule 2)."""
    p = urllib.parse.urlsplit(link.strip())
    path = p.path.rstrip('/')
    return urllib.parse.urlunsplit((p.scheme.lower(), (p.netloc or '').lower(), path, '', ''))


def _rfc2822(text):
    """Return (iso, prec, date) for an RFC 2822 date. A literal 00:00:00 is a date-only placeholder."""
    d = email.utils.parsedate_to_datetime(text)
    if d is None:
        raise ValueError('unparseable date')
    if re.search(r'\b00:00:00\b', text):
        day = d.date()  # the issuer's own calendar date, as written
        return day.isoformat() + 'T00:00:00Z', 'date', day
    if d.tzinfo is None:
        raise ValueError('date has no time zone')
    u = d.astimezone(dt.timezone.utc)
    return u.strftime('%Y-%m-%dT%H:%M:%SZ'), 'instant', u.date()


def _text(el):
    return (el.text or '').strip() if el is not None else ''


def _rss_entries(body):
    # Stdlib only (W7), so no defusedxml. A DOCTYPE (and with it any ENTITY) can appear
    # only in the prolog, before the root element's start tag, and a document that has one
    # is refused. That blocks external-entity and entity-expansion attacks before expat runs.
    root_at = re.search(rb'<(?![?!])', body)
    if root_at is None or re.search(rb'<!DOCTYPE|<!ENTITY', body[:root_at.start()], re.I):
        raise ValueError('no root element, or a DOCTYPE/ENTITY declaration (refused)')
    root = ET.fromstring(body)
    channel = root.find('channel')
    if root.tag != 'rss' or channel is None:
        raise ValueError('not RSS 2.0')
    for it in channel.findall('item'):
        yield {'title': _text(it.find('title')), 'link': _text(it.find('link')),
               'date_text': _text(it.find('pubDate')), 'description': _text(it.find('description')),
               'categories': [_text(c) for c in it.findall('category') if _text(c)],
               'guid': _text(it.find('guid')), 'row_id': None}


def _strip(fragment):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', fragment))).strip()


def _anthropic_entries(body):
    """Listing rows of www.anthropic.com/news as served (server-rendered HTML).

    Each row is an <li data-listing-row="<uuid>"> holding a link, an <h3> title, a
    /news/<category> link and a <time> date. Class names are hashed, so they are not used.
    """
    s = body.decode('utf-8', errors='replace')
    starts = [m for m in re.finditer(r'data-listing-row="([^"]+)"', s)]
    if not starts:
        raise ValueError('no data-listing-row elements (page structure changed, or script-only)')
    for i, m in enumerate(starts):
        seg = s[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(s)]
        href = re.search(r'href="(/[^"#?]*)', seg)
        title = re.search(r'<h3[^>]*>(.*?)</h3>', seg, re.S)
        when = re.search(r'<time[^>]*>([^<]+)</time>', seg)
        cat = re.search(r'href="/news/[^"]*"[^>]*>([^<]+)</a>', seg)
        desc = re.search(r'<p[^>]*>(.*?)</p>', seg, re.S)
        yield {'title': _strip(title.group(1)) if title else '',
               'link': 'https://www.anthropic.com' + href.group(1) if href else '',
               'date_text': html.unescape(when.group(1)).strip() if when else '',
               'description': _strip(desc.group(1)) if desc else '',
               'categories': [_strip(cat.group(1))] if cat else [], 'guid': '', 'row_id': m.group(1)}


def _mdy(text):
    """'Nov 9, 2026' -> (iso, 'date', date). Locale-independent."""
    m = re.fullmatch(r'([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (\d{4})', text.strip())
    if not m or m.group(1).lower() not in MONTHS:
        raise ValueError('unparseable date')
    day = dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    return day.isoformat() + 'T00:00:00Z', 'date', day


def _class_term(feed, entry):
    if entry['categories']:
        return ', '.join(entry['categories']), 'issuer category'
    if feed['feed_id'] == 'openai-dsh':
        m = re.search(r'(System Card|Model Card|Addendum)\b', entry['title'])
        if m:
            return m.group(1), 'issuer title term'
    return 'feed entry (issuer gives no class)', 'none'


def _item(feed, rec, entry, iso_value, prec, read_at):
    issuer_id = _key(entry['link'])
    h = hashlib.sha256(f"{feed['feed_id']}|{issuer_id}".encode('utf-8')).hexdigest()[:12]
    iid, evid = f"ai-lv-{feed['feed_id']}-{h}", f"ai-lv-ev-{feed['feed_id']}-{h}"
    fingerprint = hashlib.sha256(json.dumps([entry['title'], issuer_id, entry['date_text'], entry['description'],
                                             entry['categories']], ensure_ascii=False).encode('utf-8')).hexdigest()
    cls, cls_source = _class_term(feed, entry)
    src_name = feed['label'] + (' RSS' if feed['format'] == 'rss' else ' page (listing)')
    item = {
        'id': iid, 'domain': 'ai', 'kind': 'FACT', 'sample': False,
        'title': f"{feed['label']}, issuer's title: \"{entry['title']}\"",
        'so_what': None,
        'source': {'name': src_name, 'url': feed['url'], 'published': iso_value, 'fetched': rec.get('fetched_at')},
        'evidence_ids': [evid], 'status': 'NEW', 'class': cls, 'class_source': cls_source, 'class_norm': 'NOT_A_CLASS',
        'geo': {'type': 'none', 'precision': 'none'},
        'watch_keys': ['developer:' + feed['developer']], 'watch_hits': [],
        'lenses': ['all'], 'relevance': feed['relevance'],
        'time': {'text': entry['date_text'], 'iso': iso_value, 'prec': prec},
        'layer': 'none', 'issuer': feed['feed_id'], 'issuer_id': issuer_id,
        'issuer_text': entry['title'], 'link': entry['link'],
        'provenance': 'live', 'read_at': read_at, 'checked': False,
        'fingerprint': fingerprint, 'feed_sha256': rec.get('sha256'),
        'attribution_note': "Title and date are the issuer's own feed entry; any claim in the title is the issuer's.",
        'evidence_row': {
            'evidence_id': evid, 'source': src_name, 'issuer': feed['label'], 'url': feed['url'],
            'item_url': entry['link'], 'published_at': iso_value, 'published_prec': prec,
            'published_text': entry['date_text'], 'fetched_at': rec.get('fetched_at'), 'read_health': 'ok',
            'sha256_received': rec.get('sha256'), 'quote': entry['title'], 'figure': None, 'kind': 'FACT',
            'confidence': 'high',
            'does_not_show': "Anything beyond the feed entry: the linked page's content, any capability, any independent measurement.",
            'raw_file': None, 'raw_feed_id': feed['feed_id'], 'sample': False, 'title': None},
    }
    if prec == 'date' and feed['format'] != 'rss':
        item['time']['note'] = "The issuer's date; its time zone is not stated (UNKNOWN)."
    if entry['row_id']:
        item['issuer_row_id'] = entry['row_id']
    if feed['developer'] == 'anthropic':
        item['disclosure'] = DISCLOSURE
    return item


def _run(raw, read_at, window_days):
    doc = _load(raw)
    now = _iso_utc(read_at)
    floor = None if window_days is None else (now - dt.timedelta(days=window_days)).date()
    items, stats = [], []
    for rec in doc['reads']:
        feed = FEED_BY_ID.get(rec.get('feed_id'))
        st = {'rec': rec, 'feed': feed, 'health': rec.get('read_health'), 'note': rec.get('note'),
              'entries': 0, 'emitted': 0, 'outside_window': 0, 'skipped': 0, 'duplicates': 0,
              'held': [], 'window_from': floor.isoformat() if floor else None}
        stats.append(st)
        if feed is None:
            st['health'], st['note'] = 'parse_error', 'unknown feed_id in bundle'
            continue
        if st['health'] != 'ok':
            continue
        try:
            body = _body(rec)
            entries = list(_rss_entries(body) if feed['format'] == 'rss' else _anthropic_entries(body))
        except (ValueError, ET.ParseError, OSError) as e:
            st['health'], st['note'] = 'parse_error', f'{type(e).__name__}: {e}'[:300]
            continue
        st['entries'] = len(entries)
        dated = []
        for entry in entries:
            if not entry['title'] or not entry['link'] or not entry['date_text']:
                st['skipped'] += 1
                continue
            try:
                iso_value, prec, day = (_rfc2822 if feed['format'] == 'rss' else _mdy)(entry['date_text'])
            except (ValueError, TypeError, IndexError):
                st['skipped'] += 1
                continue
            dated.append((entry, iso_value, prec, day, _key(entry['link'])))
        # A link the issuer lists twice (OpenAI News re-used two URLs) is one identity.
        # The latest-dated entry is kept, the first on a tie, and the duplicate is counted.
        best = {}
        for n, (_e, iso_value, _p, _d, key) in enumerate(dated):
            if key not in best or iso_value > dated[best[key]][1]:
                best[key] = n
        keep = set(best.values())
        st['duplicates'] = len(dated) - len(keep)
        for n, (entry, iso_value, prec, day, _key_) in enumerate(dated):
            if n not in keep:
                continue
            if floor is not None and day < floor:
                st['outside_window'] += 1
                continue
            item = _item(feed, rec, entry, iso_value, prec, read_at)
            reason = _guard_reason(item)
            if reason:
                st['held'].append({'issuer_id': item['issuer_id'], 'issuer_text': entry['title'],
                                   'time': item['time']['iso'], 'reason': reason})
                continue
            items.append(item)
            st['emitted'] += 1
        if st['entries'] and st['skipped'] == st['entries']:
            st['health'], st['note'] = 'parse_error', 'no entry had a title, link and parseable date'
    return items, stats


def parse(raw, read_at, window_days=WINDOW_DAYS):
    """Pure: bundle bytes plus the read time -> envelope items. No network, no clock, no files.

    Pass window_days=None to emit every entry in every feed.
    """
    return _run(raw, read_at, window_days)[0]


def coverage(raw, read_at=None, window_days=WINDOW_DAYS):
    """One coverage.json row per feed, failures included ("could not read" is never quiet)."""
    stats = _run(raw, read_at or _load(raw)['reads'][0].get('fetched_at') or '1970-01-01T00:00:00Z', window_days)[1]
    rows = []
    for st in stats:
        rec, feed = st['rec'], st['feed'] or {}
        ok = st['health'] == 'ok'
        note = (f"{st['entries']} entries in the feed; {st['emitted']} emitted "
                f"(dated on or after {st['window_from']}); {st['outside_window']} older; "
                f"{len(st['held'])} held by the prototype's product-link guard; "
                f"{st['skipped']} skipped (no title, link or parseable date); {st['duplicates']} duplicate links."
                if ok else f"could not read: {st['note'] or st['health']}")
        rows.append({'source_id': 'ai-live-' + str(rec.get('feed_id')), 'name': feed.get('label', rec.get('feed_id')),
                     'domain': 'ai', 'url': rec.get('url'), 'last_read': rec.get('fetched_at') or rec.get('requested_at'),
                     'read_health': st['health'], 'cadence': CADENCE, 'sample': False, 'note': note,
                     'http_status': rec.get('http_status'), 'sha256_received': rec.get('sha256'),
                     'effective_url': rec.get('effective_url'), 'provenance': 'live', 'held': st['held']})
    return rows


# ---------------------------------------------------------------- command line

def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(description='ai_feeds W7 adapter')
    sub = ap.add_subparsers(dest='cmd', required=True)
    f = sub.add_parser('fetch', help='live read of every feed; writes the bundle')
    f.add_argument('out'); f.add_argument('--log', required=True)
    p = sub.add_parser('parse', help='offline: print items as JSON')
    p.add_argument('raw'); p.add_argument('read_at'); p.add_argument('--all', action='store_true')
    c = sub.add_parser('coverage', help='offline: print per-feed coverage rows')
    c.add_argument('raw'); c.add_argument('read_at')
    a = ap.parse_args(argv)
    if a.cmd == 'fetch':
        try:
            raw = fetch(a.log)
        except AllReadsFailed as e:
            raw = e.raw
        with open(a.out, 'wb') as fh:
            fh.write(raw)
        for row in coverage(raw):
            print(row['read_health'], row['http_status'], row['url'], '|', row['note'])
        return 0
    raw = open(a.raw, 'rb').read()
    out = parse(raw, a.read_at, None if a.all else WINDOW_DAYS) if a.cmd == 'parse' else coverage(raw, a.read_at)
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()
    return 0


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))
