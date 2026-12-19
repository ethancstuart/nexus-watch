"""FAA NAS status adapter (BUILD-PLAN W7; owner t4c, aviation). Standard library only.

What it reads: one unauthenticated GET of the FAA's public NAS status feed,
    https://nasstatus.faa.gov/api/airport-events            (JSON: one object per listed airport)
and turns the issuer's programme and status records into items:
    groundStop      -> "NAS status: groundStop"        (programme UUID; ATCSCC advisory link)
    groundDelay     -> "NAS status: groundDelay"       (programme UUID; ATCSCC advisory link)
    airportClosure  -> "NAS status: airportClosure"    (shape not seen in any saved raw: parsed generically)
    freeForm        -> "NAS status: freeForm (NOTAM n)" (the closure NOTAMs the feed lists; record UUID)
    arrivalDelay / departureDelay -> "NAS status: <key>" (no issuer id: key built from airport + field)
Not turned into items, by design: airportConfig (runway configuration) and deicing (outside the W7 scope).
inventory(raw) counts every non-null key so QA can see anything new the issuer adds.

Known gaps of this feed (FACT, from the 2026-11-29T21:44Z reads of both FAA endpoints):
  - Airspace Flow Programmes (e.g. FCAP93) are only in the XML feed /api/airport-status-information.
  - The JSON gives one freeForm per airport: HNL showed only NOTAM 11/428, while the XML listed 11/427 and 11/428.
  - The feed is live only: past programmes are not served (history = the ATCSCC advisory archive, not this feed).
  - Whether a programme keeps its UUID when the FAA revises or extends it is UNKNOWN (not yet observed);
    `thread_key` (airport + record type) is given so refresh.py can thread revisions either way.
  - freeForm record ids held across the 21:44Z (29 Nov) and 02:54Z (30 Nov) reads for all four standing NOTAMs
    (HNL, LAS, LAX, SAN); no groundStop or groundDelay was listed at 02:54Z, so their id behaviour is untested.

Interface (W7, same conventions as usgs.py / nws.py):
  fetch(log) -> bytes          the live read; >= 1 s between GETs (1.5 s used), HTTPS only, redirects never followed,
                               no cookies, keys, accounts or personal data; generic User-Agent. Every GET is logged.
                               `log` is a callable taking one line, a file path to append to, or None (stderr).
                               Raises FetchError on anything but HTTP 200 with a body (after logging it).
  parse(raw, read_at) -> list  pure: no network, no clock, no files. Raises ValueError on a body that is not the
                               expected JSON list (refresh.py records that as read_health parse_error).

Item: the §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, checked false, and one
`evidence_row` (its id is in evidence_ids) for refresh.py to add to evidence.json. Issuer times are verbatim:
time.text is "<issuer field> <issuer value>"; all scalar issuer fields are kept as given in `issuer_fields`.
No durations or intervals are computed (ARCH §4). status is "NEW"; refresh.py assigns NEW / REVISED vN /
CANCELLED / EXPIRED by (issuer, issuer_id) against the last snapshot. watch_hits is left empty: gen_mock.py
recomputes it from watch_keys ("airport:<code>") against watch.json. Business phone numbers in NOTAM text are
replaced by "[phone removed]" (text_scrub_note says so). Airport points are the issuer's latitude/longitude for the
airport (a public place), so precision is public_place, not issuer_point. No aircraft or flight is tracked.
`fingerprint` (W8-03) is set explicitly, so refresh.py uses it instead of its fallback hash: sha256 (first 16 hex)
of issuer content only (record type, airport, issuer_id, the airport's name/latitude/longitude as given, and
issuer_fields). Read-time values (read_at, as_read, source.fetched, the evidence row, and a read-time fallback
`time`) and the whole-raw sha256 are left out, so an identical reread keeps its status and only an issuer change
to this record makes a REVISED vN.

CLI: python3 -I faa_nas.py fetch <out.raw> [<log.txt>]   one live read, saved (refuses to overwrite)
     python3 -I faa_nas.py parse <raw> <read_at>          parse a saved raw offline, print items as JSON
     python3 -I faa_nas.py selftest [<raw>]               offline checks on the saved test raw
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ISSUER = "faa_nas"
ISSUER_NAME = "FAA NAS status"
ENDPOINT = "https://nasstatus.faa.gov/api/airport-events"
UA = "Mozilla/5.0 (compatible; source-check/1.0)"  # generic; no name, project, email or contact
GAP_S = 1.5
TIMEOUT_S = 60
_last_end = [0.0]

HANDLED = ("groundStop", "groundDelay", "airportClosure", "freeForm", "arrivalDelay", "departureDelay")
IGNORED = ("airportConfig", "deicing")
META = ("airportId", "airportLongName", "latitude", "longitude")
SHORT = {"groundStop": "gs", "groundDelay": "gdp", "airportClosure": "clsd", "freeForm": "ntm",
         "arrivalDelay": "arr", "departureDelay": "dep"}
ORDER = {k: i for i, k in enumerate(HANDLED)}
RELEVANCE = {"groundStop": 0.6, "groundDelay": 0.5, "airportClosure": 0.5, "freeForm": 0.1,
             "arrivalDelay": 0.3, "departureDelay": 0.3}
LENSES_PROGRAMME = ["all", "travel", "risk"]
LENSES_STATUS = ["all", "travel"]
PHONE_RE = re.compile(r"(?<!\d)(?:\(\d{3}\)\s?|\d{3}[-.\s])\d{3}[-.\s]\d{4}(?!\d)")
NOTAM_RE = re.compile(r"^!(?P<loc>[A-Z0-9]{3,4})\s+(?P<num>\d{2}/\d{3,4})\s*")
ADV_TITLE_RE = re.compile(r"^(ATCSCC ADVZY \d+)\b")
TEST_RAW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata",
                        "faa_nas-airport-events-2026-11-29T214418Z.json")
TEST_READ_AT = "2026-11-29T21:44:18Z"


class FetchError(Exception):
    def __init__(self, url, status, detail=""):
        super().__init__(f"{url} -> {status} {detail}".strip())
        self.url, self.status, self.detail = url, status, detail


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect is recorded as a failed read, never followed


def _utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit(log, line):
    if callable(log):
        log(line)
    elif log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    else:
        print(line, file=sys.stderr)


def fetch(log):
    wait = GAP_S - (time.monotonic() - _last_end[0])
    if wait > 0:
        time.sleep(wait)
    ts = _utc_now()
    req = urllib.request.Request(ENDPOINT, method="GET", headers={"User-Agent": UA, "Accept": "application/json"})
    status, body, ctype, err = None, b"", "", ""
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=TIMEOUT_S) as r:
            status, ctype, body = r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        status, ctype = e.code, (e.headers.get("Content-Type", "") if e.headers else "")
        loc = e.headers.get("Location") if e.headers else None
        err = f"Location={loc}" if loc else ""
    except Exception as e:  # network error: logged, then raised
        err = f"ERROR={type(e).__name__}: {e}"
    _last_end[0] = time.monotonic()
    sha = hashlib.sha256(body).hexdigest() if body else "-"
    _emit(log, f"{ts} GET {ENDPOINT} -> {status} {len(body)} {ctype or '-'} sha256={sha} adapter={ISSUER}"
          + (f" {err}" if err else ""))
    if status != 200 or not body.strip():
        raise FetchError(ENDPOINT, status, err or ("empty body" if status == 200 else ""))
    return body


# ---------- parse (pure) ----------
def _iso(v):
    """The issuer's own timestamp as ISO UTC, or None. Format conversion only; never a guessed zone."""
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        d = dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        return None
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scrub(s):
    if not isinstance(s, str):
        return s, False
    out = PHONE_RE.sub("[phone removed]", s)
    return out, out != s


