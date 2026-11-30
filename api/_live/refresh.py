"""Revision reducer ported from prototype/tools/refresh.py; all storage is external."""

import datetime
import hashlib
import json
import re
import urllib.error

URL_RE = re.compile(r"https?://\S+")

GENERIC_UA = "Mozilla/5.0 (compatible; source-check/1.0)"

ABSENCE_EXPIRES = {"faa_nas", "nws"}

DOMAIN_OF = {"kev": "cyber", "usgs": "hazards", "nws": "hazards", "faa_nas": "aviation", "eia": "energy", "fedreg": "markets", "ai_feeds": "ai"}

VOLATILE = {"read_at", "status", "status_note", "evidence_ids", "evidence_row", "watch_hits", "lenses", "relevance", "fingerprint",
            "parser_version", "rev", "stale", "stale_note", "live_first_seen", "as_read", "revision_note"}

FINAL = ("CANCELLED", "EXPIRED")

FP_VERSION = 2

HEALTH_VOCAB = {"ok", "unchanged", "http_error", "challenge", "empty_body", "redirect_elsewhere", "outside_retention", "network_error", "parse_error"}

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _norm(v, read_at):
    """The read time itself is not issuer content: any exact occurrence becomes a placeholder (fallback time texts)."""
    if isinstance(v, str):
        return v.replace(read_at, "<read_at>") if read_at else v
    if isinstance(v, dict):
        return {k: _norm(x, read_at) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm(x, read_at) for x in v]
    return v

def content_fp(item):
    """Hash of the issuer content only: refresh's and read-derived fields removed, the read time masked (W8-03)."""
    x = {k: v for k, v in item.items() if k not in VOLATILE}
    if isinstance(x.get("source"), dict):
        x["source"] = {k: v for k, v in x["source"].items() if k != "fetched"}
    x = _norm(x, item.get("read_at") if isinstance(item.get("read_at"), str) else None)
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

def fingerprint(item):
    if isinstance(item.get("fingerprint"), str) and item["fingerprint"]:
        return item["fingerprint"]
    return content_fp(item)

def compare(prev, it):
    """(same, note). Like is compared with like: both adapter fingerprints when both carry one, else both content hashes,
    recomputed from the stored previous item, so an older stored hash (v1) never causes a revision. A parser change
    with different content returns (None, note): re-baselined, not reported as an issuer revision."""
    pi = prev.get("item")
    if not isinstance(pi, dict):
        return prev.get("fp") == fingerprint(it), None
    a, b = pi.get("fingerprint"), it.get("fingerprint")
    same = (a == b) if (isinstance(a, str) and a and isinstance(b, str) and b) else content_fp(pi) == content_fp(it)
    pa, pb = pi.get("parser_version"), it.get("parser_version")
    if not same and pa and pb and pa != pb:
        return None, f"not compared with the previous read: the adapter's parser changed ({pa} to {pb}); re-baselined"
    return same, None

def item_problems(it, read_at):
    p = []
    for f in ("id", "domain", "kind", "title", "issuer", "issuer_id"):
        if not (isinstance(it.get(f), str) and it[f]):
            p.append(f"{f} missing")
    if it.get("provenance") != "live":
        p.append("provenance is not 'live'")
    if it.get("sample") is not False:
        p.append("sample is not false")
    if it.get("read_at") != read_at:
        p.append("read_at differs from the read")
    if not isinstance(it.get("geo"), dict):
        p.append("geo missing")
    if not (isinstance(it.get("evidence_ids"), list) and it["evidence_ids"]):
        p.append("evidence_ids missing")
    if not isinstance(it.get("time"), dict) or not it["time"].get("iso"):
        p.append("time.iso missing")
    return p

