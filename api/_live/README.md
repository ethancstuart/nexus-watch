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
two hours (Federal Register, AI feeds), six hours (KEV, EIA). Each Python route explicitly calls `require_cron(self)` as the first statement
of `do_GET`, returning on refusal before delegating to `run_refresh`. The shared
helper rejects missing configuration or a wrong bearer header before worker
imports or feed/file/database I/O. `scripts/check-cron-auth.ts` parses Python
wrappers with the standard-library AST rule; it never imports route files. The
TS manifest test verifies every Python route through that same rule, while
retaining all TypeScript refusal cases. Unsupported wrappers fail closed. Fixed-size digests use `hmac.compare_digest`.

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

USGS reads the seven-day worldwide M>=2.5 catalogue, then retains California's
bounding region (latitude 32.5..42.0 N, longitude -124.5..-114.0, inclusive)
at M>=2.5 plus worldwide M>=4.5. This is a bounding rectangle, not an exact state
boundary. There is no owner-specific point, radius, place watch key or computed
distance. Each user's near-me matching belongs solely to that user's browser.
The historical 28 November LA sequence remains in the curated CHECKED case.
NWS reads California active alerts (`area=CA`) plus all US active alerts whose
issuer severity is Severe or Extreme. Both public queries must validate before
absence is applied; missing or incomplete pages fail closed. Zone keys come from
the issuer record, and requests use a generic User-Agent. Coverage states this
scope. The saved pre-W10 NWS fixture is filtered by issuer geography/severity;
its moderate marine alert is outside this independently defined public scope.
NWS/USGS/KEV malformed documents or records preserve the last good state as stale.
AI's product-link guard remains included.

Curated cases retain their historical values, while matching live observations
publish as separate events and Brief lines (including revisions, terminal status
and stale carries). FAA historical programmes receive current membership checks
from the latest successful feed, with an evidenced summary in Brief; failed reads
leave membership unknown. Brief counts exclude stale/failed records using the
client's rules and report in-window `carried` counts separately. Federal Register
fingerprints retain each thread's observed issuer-document hashes across page
eviction, excluding query pagination and result-count metadata. W10 tests include the real TypeScript count consumer.

Public curated rows follow the prototype's VERIFIED allowlist and overrides;
see data/live/curated/README.md. Forecast F-C1 is APPROVED with no registered
fingerprint in its source, so its null hash and explanation are preserved.
No migration, deployment, live feed read or database validation is performed by
the offline test suite.
