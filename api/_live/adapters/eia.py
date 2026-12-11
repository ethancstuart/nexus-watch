"""EIA adapter (W7, owner t4f): Brent spot (RBRTE, daily) and California regular retail gasoline (weekly).

Standard library only. Two functions make up the contract (BUILD-PLAN W7):

  fetch(log) -> bytes
      Two unauthenticated GETs of EIA's public "dnav" history tables, at least 1.5 s apart, each logged as one
      line. No key, account, cookie or personal data is sent; the User-Agent is generic. At most one redirect
      is followed, and only within eia.gov (EIA serves the LeafHandler URL as a 302 to the .htm table).
      Returns one byte bundle holding both pages verbatim (format below). Raises FetchError if either read
      fails (after logging it), so the caller records "could not read" rather than a quiet source. The error's
      `.partial` holds whatever was read, for diagnosis only.

  parse(raw: bytes, read_at: str) -> list[item]
      Pure: no clock, no network, no files. Accepts the bundle from fetch(), or one saved EIA leaf page on its
      own. Returns one item per series: the latest observation on the page. Raises ValueError if the page does
      not look as expected (table classes, title, release date, series id), so parser drift is never silent.

`log` may be a callable taking one line, a file-like object with .write(), a path to append to, or None (stderr).

Item: the BUILD-PLAN §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, and one evidence
row in `evidence_row` (its id is in `evidence_ids`) for refresh.py to add to evidence.json. status is "NEW";
refresh.py assigns NEW / REVISED vN by (issuer, issuer_id). watch_hits is left empty for gen_mock.py to recompute.

Identity: issuer "eia", issuer_id "<series id>:<observation date>" (the en-E1 precedent, "RBRTE:2026-11-04").
EIA publishes no revision field; its only vintage marker is the page's "Release Date". Each read emits only
each series' latest row, so a key missing from a later read means "superseded by a newer observation" (never
CANCELLED). The previous rows are carried in `metric.recent` as the issuer printed them.

Times are the issuer's own text: `time` is the page's "Release Date: M/D/YYYY" (date precision, no time zone
on the page, none assumed); `observed` is the table row label plus its weekday column, or the week's End Date.

Bundle format (bytes):
    NW-EIA-BUNDLE/1\n
    PART name=<name> url=<final url> status=<code> length=<n> sha256=<hex>\n
    <n bytes of the page, verbatim>\n
    ... (one PART per page) ...
    END\n

CLI (local checks only):
    python3 -I tools/adapters/eia.py parse <raw> <read_at>           offline; prints the items as JSON
    python3 -I tools/adapters/eia.py fetch <out_raw> <log_path>      one live read; writes the bundle
"""
import datetime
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

ADAPTER = "eia"
PARSER_VERSION = "eia-leaf-1"
UA = "Mozilla/5.0 (compatible; source-check/1.0)"
GAP_S = 1.5
TIMEOUT_S = 60
MAX_BYTES = 8 * 1024 * 1024
ALLOWED_HOSTS = ("www.eia.gov", "eia.gov")

SOURCES = (
    # name, URL, series id, frequency
    ("brent", "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=RBRTE&f=D", "RBRTE", "D"),
    ("ca_gas", "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=EMM_EPMR_PTE_SCA_DPG&f=W",
     "EMM_EPMR_PTE_SCA_DPG", "W"),
)

# Per-series presentation. Everything here is ours (labels and lenses); every number and date comes from the page.
SERIES = {
    "RBRTE": {
        "domain": "energy",
        "short": "Brent spot (EIA RBRTE)",
        "watch_keys": ["series:RBRTE"],
        "lenses": ["all", "travel", "markets", "risk"],
        "relevance": 0.6,
        "does_not_show": "Intraday prices; why the price moved; whether EIA later revises the value",
    },
    "EMM_EPMR_PTE_SCA_DPG": {
        "domain": "energy",
        "short": "California regular gasoline, retail (EIA weekly)",
        "watch_keys": ["series:EMM_EPMR_PTE_SCA_DPG", "region:california"],
        "lenses": ["all", "travel", "markets", "readiness"],
        "relevance": 0.6,
        "does_not_show": "Prices at any one station or city; why the price moved; whether EIA later revises the value",
    },
}

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
RECENT_N = 5
BUNDLE_MAGIC = b"NW-EIA-BUNDLE/1\n"


class FetchError(Exception):
    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial


# ---------------------------------------------------------------- fetch (impure)

