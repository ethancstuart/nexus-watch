"""Federal Register adapter (W7, owner t4f): BIS rules, from the public federalregister.gov API.

Standard library only. What it reads: one unauthenticated GET, no key, no account, generic User-Agent:
    https://www.federalregister.gov/api/v1/documents.json
        ?conditions[agencies][]=industry-and-security-bureau&conditions[type][]=RULE
        &order=newest&per_page=25&fields[]=... (FIELDS below)
That is the 25 newest documents of type Rule tagged with the Industry and Security Bureau (BIS).

Interface (BUILD-PLAN W7):
  fetch(log) -> bytes          the live read; >= 1.5 s after this module's previous GET; logged as one line.
                               `log` is a callable taking one line, a file-like object, a path to append to,
                               or None (stderr). Raises FetchError on anything but HTTP 200 with a body (after
                               logging it). Redirects are never followed: a redirect is a failed read.
  parse(raw, read_at) -> list  pure: no network, no clock, no files. Raises ValueError when the response is not
                               the API's document-search shape (or reports errors), so drift is never silent.
                               A valid response with no BIS rules returns [] (a real "nothing published").

Identity (lanes16/markets/ARCH-INPUT.md §2): a regulation's thread is its RIN, and each FR document number is one
version. issuer "bis", issuer_id "rin:<RIN>" (several RINs are joined with "+"); a document with no RIN is its
own thread, "doc:<document number>". One item per thread on the page: the newest document is the item, and every
document of that thread on the page is listed oldest-first in `revisions` as the API gave it. `issuer_version` is
the newest document number, so refresh.py can see a new version as REVISED vN. FR documents are never edited in
place; a correction is a new document. A thread missing from a later read has only aged off this 25-row page:
"not seen", never CANCELLED.

Times are the issuer's own values: `time` is the API's publication_date (date precision; the API gives no time of
day and none is assumed), `effective` is effective_on, and `issuer_dates_text` is the document's DATES text verbatim.

Item: the §3 envelope plus issuer, issuer_id, provenance "live", read_at, sample false, and one evidence row in
`evidence_row` (its id is in `evidence_ids`) for refresh.py to add to evidence.json. status is "NEW"; refresh.py
assigns NEW / REVISED vN by (issuer, issuer_id). watch_hits is left empty for gen_mock.py to recompute.

CLI (local checks only):
    python3 -I tools/adapters/fedreg.py parse <raw> <read_at>        offline; prints the items as JSON
    python3 -I tools/adapters/fedreg.py fetch <out_raw> <log_path>   one live read; writes the raw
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

ADAPTER = "fedreg"
ISSUER = "bis"
PARSER_VERSION = "fedreg-bis-2"
UA = "Mozilla/5.0 (compatible; source-check/1.0)"  # generic; no name, project, e-mail or contact
GAP_S = 1.5
TIMEOUT_S = 60
MAX_BYTES = 8 * 1024 * 1024
HOST = "www.federalregister.gov"
AGENCY_SLUG = "industry-and-security-bureau"
PER_PAGE = 25
FIELDS = ("title", "type", "action", "document_number", "publication_date", "effective_on", "citation",
          "regulation_id_numbers", "agencies", "html_url", "dates", "correction_of")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def query_url():
    q = [("conditions[agencies][]", AGENCY_SLUG), ("conditions[type][]", "RULE"),
         ("order", "newest"), ("per_page", str(PER_PAGE))] + [("fields[]", f) for f in FIELDS]
    return f"https://{HOST}/api/v1/documents.json?" + urllib.parse.urlencode(q)


class FetchError(Exception):
    def __init__(self, url, status, detail=""):
        super().__init__(f"{url} -> {status} {detail}".strip())
        self.url, self.status, self.detail = url, status, detail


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


def fetch(log):
    url = query_url()
    wait = GAP_S - (time.monotonic() - _last_get_end[0])
    if wait > 0:
        time.sleep(wait)
    ts = _utc_now()
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": UA, "Accept": "application/json"})
    status, body, ctype, note = None, b"", "", ""
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=TIMEOUT_S) as r:
            status, ctype = r.status, r.headers.get("Content-Type", "")
            body = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        status, ctype = e.code, e.headers.get("Content-Type", "")
        loc = e.headers.get("Location")
        note = f"location={loc}" if loc else ""
        try:
            body = e.read(4096)
        except Exception:
            body = b""
    except Exception as e:  # timeouts, DNS, TLS, resets
        note = f"ERROR={type(e).__name__}: {e}"
    finally:
        _last_get_end[0] = time.monotonic()
    sha = hashlib.sha256(body).hexdigest() if body else "-"
    _emit(log, f"{ts} GET {url} -> {status} {len(body)} {ctype or '-'} sha256={sha} adapter={ADAPTER}"
               + (f" {note}" if note else ""))
    if status != 200 or not body:
        raise FetchError(url, status, note or ("empty body" if status == 200 else body[:200].decode("utf-8", "replace")))
    if len(body) > MAX_BYTES:
        raise FetchError(url, status, f"body over {MAX_BYTES} bytes")
    return body


# ---------------------------------------------------------------- parse (pure)

def _iso_date(d):
    return d + "T00:00:00Z"


def _is_bis(doc):
    ags = doc.get("agencies")
    if ags is None:
        return True  # field not requested in this raw: the query itself was conditioned on BIS
    return any(isinstance(a, dict) and (a.get("slug") == AGENCY_SLUG or a.get("name") == "Industry and Security Bureau")
               for a in ags)


def _thread(doc):
    rins = doc.get("regulation_id_numbers")
    if isinstance(rins, list) and rins:
        rins = sorted(str(r) for r in rins)
        return "rin:" + "+".join(rins), rins
    return "doc:" + doc["document_number"], ([] if isinstance(rins, list) else None)


def _version(doc):
    return {
        "document_number": doc["document_number"],
        "publication_date": doc["publication_date"],
        "effective_on": doc.get("effective_on"),
        "title": doc["title"],
        "action": doc.get("action"),
        "citation": doc.get("citation"),
        "correction_of": doc.get("correction_of"),
        "url": doc.get("html_url"),
    }


def parse(raw, read_at):
    if not isinstance(raw, (bytes, bytearray)):
        raise TypeError("parse(raw, read_at): raw must be bytes")
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", read_at or ""):
        raise ValueError(f"read_at must be ISO UTC like 2026-11-29T23:59:00Z, got {read_at!r}")
    data = json.loads(bytes(raw).decode("utf-8"))
    if not isinstance(data, dict) or "count" not in data:
        raise ValueError("not a Federal Register document-search response (no 'count')")
    if data.get("errors"):
        raise ValueError(f"API reports errors: {data['errors']!r}")
    count = data["count"]
    results = data.get("results", [])
    if not isinstance(count, int) or not isinstance(results, list):
        raise ValueError("'count' or 'results' has the wrong type")
    if count == 0:
        if results:
            raise ValueError("count is 0 but results are present")
        return []
    if not results:
        raise ValueError(f"count is {count} but the page has no results")
    if data.get("total_pages") == 1 and len(results) != count:
        raise ValueError(f"one page, but {len(results)} results for count {count}")
    raw_sha = hashlib.sha256(bytes(raw)).hexdigest()
    scope = data.get("description")

    threads = {}
    for doc in results:
        for k in ("document_number", "title", "publication_date", "type"):
            if not isinstance(doc.get(k), str) or not doc.get(k):
                raise ValueError(f"result without {k}: {doc!r:.200}")
        if not DATE_RE.match(doc["publication_date"]):
            raise ValueError(f"publication_date not YYYY-MM-DD: {doc['publication_date']!r}")
        if doc["type"] != "Rule" or not _is_bis(doc):
            continue  # this adapter reads BIS rules only
        tid, rins = _thread(doc)
        threads.setdefault(tid, {"rins": rins, "docs": []})["docs"].append(doc)

    items = []
    for tid, th in threads.items():
        docs = sorted(th["docs"], key=lambda d: (d["publication_date"], d["document_number"]))
        cur = docs[-1]
        n, pd, title = cur["document_number"], cur["publication_date"], cur["title"]
        eo = cur.get("effective_on")
        cit = cur.get("citation")
        rins = th["rins"]
        rin_text = ("RIN " + ", ".join(rins)) if rins else ("no RIN" if rins == [] else "RIN not in response")
        bits = [b for b in (cit, rin_text) if b]
        url = cur.get("html_url") or f"https://{HOST}/d/{n}"
        ev_id = f"ev-fr-{n}"
        figure = "; ".join(b for b in (cit, rin_text, cur.get("action"),
                                       f"effective_on {eo}" if eo else None) if b)
        evidence = {
            "evidence_id": ev_id,
            "source_id": "src-fr-bis-rules",
            "issuer": "BIS (via Federal Register)",
            "title": f"FR doc {n}: {title}",
            "url": url,
            "published_at": pd,
            "published_prec": "date",
            "published_text": pd,
            "fetched_at": read_at,
            "read_health": "ok",
            "sha256_received": raw_sha,
            "raw_file": None,
            "quote": title,
            "figure": figure,
            "kind": "FACT",
            "confidence": "high",
            "does_not_show": "The rule's text or effect: only the API's metadata fields were read",
            "sample": False,
        }
        document_fingerprints = {d["document_number"]: hashlib.sha256(
            json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest() for d in docs}
        item = {
            "id": "bis-" + tid.replace(":", "-").replace("+", "_"),
            "domain": "markets",
            "kind": "FACT",
            "strength": None,
            "sample": False,
            "title": title,
            "so_what": None,
            "source": {"name": f"Federal Register (federalregister.gov API), doc {n}"
                               + (f" ({', '.join(bits)})" if bits else ""),
                       "url": url, "published": _iso_date(pd), "fetched": read_at, "published_text": pd},
            "evidence_ids": [ev_id],
            "evidence_row": evidence,
            "status": "NEW",
            "class": cur.get("action") or cur["type"],
            "issuer_type": cur["type"],
            "geo": {"type": "none", "precision": "none"},
            "watch_hits": [],
            "watch_keys": [],
            "lenses": ["all", "markets", "risk"],
            "relevance": 0.6,
            "time": {"text": f"publication_date {pd}", "iso": _iso_date(pd), "prec": "date"},
            "effective": ({"text": f"effective_on {eo}", "iso": _iso_date(eo), "prec": "date"}
                          if isinstance(eo, str) and DATE_RE.match(eo) else None),
            "issuer_dates_text": cur.get("dates"),
            "issuer": ISSUER,
            "issuer_id": tid,
            "issuer_version": n,
            "rin": rins,
            "citation": cit,
            "revisions": [_version(d) for d in docs],
            # Each thread depends on its issuer documents, never result-page metadata.
            "document_fingerprints": document_fingerprints,
            "fingerprint": hashlib.sha256(json.dumps(document_fingerprints, sort_keys=True).encode()).hexdigest(),
            "read_scope": {"description": scope, "count": count, "page_results": len(results)},
            "provenance": "live",
            "read_at": read_at,
            "adapter": ADAPTER,
            "parser_version": PARSER_VERSION,
            "absent_means": "aged off the newest-25 page; not seen, never CANCELLED",
        }
        items.append(item)
    items.sort(key=lambda i: (i["time"]["iso"], i["issuer_version"]), reverse=True)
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