def _scalar(v):
    return v is None or isinstance(v, (str, int, float, bool))


def _fields(rec):
    """Issuer fields verbatim: scalars, lists of scalars, and one level of all-scalar objects (dotted keys)."""
    out, skipped, scrubbed = {}, [], False
    for k, v in rec.items():
        if isinstance(v, str):
            out[k], hit = _scrub(v)
            scrubbed |= hit
        elif _scalar(v):
            out[k] = v
        elif isinstance(v, list) and all(_scalar(x) for x in v):
            out[k] = list(v)
        elif isinstance(v, dict) and all(_scalar(x) for x in v.values()):
            for k2, v2 in v.items():
                out[f"{k}.{k2}"], hit = _scrub(v2)
                scrubbed |= bool(hit)
        else:
            skipped.append(k)
    return out, skipped, scrubbed


def _time(rec, fields, read_at):
    for f in fields:
        v = rec.get(f)
        if _iso(v):
            return {"text": f"{f} {v}", "iso": _iso(v), "prec": "instant"}
    return {"text": f"no issuer time in this record; read at {read_at}", "iso": read_at, "prec": "instant"}


def _advisory(url):
    if not isinstance(url, str) or not url.strip():
        return None
    p = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qs(p.query, keep_blank_values=True)
    one = lambda k: (q.get(k) or [None])[0]
    advn, adv_date, title, title_date = one("advn"), one("adv_date"), one("title"), one("titleDate")
    m = ADV_TITLE_RE.match(title or "")
    out = {"issuer_url": url, "advn": advn, "adv_date": adv_date, "title": title,
           "label": f"{m.group(1)}, {title_date}" if (m and title_date) else (title or None)}
    if (p.scheme in ("http", "https") and p.netloc in ("www.fly.faa.gov", "fly.faa.gov")
            and advn and adv_date and re.fullmatch(r"\d{1,4}", advn) and re.fullmatch(r"\d{8}", adv_date)):
        out["url"] = f"https://www.fly.faa.gov/adv/adv_otherdis?adv_date={adv_date}&advn={advn}"
        out["url_note"] = ("Same advisory on the HTTPS path without .jsp; the issuer's .jsp link redirects "
                           "to plain HTTP.")
    return out