def read_health_of(err, stage):
    """Coverage vocabulary for a failure. The adapter's own read_health wins when it names one."""
    v = getattr(err, "read_health", None)
    if v in HEALTH_VOCAB and v != "ok":
        return v
    if stage in ("parse", "load"):
        return "parse_error"
    if isinstance(err, urllib.error.HTTPError) or re.search(r"\bHTTP \d{3}\b", str(err)):
        return "http_error"
    if isinstance(err, ValueError):
        return "parse_error"
    return "network_error"

def adapter_coverage(mod, raw, read_at):
    """(rows, error): the adapter's own per-source rows, sanitised. A throwing coverage() is returned, never swallowed."""
    if raw is None or not callable(getattr(mod, "coverage", None)):
        return [], None
    try:
        try:
            rows = mod.coverage(raw, read_at)
        except TypeError:
            rows = mod.coverage(raw)
        if not isinstance(rows, list):
            raise TypeError("coverage() did not return a list")
    except Exception as e:
        return [], e
    out = []
    for r in rows:
        r = dict(r)
        r.pop("provenance", None)  # coverage rows are sources, not live items (validate_schema reads 'provenance' as an item)
        if isinstance(r.get("held"), list):  # entries the adapter held back: counted and hashed, their links not republished
            r["held"] = [{"sha256": hashlib.sha256(json.dumps(h, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
                          "reason": URL_RE.sub("[link withheld]", str(h.get("reason", ""))) if isinstance(h, dict) else None} for h in r["held"]]
            r["held_count"] = len(r["held"])
        if r.get("read_health") not in HEALTH_VOCAB:
            r["note"] = f"{r.get('note') or ''} (adapter health {r.get('read_health')!r} is not in the coverage vocabulary)".strip()
            r["read_health"] = "parse_error"
        out.append(r)
    return out, None

def fallback_row(mod, name, read_at, read_health, note, raw_rel):
    url = (getattr(mod, "URL", None) or getattr(mod, "ENDPOINT", None)) if mod else None
    return {"source_id": f"live-src-{name}", "name": ((getattr(mod, "SOURCE_NAME", None) or getattr(mod, "ISSUER_NAME", None)) if mod else None) or f"live adapter {name}",
            "domain": (getattr(mod, "DOMAIN", None) if mod else None) or DOMAIN_OF.get(name), "url": url if isinstance(url, str) else None,
            "last_read": read_at, "read_health": read_health, "cadence": (getattr(mod, "CADENCE", None) if mod else None) or "scheduled live refresh",
            "sample": False, "note": note, "raw_file": raw_rel}

def row_names(r):
    """The issuers a coverage row speaks for: its issuer / feed_id, or the id after the adapter's prefix (ai-live-<feed_id>)."""
    out = {r.get("issuer"), r.get("feed_id")}
    sid = str(r.get("source_id") or "")
    out |= {sid, sid.split("-live-", 1)[-1], sid.rsplit("live-", 1)[-1]}
    return {x for x in out if isinstance(x, str) and x}

def carry(keys, why, ctx):
    """Previous items, unchanged, marked stale with the reason. Their state rows are kept as the last good read."""
    state, items, evidence, seen_ids, rec = ctx
    for key in sorted(keys):
        prev = state["items"][key]
        if prev.get("status") in FINAL:
            continue  # already reported as ended
        it = dict(prev["item"], stale=True, stale_note=f"{why}; shown as last read at {prev['item'].get('read_at')}.")
        if it["id"] in seen_ids:
            continue
        seen_ids.add(it["id"])
        items.append(it)
        if prev.get("evidence_row"):
            evidence.setdefault(prev["evidence_row"]["evidence_id"], prev["evidence_row"])
        rec["stale"] += 1

def process_read(name, mod, raw, read_at, state, error=None, stage=None, raw_ref=None):
    """Apply one read to state; return its public items, evidence, coverage and report.

    The caller commits this mutated state and its edition atomically. Last good
    records remain unchanged when a read fails; stale is an output annotation.
    """
    items, evidence, seen_ids = [], {}, set()
    rec = {"adapter": name, "read_at": read_at, "health": None,
           "read_health": None, "degraded": [], "items": 0, "new": 0,
           "revised": 0, "kept": 0, "rebaselined": 0, "expired": 0,
           "aged_out": 0, "stale": 0, "rejected": [], "raw_file": raw_ref,
           "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
           "bytes": len(raw) if raw is not None else 0, "note": None}
    ctx = (state, items, evidence, seen_ids, rec)
    prev_keys = {k for k, v in state["items"].items() if v.get("adapter") == name}
    err, parsed = error, None
    if err is None:
        try:
            parsed = mod.parse(raw, read_at)
            if not isinstance(parsed, list):
                raise TypeError("parse() did not return a list")
        except Exception as exc:
            err, stage, parsed = exc, "parse", None
    rows, cov_err = adapter_coverage(mod, raw, read_at)  # before any absence decision: which feeds were read (W8-06)
    failed_rows = [r for r in rows if r.get("read_health") not in ("ok", "unchanged")]
    failed_names = set().union(*(row_names(r) for r in failed_rows)) if failed_rows else set()
    if parsed is None:
        rec["health"] = "could not parse" if stage == "parse" else "could not read"
        rec["read_health"] = "outside_retention" if stage == "replay" else read_health_of(err, stage)
        rec["note"] = f"{type(err).__name__}: {rec['read_health']}"
        carry(prev_keys, f"This run could not {'parse' if stage == 'parse' else 'read'} {name} at {read_at}", ctx)
    else:
        cur, rej_keys, unmatched = set(), set(), False
        for it in parsed:
            it = dict(it) if isinstance(it, dict) else {"id": None}
            bad = item_problems(it, read_at)
            if it.get("id") in seen_ids:
                bad.append("duplicate id")
            ok_key = isinstance(it.get("issuer"), str) and it["issuer"] and isinstance(it.get("issuer_id"), str) and it["issuer_id"]
            key = f"{it.get('issuer')}|{it.get('issuer_id')}" if ok_key else None
            if key and key in cur:
                bad.append("duplicate (issuer, issuer_id)")
            if bad:
                rec["rejected"].append({"id": it.get("id"), "problems": bad})
                if key:
                    rej_keys.add(key)
                else:
                    unmatched = True
                continue
            ev = it.pop("evidence_row", None)
            if isinstance(ev, dict) and ev.get("evidence_id"):
                ev = dict(ev)
                ev.setdefault("id", ev["evidence_id"])
                if not ev.get("raw_file"):
                    ev["raw_file"] = rec["raw_file"]
                ev["sample"] = False
                ev.setdefault("domain", it.get("domain"))
                evidence.setdefault(ev["evidence_id"], ev)
            prev = state["items"].get(key)
            if name == "fedreg" and it.get("document_fingerprints"):
                # A newest-page search can evict historical documents without
                # revising the thread. Remember observed versions; only a new
                # document or changed issuer content changes this fingerprint.
                known = (prev or {}).get("item", {}).get("document_fingerprints", {})
                it["document_fingerprints"] = {**known, **it["document_fingerprints"]}
                it["fingerprint"] = hashlib.sha256(json.dumps(it["document_fingerprints"], sort_keys=True).encode()).hexdigest()
            own = it.get("status") if it.get("status") in FINAL else None
            if own:
                status, rev = own, (prev or {}).get("rev", 1)
            elif prev is None or prev.get("status") in FINAL:
                status, rev = "NEW", 1
                rec["new"] += 1
            else:
                same, why = compare(prev, it)
                if same is None:  # parser changed: re-baselined, never an issuer revision
                    status, rev = prev.get("status", "NEW"), prev.get("rev", 1)
                    it["revision_note"] = why
                    rec["rebaselined"] += 1
                elif same:
                    status, rev = prev.get("status", "NEW"), prev.get("rev", 1)
                    rec["kept"] += 1
                else:
                    rev = prev.get("rev", 1) + 1
                    status = f"REVISED v{rev}"
                    rec["revised"] += 1
            it.update({"status": status, "live_first_seen": (prev or {}).get("first_seen", read_at) if not (prev and prev.get("status") in FINAL) else read_at})
            cur.add(key)
            seen_ids.add(it["id"])
            items.append(it)
            state["items"][key] = {"adapter": name, "fp": fingerprint(it), "fp_v": FP_VERSION, "rev": rev, "status": status,
                                   "first_seen": it["live_first_seen"], "last_seen": read_at, "item": it,
                                   "evidence_row": evidence.get((it.get("evidence_ids") or [None])[0])}
        has_cov = callable(getattr(mod, "coverage", None))
        for key in sorted(prev_keys - cur):
            prev = state["items"][key]
            if prev.get("status") in FINAL:  # reported once already
                del state["items"][key]
                continue
            issuer = prev["item"].get("issuer")
            why = None  # W8-05 / W8-06: never expire or age out an item the read did not actually re-read
            if key in rej_keys:
                why = f"This run's {name} record for it failed validation at {read_at}"
            elif issuer in failed_names:
                why = f"This run could not read the {issuer} feed at {read_at}"
            elif cov_err is not None and has_cov:
                why = f"This run could not tell which {name} feeds were read at {read_at} (coverage() failed)"
            elif unmatched:
                why = f"A {name} record in this run failed validation and could not be matched, at {read_at}"
            if why:
                carry([key], why, ctx)
                continue
            if name not in ABSENCE_EXPIRES:
                del state["items"][key]
                rec["aged_out"] += 1
                continue
            it = dict(prev["item"], status="EXPIRED", status_note=f"Not in the issuer's active list at {read_at}: ended (absence is never read as CANCELLED).")
            if it["id"] in seen_ids:
                continue
            seen_ids.add(it["id"])
            items.append(it)
            if prev.get("evidence_row"):
                evidence.setdefault(prev["evidence_row"]["evidence_id"], prev["evidence_row"])
            prev.update({"status": "EXPIRED", "item": it})
            rec["expired"] += 1
        rec["items"] = len(cur)
        if rec["rejected"]:
            rec["degraded"].append(f"{len(rec['rejected'])} records failed validation")
        if cov_err is not None:
            rec["degraded"].append(f"coverage() failed: {type(cov_err).__name__}")
        if failed_rows:
            rec["degraded"].append(f"{len(failed_rows)} of {len(rows)} feeds could not be read")
        rec["health"] = "degraded" if rec["degraded"] else "ok"
        rec["read_health"] = "ok" if not rec["degraded"] else (failed_rows[0]["read_health"] if failed_rows and len(rec["degraded"]) == 1 else "parse_error")
        rec["note"] = "; ".join(rec["degraded"]) or None
    summary = (f"{rec['items']} items ({rec['new']} new, {rec['revised']} revised); raw {rec['raw_file']}" if rec["health"] == "ok"
               else f"{rec['health']}: {rec['note']}; {rec['stale']} previous items carried as stale")
    # One adapter-level row when the adapter has no per-feed rows, or when its trouble is more than its failed feeds' own rows show.
    only_feeds = rec["health"] == "degraded" and rec["degraded"] == [f"{len(failed_rows)} of {len(rows)} feeds could not be read"]
    if not rows or (rec["health"] != "ok" and not only_feeds and not (parsed is None and failed_rows)):
        rows.append(fallback_row(mod, name, read_at, rec["read_health"], summary, rec["raw_file"]))
    for r in rows:
        r.update({"live": True, "adapter": name, "raw_file": r.get("raw_file") or rec["raw_file"], "sample": False})
        r.setdefault("domain", DOMAIN_OF.get(name))
    if rec["health"] not in ("ok", "degraded"):
        rec["health"] = "could_not_read"
    for row in rows:
        row["health"] = "ok" if row.get("read_health") in ("ok", "unchanged") else "could_not_read"
    return {"items": items, "evidence": list(evidence.values()), "coverage": rows, "report": rec}

