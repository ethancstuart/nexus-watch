#!/usr/bin/env python3
"""CISA Known Exploited Vulnerabilities (KEV) catalog: a W7 live-refresh adapter (stdlib only).

Owner: t4b ("NW — Infrastructure & Defensive Cyber"). Contract: BUILD-PLAN.md W7.
  fetch(log) -> bytes          one unauthenticated GET of CISA's public JSON feed; HTTPS only; redirects only within
                               cisa.gov; generic User-Agent (no name, project, e-mail or contact); logged to `log`.
                               `log` is a callable taking one line, a file-like object with .write(), a path, or None.
                               Raises FetchError on anything but HTTP 200 with a JSON body (after logging it).
  parse(raw, read_at) -> list  pure: no network, no clock, no files. Keeps entries whose dateAdded is within
                               WINDOW_DAYS before read_at, so a saved raw always parses the same way.

Item: the BUILD-PLAN §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, `patch`
(the Brief's patch-priority fields) and one evidence row in `evidence_row` (its id is in `evidence_ids`) for
refresh.py to add to evidence.json. status is "NEW"; refresh.py assigns NEW / REVISED vN by (issuer, issuer_id).
watch_hits is left empty for gen_mock.py to recompute from watch_keys.

What is never stored or rendered: the entry's shortDescription (it describes the weakness's mechanism) and its
notes (vendor links). Only CISA's own name for the entry, its dates and its catalog fields are used.

Identity: issuer "cisa-kev" (the checked case's precedent, cy-E3 / cy-E5), issuer_id the cveID.
Absence: KEV entries are not withdrawn by disappearing from a window; an entry older than WINDOW_DAYS simply ages
out of the parse. Absence is never a CANCELLED signal.

CLI (local checks only):
    python3 -I tools/adapters/kev.py fetch <out_raw> <log_path>   one live read; writes the raw
    python3 -I tools/adapters/kev.py parse <raw> <read_at>        offline; prints the items as JSON
"""
import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ADAPTER = "kev"
ISSUER = "cisa-kev"
PARSER_VERSION = "kev-json-1"
URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
CATALOG_PAGE = "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
UA = "Mozilla/5.0 (compatible; source-check/1.0)"  # generic; no name, project, e-mail or contact
GAP_S = 1.5
TIMEOUT_S = 60
MAX_BYTES = 16 * 1024 * 1024
ALLOWED_HOSTS = ("www.cisa.gov", "cisa.gov")
WINDOW_DAYS = 30
DOMAIN = "cyber"
SOURCE_NAME = "CISA: Known Exploited Vulnerabilities Catalog (JSON feed)"
CADENCE = "on each local refresh (tools/refresh.py); W7 live adapter kev"
PATCH_RULE = ("Lead's Security ruling (30 Nov): a watched vendor or product first; then inside the edition window, newest dateAdded "
              "first; then knownRansomwareCampaignUse \"Known\"; then dueDate, last (CISA's federal remediation date, not a deadline for "
              "the reader). Local browser matching assigns priority. Exposure is UNKNOWN until a stack and versions are declared.")
_last_get_end = [0.0]