def _geo(entry, apt):
    try:
        lat, lon = float(entry.get("latitude")), float(entry.get("longitude"))
    except (TypeError, ValueError):
        return {"type": "none", "precision": "none", "label": apt, "note": "no coordinates in the issuer record"}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return {"type": "none", "precision": "none", "label": apt, "note": "issuer coordinates out of range"}
    return {"type": "point", "coords": [lon, lat], "precision": "public_place", "label": apt,
            "coord_source": "FAA NAS status airport-events latitude/longitude for the airport"}


def _q(s):
    return f'"{s}"'


def _title(key, apt, rec, adv, notam):
    if key in ("groundStop", "groundDelay"):
        word = "ground stop" if key == "groundStop" else "ground delay programme"
        t = f"{apt} {word}"
        if rec.get("impactingCondition"):
            t += f": {_q(rec['impactingCondition'])}"
        if adv and adv.get("label"):
            t += f" ({adv['label']})"
        if rec.get("endTime"):
            t += f"; endTime {rec['endTime']} (issuer)"
        return t
    if key in ("arrivalDelay", "departureDelay"):
        ad = rec.get("arrivalDeparture") if isinstance(rec.get("arrivalDeparture"), dict) else {}
        t = f"{apt} {'arrival' if key == 'arrivalDelay' else 'departure'} delays"
        if ad.get("min") and ad.get("max"):
            t += f": {_q(ad['min'])} to {_q(ad['max'])}"
        if ad.get("trend"):
            t += f", trend {_q(ad['trend'])}"
        if rec.get("reason"):
            t += f"; reason {_q(_scrub(rec['reason'])[0])}"
        return t
    text = next((rec.get(k) for k in ("simpleText", "text", "reason", "notamText") if isinstance(rec.get(k), str)
                 and rec.get(k).strip()), None)
    text = _scrub(text)[0] if text else None
    if key == "freeForm":
        body = NOTAM_RE.sub("", text, count=1) if text else None
        t = f"{apt} NOTAM {notam}" if notam else f"{apt} NAS status free-form notice"
        return t + (f": {_q(body)}" if body else "")
    return f"{apt} airport closure (NAS status airportClosure)" + (f": {_q(text)}" if text else "")


def _as_read_label(read_at):
    return f"listed in FAA NAS status at {read_at[:16]}Z (as read)" if _iso(read_at) else f"read at {read_at}"