_last_get_end = [0.0]


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit(log, line):
    if log is None:
        print(line, file=sys.stderr)
    elif callable(log):
        log(line)
    elif hasattr(log, "write"):
        log.write(line + "\n")
        if hasattr(log, "flush"):
            log.flush()
    else:
        with open(os.fspath(log), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _host_ok(url):
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and (p.hostname or "").lower() in ALLOWED_HOSTS


def _get_once(opener, url, log):
    """One logged GET, spaced at least GAP_S after the previous one. Returns (status, body, location)."""
    wait = GAP_S - (time.monotonic() - _last_get_end[0])
    if wait > 0:
        time.sleep(wait)
    ts = _utc_now()
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    status, body, ctype, loc, err = None, b"", "", "", ""
    try:
        with opener.open(req, timeout=TIMEOUT_S) as r:
            status, ctype = r.status, r.headers.get("Content-Type", "")
            body = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        status, ctype, loc = e.code, e.headers.get("Content-Type", ""), e.headers.get("Location", "") or ""
        try:
            body = e.read(MAX_BYTES + 1)
        except Exception:
            body = b""
    except Exception as e:  # timeouts, DNS, TLS, resets
        err = f"{type(e).__name__}: {e}"
    finally:
        _last_get_end[0] = time.monotonic()
    if err:
        _emit(log, f"{ts} GET {url} -> ERROR {err} adapter={ADAPTER}")
        return None, b"", ""
    sha = hashlib.sha256(body).hexdigest()
    extra = f" location={loc}" if loc else ""
    _emit(log, f"{ts} GET {url} -> {status} {len(body)} {ctype or '-'} sha256={sha} adapter={ADAPTER}{extra}")
    return status, body, loc


def _get(opener, url, log):
    """GET with at most one redirect, and only within eia.gov. Returns (final_url, status, body) or raises."""
    if not _host_ok(url):
        raise FetchError(f"refused (host not allowed): {url}")
    status, body, loc = _get_once(opener, url, log)
    if status in (301, 302, 303, 307, 308):
        nxt = urllib.parse.urljoin(url, loc)
        if not loc or not _host_ok(nxt):
            raise FetchError(f"redirect leaves eia.gov or has no Location: {url} -> {loc!r}")
        url = nxt
        status, body, loc = _get_once(opener, url, log)
        if status in (301, 302, 303, 307, 308):
            raise FetchError(f"second redirect not followed: {url} -> {loc!r}")
    if status != 200:
        raise FetchError(f"could not read {url}: status {status}")
    if len(body) > MAX_BYTES:
        raise FetchError(f"could not read {url}: body over {MAX_BYTES} bytes")
    return url, status, body


def _part(name, url, status, body):
    head = (f"PART name={name} url={url} status={status} length={len(body)} "
            f"sha256={hashlib.sha256(body).hexdigest()}\n").encode("ascii")
    return head + body + b"\n"


def fetch(log):
    opener = urllib.request.build_opener(_NoRedirect())
    parts, errors = [], []
    for name, url, _sid, _freq in SOURCES:
        try:
            final_url, status, body = _get(opener, url, log)
            parts.append(_part(name, final_url, status, body))
        except FetchError as e:
            errors.append(f"{name}: {e}")
    bundle = BUNDLE_MAGIC + b"".join(parts) + b"END\n"
    if errors:
        raise FetchError("; ".join(errors), partial=bundle)
    return bundle


# ---------------------------------------------------------------- parse (pure)

def _split_bundle(raw):
    if not raw.startswith(BUNDLE_MAGIC):
        return [{"name": None, "url": None, "status": None, "sha256": hashlib.sha256(raw).hexdigest(), "body": raw}]
    pos, parts = len(BUNDLE_MAGIC), []
    while True:
        nl = raw.find(b"\n", pos)
        if nl < 0:
            raise ValueError("bundle: truncated header")
        line = raw[pos:nl].decode("ascii")
        if line == "END":
            break
        if not line.startswith("PART "):
            raise ValueError(f"bundle: unexpected line {line[:80]!r}")
        meta = dict(kv.split("=", 1) for kv in line[5:].split(" "))
        n = int(meta["length"])
        body = raw[nl + 1:nl + 1 + n]
        if len(body) != n or raw[nl + 1 + n:nl + 2 + n] != b"\n":
            raise ValueError(f"bundle: part {meta.get('name')} is truncated")
        if hashlib.sha256(body).hexdigest() != meta["sha256"]:
            raise ValueError(f"bundle: part {meta.get('name')} fails its sha256")
        if meta.get("status") != "200":
            raise ValueError(f"bundle: part {meta.get('name')} has status {meta.get('status')}")
        parts.append({"name": meta["name"], "url": meta["url"], "status": 200, "sha256": meta["sha256"], "body": body})
        pos = nl + 2 + n
    if not parts:
        raise ValueError("bundle: no parts")
    return parts


def _clean(s):
    return html.unescape(s).replace("\xa0", " ").strip()


def _iso_date(d):
    return d.isoformat() + "T00:00:00Z"


def _mdy(text):
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if not m:
        return None
    return datetime.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))


