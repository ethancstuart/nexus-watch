"""NWS alerts adapter (BUILD-PLAN W7; owner nw-readiness). Standard library only.

What it reads: active alerts for California (area=CA), plus all US alerts whose
NWS severity is Severe or Extreme. Both queries must complete and validate before
absence is applied. Generic User-Agent; reader-specific matching stays on-device.

Interface (W7):
  fetch(log) -> bytes          the live read; >= 1 s between GETs (1.5 s used); every GET is logged.
                               `log` is a callable taking one line, a file path to append to, or None (stderr).
                               Raises FetchError on anything but HTTP 200 with a body (after logging it).
  parse(raw, read_at) -> list  pure: no network, no clock, no files. Raises ValueError unless the body is a
                               FeatureCollection whose 'features' is an array of objects (feature_collection); a
                               missing or null 'features' is never "no alerts". An explicit [] returns [].

Item: the §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, and one evidence row in
`evidence_row` for refresh.py to add to evidence.json. Issuer times are verbatim: `issuer_times` keeps NWS's own
sent / effective / onset / expires / ends strings, with their offsets, unchanged; time.text quotes them, and
time.iso is the same instant in UTC. title is NWS's headline as given (or the event name when NWS gives no
headline); class is NWS's event name. NWS's CAP severity, certainty and urgency are kept as data in `cap`, never in
our wording. `issuer_refs` lists the earlier NWS alert ids this one updates or cancels, so refresh.py can chain
revisions by (issuer, issuer_id). Only `status: Actual` alerts are kept (Test, Exercise, System, Draft dropped).

CLI: python3 -I nws.py fetch <out.raw> [<log.txt>]       one live read, saved
     python3 -I nws.py parse <raw> <read_at>              parse a saved raw offline, print items as JSON
"""
import datetime as dt
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request

ISSUER = "nws"
URL = "https://api.weather.gov/alerts/active?area=CA"
NATIONAL_URL = "https://api.weather.gov/alerts/active?severity=Severe,Extreme"
SOURCE_NAME = "NWS: California active alerts plus US Severe/Extreme active alerts"
SCOPE = "California active alerts (area=CA), plus all US active alerts with NWS severity Severe or Extreme."
UA = "Mozilla/5.0 (compatible; source-check/1.0)"
GAP_S = 1.5
_last_end = [0.0]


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


def _get(url, log, accept):
    wait = GAP_S - (time.monotonic() - _last_end[0])
    if wait > 0:
        time.sleep(wait)
    ts = _utc_now()
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": UA, "Accept": accept})
    status, body, ctype, err = None, b"", "", ""
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=60) as r:
            status, ctype, body = r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        status, ctype = e.code, e.headers.get("Content-Type", "")
        loc = e.headers.get("Location")
        err = f"Location={loc}" if loc else ""
    except Exception as e:  # network error: logged, then raised
        err = f"ERROR={type(e).__name__}: {e}"
    _last_end[0] = time.monotonic()
    sha = hashlib.sha256(body).hexdigest() if body else "-"
    _emit(log, f"{ts} GET {url} -> {status} {len(body)} {ctype or '-'} sha256={sha} adapter={ISSUER}" + (f" {err}" if err else ""))
    if status != 200 or not body:
        raise FetchError(url, status, err or ("empty body" if status == 200 else ""))
    return body


def fetch(log):
    # Preserve each query separately so a missing/invalid half cannot mean absence.
    return json.dumps({"california": json.loads(_get(URL, log, "application/geo+json")),
                       "national": json.loads(_get(NATIONAL_URL, log, "application/geo+json"))}).encode()


# ---------- parse (pure) ----------
def _utc(s):
    """NWS ISO string with offset -> the same instant as ISO UTC (seconds). None stays None."""
    if not s:
        return None
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(urn):
    return re.sub(r"[^A-Za-z0-9]+", "-", urn.replace("urn:oid:2.49.0.1.840.0.", "")).strip("-")


def _jtype(v):
    return {type(None): "null", dict: "object", list: "array", str: "string", bool: "boolean",
            int: "number", float: "number"}.get(type(v), type(v).__name__)


