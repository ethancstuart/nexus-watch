"""USGS earthquake adapter (BUILD-PLAN W7; owner nw-readiness). Standard library only.

What it reads: the USGS ComCat FDSN event service, one unauthenticated GET:
    https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=<read-7d>&minmagnitude=2.5&orderby=time
That is every M>=2.5 event worldwide for the last 7 days. parse() then keeps two sets:
  - South Bay: M>=2.5 within 50 km of a public Manhattan Beach shore reference
    point (region-level public geography; radius 50 km);
  - worldwide: M>=5.0.
The public-region filter runs locally; the request is the worldwide catalogue.

Interface (W7):
  fetch(log) -> bytes          the live read; >= 1 s between GETs (1.5 s used); every GET is logged.
                               `log` is a callable taking one line, a file path to append to, or None (stderr).
                               Raises FetchError on anything but HTTP 200 with a body (after logging it).
  parse(raw, read_at) -> list  pure: no network, no clock, no files. read_at is the ISO UTC read time; the 7-day
                               window is measured back from it, so a saved raw always parses the same way.
                               Raises ValueError unless the body is a FeatureCollection whose 'features' is an
                               array of objects (feature_collection); a missing or null 'features' is never an
                               empty feed. An explicit [] is a valid read and returns [].

Item: the §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, and one evidence row in
`evidence_row` (its id is in `evidence_ids`) for refresh.py to add to evidence.json. Issuer times are kept verbatim:
USGS GeoJSON gives epoch milliseconds, kept as given in `issuer_time_ms` / `issuer_updated_ms`; time.text shows the
same value with its lossless UTC form. status is "NEW"; refresh.py assigns NEW / REVISED vN by (issuer, issuer_id).
watch_hits is empty; a reader can match public area keys locally in the browser.

CLI: python3 -I usgs.py fetch <out.raw> [<log.txt>]      one live read, saved
     python3 -I usgs.py parse <raw> <read_at>             parse a saved raw offline, print items as JSON
"""
import datetime as dt
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ISSUER = "usgs"
ENDPOINT = "https://earthquake.usgs.gov/fdsnws/event/1/query"
UA = "Mozilla/5.0 (compatible; source-check/1.0)"  # generic; no name, project, email or contact
GAP_S = 1.5
WINDOW_DAYS = 7
MIN_MAG_FETCH = 2.5
REGION = {"watch_id": "public-south-bay-reference", "match_key": "place:manhattan-beach", "point": (-118.41, 33.884),
          "radius_km": 50.0, "min_mag": 2.5, "label": "South Bay public reference area"}
WORLD_MIN_MAG = 5.0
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