def _series_id(page):
    ids = set(re.findall(r"hist_xls/([A-Z0-9_]+?)([dwma])\.xls", page))
    if len(ids) != 1:
        raise ValueError(f"page: expected one series id in its hist_xls link, found {sorted(ids)}")
    sid, f = ids.pop()
    return sid, f.upper()


def _rows_daily(page):
    rows = re.findall(r"(?s)<tr>\s*<td class='B6'>(.*?)</td>(.*?)</tr>", page)
    out = []
    for lab, cells in rows:
        label = _clean(lab)
        m = re.match(r"(\d{4})\s+(\w{3})-\s*(\d+)\s+to\s+", label)
        if not m:
            continue
        start = datetime.date(int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)))
        vals = re.findall(r"<td class='B3'>(.*?)</td>", cells)
        if len(vals) != 5:
            raise ValueError(f"daily table: row {label!r} has {len(vals)} value cells, expected 5")
        for k, v in enumerate(vals):
            v = _clean(v)
            if v:
                out.append({"date": start + datetime.timedelta(days=k), "value_text": v,
                            "label_text": f"{label}, {WEEKDAYS[k]}"})
    return out


def _rows_weekly(page):
    rows = re.findall(r"(?s)<tr>\s*<td class='B6'>(.*?)</td>(.*?)</tr>", page)
    out = []
    for lab, cells in rows:
        label = _clean(lab)
        m = re.match(r"(\d{4})-(\w{3})$", label)
        if not m:
            continue
        year = int(m.group(1))
        for d, v in re.findall(r"<td class='B5'>(.*?)</td>\s*<td class='B3'>(.*?)</td>", cells):
            d, v = _clean(d), _clean(v)
            if not d or not v:
                continue
            mm, dd = d.split("/")
            out.append({"date": datetime.date(year, int(mm), int(dd)), "value_text": v,
                        "label_text": f"{label}, End Date {d}"})
    return out


def _num(text):
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _money(value_text, unit):
    m = re.match(r"Dollars per (\w+)$", unit)
    return f"${value_text} per {m.group(1).lower()}" if m else f"{value_text} {unit}"


