# Live edition contract (Slice 1)

**Status:** lead-owned and fixed before implementation. Change it only through the lead.

**The flow:** official public feeds → Python cron functions (`api/cron/live-*.py`) → Neon → `GET /api/v2/edition` → the new pages under `/live`.

## Edition snapshot (the JSON served by `GET /api/v2/edition`)
```json
{
  "meta": {
    "edition_id": "2026-11-30T13:30:00Z",
    "as_of": "<the latest successful read time, ISO UTC>",
    "window": { "from": "<ISO>", "to": "<ISO>" },
    "adapters": [{ "adapter": "usgs", "health": "ok|degraded|could_not_read", "read_at": "<ISO>", "items": 0, "note": "" }],
    "generator": "live-build/<version>",
    "contract": "edition/1"
  },
  "files": {
    "domains": {},
    "brief": {},
    "events": {},
    "evidence": {},
    "links": {},
    "coverage": {},
    "forecasts": {},
    "guidance": {},
    "readiness-rules": {}
  }
}
```

- **Each entry in `files`** has the same shape as the prototype's `data/<name>.json`: see `nexus-watch-lead/prototype/data/SCHEMA.md` (v1.6) and `BUILD-PLAN.md` §3. That lets the UI port reuse the prototype's logic with minimal change.
- **Never included:** `watch`, `kit`, `alerts` (inbox), `series`, `mock-map`, `scenarios`, or any item with `sample: true`. Ethan's private watchlist and kit **never** enter the repo, the database or an edition. User watchlists, kits and alert rules live only in the user's browser (localStorage), starting empty, with JSON import and export.
- **Allowed provenance:**
  - `live`: machine-read from an issuer feed by the cron functions;
  - `verified` and `checked`: curated research items committed under `data/live/curated/`, public facts with official sources, copied from the research seats' `ITEMS.json` files and the checked cases.
- **`forecasts`:** only cards whose status is registered, approved or lapsed, with their real fingerprints. No SAMPLE backlog.
- **The window** is the 24 hours to `as_of`. The markets lens uses 7 days (prototype W9).
- **Health:** a failed read is a coverage row with `could_not_read` and its reason. It is never dropped, and never shown as a quiet day.

## Storage (additive migration `docs/migrations/2026-11-30-live-editions.sql`)
| Table | Holds |
|---|---|
| `live_editions` | id, created_at, edition_id, contract, body jsonb (the snapshot above), size_bytes |
| `live_state` | issuer, issuer_id, fingerprint, version, first_seen, last_seen, status: the revision state that replaces `data/live/state.jsonl` |
| `live_reads` | id, adapter, read_at, http_status, sha256, bytes, health, note, plus optional gzip raw body capped at the newest 12 per adapter: the evidence raws |

Writes come only from the cron functions. `GET /api/v2/edition` reads only the newest `live_editions` row.

## Cron schedule (UTC; Vercel Pro)
| Cadence | Feeds |
|---|---|
| Every 30 min | usgs, nws, faa_nas |
| Every 2 h | fedreg, ai_feeds |
| Every 6 h | kev, eia |

Each run builds a new edition from the latest state of all feeds. Each cron route checks `Authorization: Bearer $CRON_SECRET` before any I/O, fail-closed, with a constant-time compare (the same as `api/_cron-utils.ts`).
