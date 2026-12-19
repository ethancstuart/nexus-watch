# Public curated inputs

Imported offline on 2026-11-30. No private watchlist or kit file was read.

- `aviation`, `ai`, `markets`, `cyber-w2`: lanes16 ITEMS.json, filtered by the prototype gen_mock.py MERGE allowlist AND VERIFIED rows in each VERIFY.md. Its merge function was evaluated in isolation, including attribution, translation, held-link and aviation as-read overrides. Unverified rows are absent; av-B5 is coverage only.
- `checked`: only sample:false, checked:true rows from the prototype public events, brief and forecasts; referenced public evidence and checked-case links/coverage. Registered, approved and lapsed forecast fingerprints are preserved. No backlog.
- `guidance`: lanes16/readiness/GUIDANCE.json normalized by the public guidance builder, with signal evidence from its fetch log.
- `readiness-rules`: public rule edges from the prototype; owner thresholds, private alert reference and owner-equipment R10-SAT edge removed. Kit categories describe generic categories only.
- `domains`: public domain and lens definitions.

All watch matches, match details, watch keys, distances and owner fields were removed. These inputs are committed source data, not a live refresh; current feed health and as-of times come from cron reads.