def _fingerprint(key, apt, iid, entry, fields):
    """Issuer content only (W8-03): nothing here depends on read_at or on other airports in the same raw."""
    basis = {"record": key, "airport": apt, "issuer_id": iid,
             "airport_meta": {k: entry.get(k) for k in ("airportLongName", "latitude", "longitude")},
             "issuer_fields": fields}
    return hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def parse(raw, read_at):
    if not _iso(read_at):
        raise ValueError(f"read_at is not an ISO UTC timestamp: {read_at!r}")
    data = raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")
    sha = hashlib.sha256(data).hexdigest()
    if not data.strip():
        raise ValueError("empty body")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"not JSON: {e}") from None
    if not isinstance(doc, list):
        raise ValueError("expected a JSON list of airport objects")
    items, used = [], set()
    for n, entry in enumerate(doc):
        if not isinstance(entry, dict) or not isinstance(entry.get("airportId"), str) or not entry["airportId"].strip():
            raise ValueError(f"entry {n}: not an airport object with an airportId")
        apt = entry["airportId"].strip()
        geo = _geo(entry, apt)
        for key in HANDLED:
            rec = entry.get(key)
            if rec is None:
                continue
            if not isinstance(rec, dict):
                raise ValueError(f"{apt}.{key}: expected an object")
            rid = rec.get("id") if isinstance(rec.get("id"), str) and rec.get("id").strip() else None
            fields, skipped, scrubbed = _fields(rec)
            adv = _advisory(rec.get("advisoryUrl")) if key in ("groundStop", "groundDelay") else None
            m = NOTAM_RE.match(rec.get("simpleText") or "") if key == "freeForm" else None
            notam = m.group("num") if m else None
            title = _title(key, apt, rec, adv, notam)
            scrubbed |= "[phone removed]" in title
            if key in ("arrivalDelay", "departureDelay"):
                t = _time(rec, ("updateTime",), read_at)
                published = _iso(rec.get("updateTime"))
            else:
                t = _time(rec, ("startTime", "updatedAt", "createdAt"), read_at)
                published = _iso(rec.get("updatedAt")) or _iso(rec.get("issuedDate")) or _iso(rec.get("createdAt"))
            iid = rid or f"{apt}:{key}"
            base = f"av-nas-{SHORT[key]}-{apt}" + (f"-{rid[:8]}" if rid else "")
            item_id, k = base, 2
            while item_id in used:
                item_id, k = f"{base}-{k}", k + 1
            used.add(item_id)
            ev_id = f"ev-{item_id}"
            quote = adv["title"] if adv and adv.get("title") else (fields.get("simpleText") or fields.get("reason"))
            ev = {"evidence_id": ev_id, "source_id": "av-src-faa-nas-events", "issuer": "FAA",
                  "title": f"NAS status airport-events: {apt} {key} (JSON, as read)", "url": ENDPOINT,
                  "published_at": published, "published_prec": "instant" if published else None,
                  "published_text": t["text"], "fetched_at": read_at, "read_health": "ok",
                  "sha256_received": sha, "raw_file": None, "quote": quote, "figure": None, "kind": "FACT",
                  "confidence": "high",
                  "does_not_show": ("What happened before or after this read (the feed is live only); flights or "
                                    "aircraft (none are tracked); durations (none are computed)."),
                  "sample": False}
            item = {
                "id": item_id, "domain": "aviation", "kind": "FACT", "sample": False, "checked": False,
                "title": title, "so_what": None,
                "source": {"name": ISSUER_NAME, "url": ENDPOINT, "published": published, "fetched": read_at},
                "evidence_ids": [ev_id], "evidence_row": ev,
                "status": "NEW",
                "status_note": "refresh.py assigns NEW / REVISED vN / CANCELLED / EXPIRED against the last snapshot",
                "class": f"NAS status: {key}" + (f" (NOTAM {notam})" if notam else ""),
                "geo": geo, "watch_keys": [f"airport:{apt}"], "watch_hits": [],
                "lenses": list(LENSES_PROGRAMME if key in ("groundStop", "groundDelay", "airportClosure")
                               else LENSES_STATUS),
                "relevance": RELEVANCE[key], "time": t, "layer": "airport",
                "airport": apt, "airport_name": entry.get("airportLongName"),
                "issuer": ISSUER, "issuer_id": iid, "thread_key": f"{apt}:{key}",
                "issuer_fields": fields,
                "fingerprint": _fingerprint(key, apt, iid, entry, fields),
                "provenance": "live", "read_at": read_at,
                "as_read": {"at": read_at, "label": _as_read_label(read_at)},
            }
            if not rid:
                item["issuer_id_note"] = "the issuer gives no record id here; built from airport and field"
            if skipped:
                item["issuer_fields_skipped"] = sorted(skipped)
            if adv:
                item["advisory"] = adv
            if scrubbed:
                item["text_scrub_note"] = "Business phone numbers in the issuer text are replaced by [phone removed]."
            items.append(item)
    items.sort(key=lambda i: (ORDER[i["thread_key"].split(":", 1)[1]], i["airport"], i["id"]))
    return items


