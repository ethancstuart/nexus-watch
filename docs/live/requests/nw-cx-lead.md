# Worker handoff — nw-cx-worker, 2026-11-30

Implementation is ready for integration review in feat/live-slice1. No push,
deployment, network read, database connection or migration application occurred.

## Delivered

- Seven Python adapters, preserved fetch/parse behavior with privacy-only USGS/NWS/KEV wording changes documented in api/_live/README.md. AI product-link guard included.
- Revision reducer: issuer identity, content fingerprints excluding as_read and other volatile fields, parser re-baselining, versioning, cancellation, expiry, stale carry and per-feed failure coverage.
- pg8000 layer with TLS, parameterized SQL, publication advisory lock, atomic read/state/edition transaction, batched state replacement, bounded compressed raws and retention. Edition IDs are unique and immutable; body size is capped below the public response limit.
- Public builder: 57 VERIFIED research rows, 25 CHECKED events, four real forecast cards, four public connection chains, official readiness guidance/rules. Nine files only. All private matches/owner thresholds and private narrative removed. No SAMPLE generation. Full saved-feed replay publishes over 300 events below 4 MB.
- Three Python cron handlers, fail-closed constant-time bearer auth before worker I/O, 300s functions, 220s aggregate read budget, additive schedules. Shared helper/curated data bundled; tests/raw fixtures excluded.
- Additive SQL migration; exact UI-requested OpenFreeMap CSP plus seven /live rewrites. All legacy rewrite/schedule objects remain byte-equivalent as parsed JSON; root unchanged.

## Verification

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s api/_live/tests -v`: **26 passed**. Includes seven saved responses, revision transitions, complete edition replay/privacy/evidence checks, auth for all handlers, rollback, locking, UTF-8 size, batch parameterization, and stale overlap handling.
- Worker-owned JSON/config Prettier and `git diff --check`: **pass**.
- `npm run typecheck`: **pass** on final run.
- `npm run lint`: **pass**, five existing warnings (api/og.ts and api/v1/docs.test.ts).
- `npm run format:check`: two other-seat files flagged on final run: src/live/editor.ts and src/live/views.test.ts. Worker files pass. Earlier files changed during concurrent work.
- `npm test`: **112 files passed, 3 failed; 1,999 tests passed, 26 failed**. Nineteen failures are the existing TypeScript cron auth harness trying to load the three Python routes (one manifest agreement test plus six cases per route). Seven are existing subprocess failures from sandbox-denied tsx IPC: six scripts/check-cron-auth.test.ts cases and scripts/fx-cohort-skill.test.ts self-contained-copy case. Python handlers' actual auth tests pass.
- `npm run guards`: all ten blocked by tsx CLI IPC `listen EPERM`. Direct `node --import tsx` runs work; eight guards pass. Cron auth assumes .ts route files, and route rewrites cannot see the UI's loop registrations. Requests are filed to nw-cx-qa.md and nw-cx-ui.md. The collector database check is skipped; no DATABASE_URL value was read or printed.
- Independent review found missing live KEV normalization; added a failing regression, fixed the mapping, and passed the full suite. Review's DB-round-trip concern was also fixed with a tested batch insert.

## Commit blocked by sandbox

The required conventional commit was attempted. `git add` failed with:
`Unable to create .../work/nexus-watch/.git/worktrees/live-s1/index.lock: Operation not permitted`.
The shared Git directory is outside this sandbox's writable roots. No files were
staged and no commit was created. Do not treat other seats' untracked changes as
worker changes.

Suggested commit groups for the lead:

1. `feat(live): port issuer adapters and revision reducer` — api/_live/adapters, lint_truth.py, refresh.py, package __init__.py, adapter/revision tests and saved testdata.
2. `feat(live): build public curated edition snapshots` — data/live/curated, build_edition.py, builder tests.
3. `feat(live): persist editions from authenticated Python crons` — db.py, worker.py, cron.py, README.md, remaining tests, api/cron/live-*.py, requirements.txt, migration, vercel.json and worker-authored handoffs.

Apply the migration and supply DATABASE_URL / CRON_SECRET through the normal
secure deployment process before enabling schedules. Real DB behavior, deployed
Python packaging and live map CSP requests still require the lead's staging
verification. The installed Vercel CLI is outdated; upgrade with
`npm i -g vercel@latest` before that deployment work (no install was performed here).