def feature_collection(raw):
    """Decode the body and check its shape (W8-04). Returns (doc, features) or raises ValueError.

    Required: a JSON object with type "FeatureCollection" and a 'features' member that is an array of objects, each
    with object-or-null 'properties' and 'geometry'. A missing, null or non-array 'features' is a failed read, never
    "no active alerts": refresh.py then records the parse failure and carries the last good read as stale instead of
    expiring every active alert. Only an explicit empty array means NWS listed no active alerts for that query.
    Messages name the shape problem only, never body content."""
    doc = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    if not isinstance(doc, dict):
        raise ValueError(f"body is a JSON {_jtype(doc)}, not a GeoJSON FeatureCollection object")
    if doc.get("type") != "FeatureCollection":
        raise ValueError("not a GeoJSON FeatureCollection (type member)")
    if "features" not in doc:
        raise ValueError("FeatureCollection has no 'features' member")
    features = doc["features"]
    if not isinstance(features, list):
        raise ValueError(f"FeatureCollection 'features' is {_jtype(features)}, not an array")
    for i, f in enumerate(features):
        if not isinstance(f, dict):
            raise ValueError(f"features[{i}] is {_jtype(f)}, not an object")
        for k in ("properties", "geometry"):
            if f.get(k) is not None and not isinstance(f[k], dict):
                raise ValueError(f"features[{i}].{k} is {_jtype(f[k])}, not an object or null")
    if (doc.get("pagination") or {}).get("next"):
        raise ValueError("Incomplete NWS page; absence cannot be inferred")
    for f in features:
        p = f.get("properties")
        if f.get("type") != "Feature" or "geometry" not in f or not isinstance(p, dict):
            raise ValueError("NWS feature is missing required fields")
        if not isinstance(p.get("id") or f.get("id"), str) or not (p.get("id") or f.get("id")):
            raise ValueError("NWS alert has no identifier")
        if p.get("status") not in ("Actual", "Test", "Exercise", "System", "Draft"):
            raise ValueError("NWS alert has invalid status")
        if not isinstance(p.get("sent"), str) or not _utc(p["sent"]):
            raise ValueError("NWS alert has no sent time")
        if p["status"] != "Actual":
            continue
        if not isinstance(p.get("event"), str) or not p["event"]:
            raise ValueError("NWS alert has no event")
        if p.get("severity") not in ("Extreme", "Severe", "Moderate", "Minor", "Unknown"):
            raise ValueError("NWS alert has invalid severity")
        gc = p.get("geocode")
        if not isinstance(gc, dict) or not isinstance(gc.get("UGC"), list) or not all(isinstance(z, str) for z in gc["UGC"]):
            raise ValueError("NWS alert has invalid zone codes")
    return doc, features


def scoped_features(raw):
    doc = json.loads(raw)
    # Standalone collections support offline issuer fixtures; production fetch
    # always provides both query bodies, including explicit empty collections.
    if isinstance(doc, dict) and ("california" in doc or "national" in doc):
        if set(doc) != {"california", "national"}:
            raise ValueError("Missing NWS coverage query")
        ca = feature_collection(json.dumps(doc["california"]))[1]
        national = feature_collection(json.dumps(doc["national"]))[1]
        tagged = [(f, True) for f in ca] + [(f, False) for f in national]
    else:
        tagged = [(f, any(z.startswith("CA") for z in f["properties"].get("geocode", {}).get("UGC", [])))
                  for f in feature_collection(raw)[1]]
    kept = {}
    for f, california in tagged:
        p = f["properties"]
        if p["status"] != "Actual" or not (california or p["severity"] in ("Severe", "Extreme")):
            continue
        aid = p.get("id") or f["id"]
        if aid in kept:
            previous, was_ca = kept[aid]
            if previous != f:
                raise ValueError("Conflicting NWS alert across coverage queries")
            california = california or was_ca
        kept[aid] = (f, california)
    return list(kept.values())


