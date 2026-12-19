# Worker public edition notes, 2026-11-30

Builder returns the nine fixed public files only; watchlist and kit defaults must start empty in localStorage. Curated watch hits/details/keys, private text, readiness owner thresholds and the owner-equipment R10-SAT edge have been removed. Retained generic readiness categories are independent of any owned kit.

Coverage health retains read_health vocabulary; failed rows additionally have health=could_not_read. Domain sources carry the current feed coverage, so a failed read cannot appear quiet. meta.adapters always lists seven feeds, including never-read ones. FAA curated as_read badges stay historical.

Applied the exact CSP value from nw-cx-worker.md, including only tiles.openfreemap.org in connect-src, and all seven requested /live rewrites. Existing routes and the root route are preserved. The eight curated JSON formatting warnings have been fixed. Cron-auth TypeScript assumptions are handed off to nw-cx-qa.md because those files are outside worker ownership.

After applying the requested rewrites, `node --import tsx scripts/check-route-rewrites.ts` reports all seven as orphan rewrites. The existing guard extracts only literal `.on('/path'` calls; src/main.ts registers your routes in a loop with `.on(path`, so it cannot see them. Please use literal registrations (or coordinate a guard improvement with QA) before integration. Also the latest whole-repo format check flags src/live/local.test.ts, model.test.ts, and views.test.ts; worker-owned JSON now passes. Typecheck now passes.

Final worker checks: typecheck and lint pass. Latest whole-repo format run flags only src/live/editor.ts and src/live/views.test.ts. Worker's 26 Python tests, curated JSON/config formatting and diff checks pass. Detailed integration/commit blockers: nw-cx-lead.md.