def inventory(raw):
    """Counts of non-null keys per airport object, split into handled / ignored / meta / unhandled. Pure."""
    doc = json.loads((raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")).decode("utf-8"))
    counts = {}
    for entry in doc if isinstance(doc, list) else []:
        for k, v in (entry.items() if isinstance(entry, dict) else []):
            if v is not None:
                counts[k] = counts.get(k, 0) + 1
    group = lambda ks: {k: counts[k] for k in sorted(counts) if k in ks}
    return {"airports": len(doc) if isinstance(doc, list) else None, "handled": group(HANDLED),
            "ignored": group(IGNORED), "meta": group(META),
            "unhandled": {k: counts[k] for k in sorted(counts) if k not in HANDLED + IGNORED + META}}


# ---------- offline self-test (saved raw only; no network) ----------
def selftest(path=TEST_RAW, read_at=TEST_READ_AT):
    with open(path, "rb") as fh:
        raw = fh.read()
    a, b = parse(raw, read_at), parse(raw, read_at)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True), "parse is not deterministic"
    ids = [i["id"] for i in a]
    assert len(ids) == len(set(ids)), "duplicate item ids"
    keys = [(i["issuer"], i["issuer_id"]) for i in a]
    assert len(keys) == len(set(keys)), "duplicate (issuer, issuer_id)"
    blob = json.dumps(a, ensure_ascii=False)
    assert not PHONE_RE.search(blob), "a phone number survived the scrub"
    for i in a:
        assert i["sample"] is False and i["provenance"] == "live" and i["read_at"] == read_at
        assert i["evidence_ids"] == [i["evidence_row"]["evidence_id"]]
        assert i["time"]["iso"] and i["time"]["text"].split(" ", 1)[1] in json.dumps(i["issuer_fields"]) \
            or i["time"]["text"].startswith("no issuer time")
    for bad in (b"", b"   ", b"<html>maintenance</html>", b'{"a":1}', b'[{"x":1}]', b'[{"airportId":"X","groundStop":[1]}]'):
        try:
            parse(bad, read_at)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted a bad body: {bad!r}")
    assert parse(b"[]", read_at) == []
    # W8-03: an identical reread keeps every fingerprint; an issuer change moves only the changed record's.
    fp = {i["issuer_id"]: i["fingerprint"] for i in a}
    assert all(isinstance(v, str) and len(v) == 16 for v in fp.values()), "fingerprint missing"
    for later in ("2026-11-29T21:44:19Z", "2026-12-01T00:00:00Z"):
        assert {i["issuer_id"]: i["fingerprint"] for i in parse(raw, later)} == fp, f"fingerprint moved with read_at {later}"
    doc = json.loads(raw)
    gs = next(e for e in doc if (e.get("groundStop") or {}).get("id"))
    gs["groundStop"]["endTime"] = "2099-01-01T00:00:00Z"
    other = next(e for e in doc if e is not gs and e.get("departureDelay"))
    other["airportLongName"] = (other.get("airportLongName") or "") + " (edited)"
    moved = {i["issuer_id"] for i in parse(json.dumps(doc).encode("utf-8"), read_at) if fp.get(i["issuer_id"]) != i["fingerprint"]}
    assert moved == {gs["groundStop"]["id"], f"{other['airportId']}:departureDelay"}, f"unexpected fingerprint moves: {moved}"
    return a


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "fetch":
        if os.path.exists(sys.argv[2]):
            sys.exit(f"refusing to overwrite {sys.argv[2]}")
        body = fetch(sys.argv[3] if len(sys.argv) > 3 else None)
        with open(sys.argv[2], "wb") as fh:
            fh.write(body)
        print(f"saved {len(body)} bytes to {sys.argv[2]}")
    elif len(sys.argv) == 4 and sys.argv[1] == "parse":
        with open(sys.argv[2], "rb") as fh:
            print(json.dumps(parse(fh.read(), sys.argv[3]), indent=1, ensure_ascii=False))
    elif len(sys.argv) in (2, 3) and sys.argv[1] == "selftest":
        out = selftest(*(sys.argv[2:3] or [TEST_RAW]))
        with open(sys.argv[2] if len(sys.argv) == 3 else TEST_RAW, "rb") as fh:
            print(json.dumps(inventory(fh.read())))
        by = {}
        for i in out:
            by[i["class"].split(" (")[0]] = by.get(i["class"].split(" (")[0], 0) + 1
        print(f"selftest ok: {len(out)} items {json.dumps(by)}")
    else:
        sys.exit(__doc__)