def _parse_page(part, read_at):
    page = part["body"].decode("utf-8", errors="replace")
    tm = re.search(r"(?is)<title>(.*?)</title>", page)
    if not tm:
        raise ValueError("page: no <title>")
    series_title = _clean(tm.group(1))
    um = re.search(r"\(([^()]*)\)\s*$", series_title)
    if not um:
        raise ValueError(f"page: no unit in title {series_title!r}")
    unit = um.group(1).strip()
    sid, freq = _series_id(page)
    if sid not in SERIES:
        raise ValueError(f"page: series {sid} is not one this adapter reads")
    rel = re.search(r"<td class='F2'>\s*(Release Date:\s*\d{1,2}/\d{1,2}/\d{4})\s*</td>", page)
    if not rel:
        raise ValueError("page: no 'Release Date:' line")
    release_text = rel.group(1)
    nxt = re.search(r"<td class='F2'>\s*(Next Release Date:\s*\d{1,2}/\d{1,2}/\d{4})\s*</td>", page)
    next_text = nxt.group(1) if nxt else None
    crumb = re.search(r"<p id='rlabel'>Referring Pages:</p>\s*<ul>\s*<li><a [^>]*>(.*?)</a>", page)
    class_term = _clean(crumb.group(1)) if crumb else "EIA data table"

    rows = _rows_daily(page) if freq == "D" else _rows_weekly(page)
    if not rows:
        raise ValueError(f"page {sid}: no data rows (table layout changed?)")
    dates = [r["date"] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise ValueError(f"page {sid}: rows are out of order or duplicated")
    numeric = [r for r in rows if _num(r["value_text"]) is not None]
    if not numeric:
        raise ValueError(f"page {sid}: no numeric values")
    last = numeric[-1]
    recent = [{"date": r["date"].isoformat(), "label_text": r["label_text"], "value_text": r["value_text"]}
              for r in rows[-RECENT_N:]]

    cfg = SERIES[sid]
    rel_date = _mdy(release_text)
    obs = last["date"]
    obs_txt = f"{obs.day} {obs.strftime('%b')} {obs.year}"
    url = part["url"] or next(u for _n, u, s, _f in SOURCES if s == sid)
    when = "on" if freq == "D" else "in the week ending"
    title = f"{cfg['short']}: {_money(last['value_text'], unit)} {when} {obs_txt}"
    ev_id = f"ev-eia-{sid}-{obs.isoformat()}"
    issuer_id = f"{sid}:{obs.isoformat()}"
    published = _iso_date(rel_date)
    published_text = release_text + (f"; {next_text}" if next_text else "")

    evidence = {
        "evidence_id": ev_id,
        "source_id": f"src-eia-{sid}",
        "issuer": "EIA",
        "title": f"{series_title} ({sid})",
        "url": url,
        "published_at": rel_date.isoformat(),
        "published_prec": "date",
        "published_text": published_text,
        "fetched_at": read_at,
        "read_health": "ok",
        "sha256_received": part["sha256"],
        "raw_file": None,
        "quote": None,
        "figure": f"{last['label_text']}: {last['value_text']} ({unit})",
        "kind": "FACT",
        "confidence": "high",
        "does_not_show": cfg["does_not_show"],
        "sample": False,
    }
    return {
        "id": f"eia-{sid}-{obs.isoformat()}",
        "domain": cfg["domain"],
        "kind": "FACT",
        "strength": None,
        "sample": False,
        "title": title,
        "so_what": None,
        "source": {"name": f"EIA: {series_title} ({sid})", "url": url, "published": published,
                   "fetched": read_at, "published_text": published_text},
        "evidence_ids": [ev_id],
        "evidence_row": evidence,
        "status": "NEW",
        "class": class_term,
        "geo": {"type": "none", "precision": "none"},
        "watch_hits": [],
        "watch_keys": list(cfg["watch_keys"]),
        "lenses": list(cfg["lenses"]),
        "relevance": cfg["relevance"],
        "time": {"text": release_text, "iso": published, "prec": "date"},
        "observed": {"text": last["label_text"], "iso": _iso_date(obs), "prec": "date"},
        "next_release": ({"text": next_text, "iso": _iso_date(_mdy(next_text)), "prec": "date"}
                         if next_text else None),
        "metric": {"name": series_title, "series_id": sid, "value": _num(last["value_text"]),
                   "value_text": last["value_text"], "unit": unit, "date": obs.isoformat(), "recent": recent},
        "issuer": "eia",
        "issuer_id": issuer_id,
        "provenance": "live",
        "read_at": read_at,
        "adapter": ADAPTER,
        "parser_version": PARSER_VERSION,
        "absent_means": "superseded by a newer observation; never CANCELLED",
    }


def parse(raw, read_at):
    if not isinstance(raw, (bytes, bytearray)):
        raise TypeError("parse(raw, read_at): raw must be bytes")
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", read_at or ""):
        raise ValueError(f"read_at must be ISO UTC like 2026-11-29T23:59:00Z, got {read_at!r}")
    items = [_parse_page(p, read_at) for p in _split_bundle(bytes(raw))]
    sids = [it["metric"]["series_id"] for it in items]
    if len(set(sids)) != len(sids):
        raise ValueError(f"bundle: a series appears twice: {sids}")
    return items


# ---------------------------------------------------------------- CLI

def _main(argv):
    if len(argv) == 3 and argv[0] == "parse":
        with open(argv[1], "rb") as fh:
            raw = fh.read()
        json.dump(parse(raw, argv[2]), sys.stdout, indent=1, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    if len(argv) == 3 and argv[0] == "fetch":
        try:
            raw = fetch(argv[2])
        except FetchError as e:
            print(f"could not read: {e}", file=sys.stderr)
            return 2
        with open(argv[1], "wb") as fh:
            fh.write(raw)
        print(f"wrote {argv[1]} ({len(raw)} bytes, sha256 {hashlib.sha256(raw).hexdigest()})")
        return 0
    print(__doc__, file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