def query_url(now_utc):
    start = (now_utc - dt.timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    return ENDPOINT + "?" + urllib.parse.urlencode(
        {"format": "geojson", "starttime": start, "minmagnitude": MIN_MAG_FETCH, "orderby": "time"})


def fetch(log):
    return _get(query_url(dt.datetime.now(dt.timezone.utc)), log, "application/geo+json, application/json")


# ---------- parse (pure) ----------
def _iso_ms(ms):
    t = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def _iso_s(ms):
    return dt.datetime.fromtimestamp(ms // 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def km_between(lon1, lat1, lon2, lat2):
    """Great-circle distance (haversine, mean Earth radius 6371.0 km)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


def _relevance(mag, regional):
    if regional:
        return 0.70 if mag >= 3.0 else 0.60
    return 0.70 if mag >= 7.0 else (0.55 if mag >= 6.0 else 0.40)


def _jtype(v):
    return {type(None): "null", dict: "object", list: "array", str: "string", bool: "boolean",
            int: "number", float: "number"}.get(type(v), type(v).__name__)


def feature_collection(raw):
    """Decode the body and check its shape (W8-04). Returns (doc, features) or raises ValueError.

    Required: a JSON object with type "FeatureCollection" and a 'features' member that is an array of objects, each
    with object-or-null 'properties' and 'geometry'. A missing, null or non-array 'features' is a failed read, never an
    empty feed: refresh.py then records the parse failure and carries the last good read as stale. Only an explicit
    empty array means "the issuer listed nothing". Messages name the shape problem only, never body content."""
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
    return doc, features


def parse(raw, read_at):
    doc, features = feature_collection(raw)
    read_dt = _parse_iso(read_at)
    floor_ms = int((read_dt - dt.timedelta(days=WINDOW_DAYS)).timestamp() * 1000)
    ceil_ms = int(read_dt.timestamp() * 1000)
    query = (doc.get("metadata") or {}).get("url")
    rlon, rlat = REGION["point"]
    items = []
    for f in features:
        p, g = f.get("properties") or {}, f.get("geometry") or {}
        mag, t_ms, eid = p.get("mag"), p.get("time"), f.get("id")
        c = g.get("coordinates") or []
        if mag is None or t_ms is None or not eid or len(c) < 2:
            continue  # no magnitude, time, id or epicentre: cannot be tested against either rule
        if not (floor_ms <= t_ms <= ceil_ms):
            continue
        lon, lat = c[0], c[1]
        depth = c[2] if len(c) > 2 else None
        d_km = km_between(rlon, rlat, lon, lat)
        regional = d_km <= REGION["radius_km"] and mag >= REGION["min_mag"]
        world = mag >= WORLD_MIN_MAG
        if not (regional or world):
            continue
        iid = f"usgs-{eid}"
        upd = p.get("updated")
        keys = ([REGION["match_key"], "region:california"] if regional else []) + ["topic:earth-wellbeing"]
        so_what = (f"{d_km:.1f} km from the {REGION['label']} point (computed here from the USGS epicentre)"
                   if regional else None)
        ev = {
            "evidence_id": f"ev-{iid}", "issuer": "USGS", "title": f"ComCat event {eid} (FDSN GeoJSON, as read)",
            "url": query, "published_at": _iso_s(upd) if upd else None, "published_prec": "instant" if upd else None,
            "published_text": f"USGS updated {upd} ms ({_iso_ms(upd)})" if upd else None,
            "fetched_at": read_at, "read_health": "ok", "sha256_received": hashlib.sha256(
                raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")).hexdigest(),
            "raw_file": None, "quote": p.get("title"),
            "figure": f"{p.get('magType')} {mag}; depth {depth} km; lat {lat}, lon {lon}; USGS status {p.get('status')}",
            "kind": "FACT", "confidence": "high", "does_not_show": "Later USGS revisions after this read", "sample": False}
        items.append({
            "id": iid, "domain": "hazards", "kind": "FACT", "sample": False,
            "title": p.get("title") or f"M {mag} - {p.get('place')}",
            "so_what": so_what,
            "source": {"name": "USGS ComCat (FDSN event service)", "url": p.get("url") or query,
                       "published": _iso_s(upd) if upd else None, "fetched": read_at},
            "evidence_ids": [ev["evidence_id"]], "evidence_row": ev,
            "status": "NEW", "class": p.get("type") or "",
            "geo": {"type": "point", "coords": [lon, lat], "precision": "issuer_point", "label": p.get("place")},
            "watch_hits": [], "watch_keys": keys,
            "lenses": ["all", "risk", "readiness"] if regional else ["all", "risk"],
            "relevance": _relevance(mag, regional),
            "time": {"text": f"origin {_iso_ms(t_ms)} (USGS time {t_ms} ms)", "iso": _iso_s(t_ms), "prec": "instant"},
            "layer": "quake", "mag": mag, "mag_type": p.get("magType"), "depth_km": depth,
            "map": {"event_id": iid, "label": p.get("title") or p.get("place"), "layer": "quake", "mag": mag},
            "issuer": ISSUER, "issuer_id": eid, "issuer_status": p.get("status"),
            "issuer_time_ms": t_ms, "issuer_updated_ms": upd, "issuer_place": p.get("place"),
            "rule_sets": (["south_bay_m2.5_50km"] if regional else []) + (["world_m5"] if world else []),
            "distance_km": round(d_km, 1) if regional else None,
            "distance_basis": f"haversine from USGS epicentre to {REGION['watch_id']} point" if regional else None,
            "provenance": "live", "read_at": read_at})
    items.sort(key=lambda i: i["issuer_time_ms"], reverse=True)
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