def coverage(raw, read_at):
    scoped_features(raw)  # malformed content must not publish a healthy coverage row
    return [{"source_id": "live-src-nws", "name": SOURCE_NAME, "domain": "hazards",
             "url": URL, "urls": [URL, NATIONAL_URL], "last_read": read_at,
             "read_health": "ok", "cadence": "every 30 minutes", "sample": False, "note": SCOPE}]


def parse(raw, read_at):
    features = scoped_features(raw)
    sha = hashlib.sha256(raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")).hexdigest()
    items = []
    for f, california in features:
        p = f["properties"]
        aid = p.get("id") or f.get("id")
        gc = p.get("geocode") or {}
        ugc, same = gc.get("UGC") or [], gc.get("SAME") or []
        keys = ["zone:" + z for z in ugc] + (["region:california"] if california else []) + ["topic:earth-wellbeing"]
        times = {k: p.get(k) for k in ("sent", "effective", "onset", "expires", "ends")}
        ttext = "; ".join(f"{k} {v}" for k, v in times.items() if v and k in ("sent", "expires", "ends"))
        mtype = p.get("messageType")
        geom = f.get("geometry")
        geo = ({"type": "area", "coords": geom, "precision": "issuer_area", "label": p.get("areaDesc")}
               if geom and geom.get("type") in ("Polygon", "MultiPolygon") else
               {"type": "area", "precision": "issuer_area", "label": p.get("areaDesc"),
                "note": "NWS gave no polygon; the area is the listed zones: " + ", ".join(ugc)})
        iid = f"nws-{_short(aid)}"
        sender = p.get("senderName") or "National Weather Service"
        api_url = f.get("id") if str(f.get("id", "")).startswith("https://") else None
        ev = {
            "evidence_id": f"ev-{iid}", "issuer": "NWS", "title": f"{p.get('event')} ({sender}), API alert as read",
            "url": api_url, "published_at": _utc(p.get("sent")), "published_prec": "instant",
            "published_text": f"sent {p.get('sent')}", "fetched_at": read_at, "read_health": "ok",
            "sha256_received": sha, "raw_file": None, "quote": p.get("headline"),
            "figure": f"UGC {', '.join(ugc)}; messageType {mtype}",
            "kind": "FACT", "confidence": "high", "does_not_show": "Later NWS updates after this read", "sample": False}
        items.append({
            "id": iid, "domain": "hazards", "kind": "FACT", "sample": False,
            "title": p.get("headline") or p.get("event") or "NWS alert",
            "so_what": None,
            "source": {"name": sender, "url": api_url, "published": _utc(p.get("sent")), "fetched": read_at},
            "evidence_ids": [ev["evidence_id"]], "evidence_row": ev,
            "status": "CANCELLED" if mtype == "Cancel" else "NEW", "class": p.get("event") or "",
            "geo": geo, "watch_hits": [], "watch_keys": keys,
            "lenses": ["all", "travel", "risk", "readiness"],
            "relevance": 0.60,
            "time": {"text": ttext, "iso": _utc(p.get("sent")), "prec": "instant"},
            "layer": "weather",
            "issuer": ISSUER, "issuer_id": aid, "issuer_message_type": mtype,
            "issuer_refs": [r.get("identifier") for r in (p.get("references") or []) if r.get("identifier")],
            "issuer_times": times, "issuer_zones": ugc, "issuer_same": same,
            "cap": {k: p.get(k) for k in ("severity", "certainty", "urgency", "response", "category")},
            "area_desc": p.get("areaDesc"),
            "provenance": "live", "read_at": read_at})
    items.sort(key=lambda i: i["time"]["iso"], reverse=True)
    return items


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "fetch":
        body = fetch(sys.argv[3] if len(sys.argv) > 3 else None)
        with open(sys.argv[2], "wb") as fh:
            fh.write(body)
        print(f"saved {len(body)} bytes to {sys.argv[2]}")
    elif len(sys.argv) == 4 and sys.argv[1] == "parse":
        with open(sys.argv[2], "rb") as fh:
            print(json.dumps(parse(fh.read(), sys.argv[3]), indent=1, ensure_ascii=False))
    else:
        sys.exit(__doc__)