class FetchError(Exception):
    """read_health uses the coverage vocabulary (validate_schema HEALTH), so refresh.py records the failure as the adapter saw it."""
    def __init__(self, msg, raw=b"", read_health="network_error"):
        super().__init__(msg)
        self.raw, self.read_health = raw, read_health


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit(log, line):
    if log is None:
        print(line, file=sys.stderr)
    elif callable(log) and not hasattr(log, "write"):
        log(line)
    elif hasattr(log, "write"):
        log.write(line + "\n")
        if hasattr(log, "flush"):
            log.flush()
    else:
        with open(os.fspath(log), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


class _SameSite(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
            raise urllib.error.HTTPError(newurl, code, f"redirect off {ALLOWED_HOSTS[0]} refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(log):
    """One logged GET of the KEV JSON feed, at least GAP_S after this adapter's previous GET."""
    wait = GAP_S - (time.monotonic() - _last_get_end[0])
    if wait > 0:
        time.sleep(wait)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SameSite())
    req = urllib.request.Request(URL, method="GET", headers={"User-Agent": UA, "Accept": "application/json"})
    ts, status, body, ctype, err = _utc_now(), None, b"", "", ""
    try:
        with opener.open(req, timeout=TIMEOUT_S) as r:
            status, ctype = r.status, r.headers.get("Content-Type", "")
            body = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        status, err = e.code, str(e.reason)
    except (urllib.error.URLError, OSError) as e:
        err = type(e).__name__ + ": " + str(getattr(e, "reason", e))
    finally:
        _last_get_end[0] = time.monotonic()
    sha = hashlib.sha256(body).hexdigest()
    _emit(log, "\t".join([ts, "GET", URL, f"status={status}", f"bytes={len(body)}", f"type={ctype}", f"sha256={sha}"] + ([f"error={err}"] if err else [])))
    if status != 200 or not body:
        raise FetchError(f"KEV feed: HTTP {status} {err}".strip(), body,
                         "network_error" if status is None else ("empty_body" if status == 200 else "http_error"))
    if len(body) > MAX_BYTES:
        raise FetchError("KEV feed: body larger than MAX_BYTES", b"", "parse_error")
    try:
        doc = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise FetchError(f"KEV feed: not JSON ({type(e).__name__})", body, "parse_error")
    if not isinstance(doc, dict) or not isinstance(doc.get("vulnerabilities"), list):
        raise FetchError("KEV feed: no vulnerabilities array", body, "parse_error")
    return body


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "unknown"


def _date(s):
    return isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) is not None


def parse(raw, read_at):
    """Pure: KEV entries added within WINDOW_DAYS before read_at, newest first."""
    doc = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("vulnerabilities"), list):
        raise ValueError("KEV catalog has no vulnerabilities array")
    for v in doc["vulnerabilities"]:
        if not isinstance(v, dict) or any(not isinstance(v.get(k), str) or not v[k].strip()
                for k in ("cveID", "dateAdded", "dueDate", "vulnerabilityName", "vendorProject", "product", "requiredAction")):
            raise ValueError("KEV record missing required fields")
        if not re.fullmatch(r"CVE-\d{4}-\d{4,}", v["cveID"]):
            raise ValueError("KEV record has invalid CVE identifier")
        for k in ("dateAdded", "dueDate"):
            if not _date(v[k]):
                raise ValueError("KEV record has invalid date")
            datetime.date.fromisoformat(v[k])
    sha = hashlib.sha256(raw if isinstance(raw, (bytes, bytearray)) else raw.encode("utf-8")).hexdigest()
    read_day = datetime.date.fromisoformat(read_at[:10])
    start = read_day - datetime.timedelta(days=WINDOW_DAYS)
    version, released = doc.get("catalogVersion"), doc.get("dateReleased")
    keep = []
    for v in doc["vulnerabilities"]:
        added = datetime.date.fromisoformat(v["dateAdded"])
        if start <= added <= read_day:
            keep.append(v)
    keep.sort(key=lambda v: (v["dateAdded"], v["cveID"]), reverse=True)
    evid = f"live-ev-kev-{version or sha[:12]}"
    ev = {"evidence_id": evid, "id": evid, "source_id": "live-src-kev", "issuer": "CISA",
          "title": f"Known Exploited Vulnerabilities Catalog, catalogVersion {version}", "url": URL,
          "published_at": released, "published_prec": "instant", "published_text": f"dateReleased {released}",
          "fetched_at": read_at, "read_health": "ok", "sha256_received": sha, "raw_file": None, "quote": None,
          "figure": f"catalog count {doc.get('count')}; {len(keep)} entries with dateAdded {start.isoformat()} to {read_day.isoformat()}",
          "kind": "FACT", "confidence": "high", "sample": False,
          "does_not_show": "How any weakness works: CISA's shortDescription and notes are not stored or rendered; exposure of any particular system"}
    items = []
    for v in keep:
        cve = v["cveID"]
        due = v.get("dueDate") if _date(v.get("dueDate")) else None
        ransom = v.get("knownRansomwareCampaignUse") if isinstance(v.get("knownRansomwareCampaignUse"), str) else None
        name = v.get("vulnerabilityName") or f"{v.get('vendorProject', '')} {v.get('product', '')}".strip()
        items.append({
            "id": f"live-kev-{cve}", "domain": DOMAIN, "kind": "FACT", "sample": False, "checked": False,
            "title": f"KEV adds {cve}: {name}",
            "so_what": f"CISA's catalog dueDate: {due or 'UNKNOWN'} (its federal remediation date; requiredAction cites the applicable BOD). "
                       f"knownRansomwareCampaignUse: {ransom or 'UNKNOWN'}.",
            "source": {"name": SOURCE_NAME, "url": CATALOG_PAGE, "published": released, "fetched": read_at},
            "evidence_ids": [evid], "evidence_row": ev, "status": "NEW", "class": "Known Exploited Vulnerabilities Catalog entry",
            "geo": {"type": "none", "precision": "none"}, "watch_keys": [f"vendor:{_slug(v.get('vendorProject'))}"], "watch_hits": [],
            "lenses": ["all", "security"], "relevance": 0.7,
            "time": {"text": f"dateAdded {v['dateAdded']}", "iso": f"{v['dateAdded']}T00:00:00Z", "prec": "date"},
            "issuer": ISSUER, "issuer_id": cve, "provenance": "live", "read_at": read_at, "layer": "none",
            "vendor_project": v.get("vendorProject"), "product": v.get("product"),
            "cwes": [c for c in v.get("cwes", []) if isinstance(c, str)] if isinstance(v.get("cwes"), list) else [],
            "patch": {"cve": cve, "kev": True, "kev_date_added": v["dateAdded"], "kev_due_date": due, "known_ransomware": ransom,
                      "exploited": True, "exploited_basis": f"listed in CISA's Known Exploited Vulnerabilities catalog (catalogVersion {version})",
                      "exposure": "UNKNOWN (no declared stack or versions)", "patch_rule": PATCH_RULE, "evidence_id": evid},
            "fingerprint": hashlib.sha256(json.dumps([cve, name, v.get("dateAdded"), due, ransom, v.get("requiredAction"),
                                                       v.get("vendorProject"), v.get("product")], ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
            "parser_version": PARSER_VERSION})
    return items


def _main(argv):
    if len(argv) >= 3 and argv[0] == "fetch":
        raw = fetch(argv[2] if len(argv) > 2 else None)
        with open(argv[1], "wb") as fh:
            fh.write(raw)
        print(f"{len(raw)} bytes -> {argv[1]}")
        return 0
    if len(argv) == 3 and argv[0] == "parse":
        with open(argv[1], "rb") as fh:
            print(json.dumps(parse(fh.read(), argv[2]), ensure_ascii=False, indent=1))
        return 0
    print(__doc__.split("CLI")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
