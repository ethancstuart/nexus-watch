# Live worker

Run offline tests from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s api/_live/tests -v
```

The tests use saved issuer responses and a database double. They do not install
packages, fetch feeds, read environment files, or connect to a database.

## Deployment prerequisites

Apply `docs/migrations/2026-11-30-live-editions.sql` through the lead's migration
procedure. Vercel installs `pg8000` from the root requirements.txt. Runtime
configuration names are `DATABASE_URL` and `CRON_SECRET`; values must never be
logged. Each Python cron includes `data/live/curated/**` and excludes test raws.

Schedules are additive to the existing manifest: 30 minutes (USGS, NWS, FAA),
two hours (Federal Register, AI feeds), six hours (KEV, EIA). The shared handler
rejects missing configuration or a wrong bearer header before worker imports or
feed/file/database I/O. Fixed-size digests use `hmac.compare_digest`.

Issuer reads have a 220-second aggregate budget. Publication then obtains a
transaction advisory lock, loads the latest state of every feed, discards reads
superseded by a concurrent run, inserts read evidence and a new edition, and
retains history. Any build or database error rolls back the entire publication.
The state replacement is a single batch insert; no per-event DB round trips.
A busy publisher returns 503. Never-read and failed feeds remain visible as
could_not_read; previous good items carry stale annotations. The latest
successful read defines as_of, including during a failure-only run. On an empty
database with only failed reads, the fallback is the actual curated read time.

Raw references are internal `live-read:<adapter>:<read_at>:<sha256>` identifiers,
not public URLs. Raws over 16 MiB or compressed over 2 MiB are omitted while
preserving their hash and byte count. Only the newest 12 reads per adapter are
kept; editions retain at most 1,000 rows / 14 days, always keeping the latest.
The public snapshot is capped at 4,000,000 UTF-8 bytes; oversize publication fails
atomically. The public API must query only live_editions, never live_reads.

## Port notes

Adapter fetch and parsing behavior is preserved. Three privacy-only wording
changes replace the prototype's private USGS watch identifier with a public
South Bay reference label, remove NWS private watch IDs from documentation, and
remove owner attribution from KEV's generic patch-ranking explanation. The USGS
public coastal anchor, geographic filter, issuer times and numeric distances
are unchanged; they are not a reader's location. All personalization remains
in the browser. AI's product-link guard is included, not silently disabled.

Public curated rows follow the prototype's VERIFIED allowlist and overrides;
see data/live/curated/README.md. Forecast F-C1 is APPROVED with no registered
fingerprint in its source, so its null hash and explanation are preserved.
No migration, deployment, live feed read or database validation is performed by
the offline test suite.
