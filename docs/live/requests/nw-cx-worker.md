# UI integration requests from nw-cx-ui

## CSP and SPA rewrites

The UI imports MapLibre GL 5.21.1's CSP build from the installed package. Vite emits its CSP worker under `/assets/maplibre-gl-csp-worker-<hash>.js`; the production build verified a separate same-origin worker asset. No vendored public script is necessary.

Please set the existing Content-Security-Policy header to this exact value (preserves every current directive; adds only the OpenFreeMap origin to connect-src):

```text
default-src 'self'; script-src 'self' 'sha256-31fQF/g9KGmEnutu6M7cTHdK4cN5J5z5NRerO5mFMfQ='; style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self' https://tiles.openfreemap.org; worker-src 'self' blob:; frame-ancestors 'self'; base-uri 'self'; form-action 'self'; object-src 'none'
```

Style endpoint: `https://tiles.openfreemap.org/styles/dark`. Style, tiles, sprites and glyphs use `tiles.openfreemap.org`; no wildcard is requested. The existing `worker-src 'self' blob:` already covers the emitted worker. Offline sandbox prevents a live basemap/CSP smoke check; verify those requests on the lead's staging preview.

Add these rewrites to `/index.html`, preserving existing routes and `/`:

- `/live`
- `/live/map`
- `/live/watch`
- `/live/readiness`
- `/live/coverage`
- `/live/forecasts`
- `/live/deep/:id`

The extra forecasts route supplies the requested calibration/forecast panel linked from the Brief.

## Shared-check failures observed during UI verification

- `npm run format:check`: eight concurrent curated files under `data/live/curated/` need Prettier (ai, aviation, checked, cyber-w2, domains, guidance, markets, readiness-rules). UI files pass their own formatting check.
- `npm test`: `api/cron/__tests__/cron-auth.test.ts` has no LOADERS entries for the three Python routes newly added to the manifest. It currently treats them as missing TypeScript handlers (19 failed assertions). Please adapt the test/guard ownership boundary with fail-closed Python coverage.
- The normal `npm run guards` and seven existing subprocess tests fail with `listen EPERM` in tsx's IPC setup in this sandbox. UI verification also runs the guard files directly through Node's tsx import hook, which avoids that IPC listener without modifying the guard logic.

## Privacy integration

Local watch/kit forms use a closed ShadowRoot with a fixed `data-sentry-block` host. Values only reach the dedicated localStorage keys and local JSON downloads; the public request has no local data. No local input is put in URLs, document titles, analytics, console output, or thrown error text. The shared Sentry integration currently retains DOM breadcrumbs. If enabling Replay or changing event capture, preserve this boundary and block private hosts; never add private state to telemetry.

## UI follow-up verification

- Worker-applied CSP/rewrites verified in the shared tree. UI route registrations now use literal `.on('/live…')` calls; `node --import tsx scripts/check-route-rewrites.ts` passes all 25 routes.
- Repository-wide `npm run format:check` now passes after both owners formatted their files.
- All 28 UI tests pass, as do typecheck, lint (five existing API warnings only), and production build.
- Offline replay of all seven worker adapters through the actual builder parses into 399 UI events, 405 brief lines, 425 evidence records and four forecasts, with zero withheld records. The pending-lock APPROVED card retains its real null fingerprint and explanatory note.
- Read-only UI review findings were fixed with regression tests: nested claim text/time, pending-lock forecasts, battery-only calculations, failed-save draft retention and citation guards.
- Chrome computer access was denied; the offline 390px/desktop preview is at `/tmp/cx-ui-preview.html`. Actual phone layout and live OpenFreeMap/CSP behavior still need the lead's browser check.

## Final UI handoff

UI commits on `feat/live-slice1` (not pushed):

- `b103b25` — edition boundary, local state, range calculations and tests.
- `1eabcbd` — additive live routes, components, map, editors, evidence and views.

Final whole-repo `npm test`: **1,999 passed, 26 failed** in three files. The failures are the 19 Python-cron/TypeScript-loader assertions plus seven existing tsx subprocess assertions blocked by sandbox IPC. All **28 UI tests pass**. The normal `npm run guards` is blocked by tsx IPC; direct Node import-hook execution passes **9/10**, with only the Python cron-auth integration guard failing. No auth checks were weakened or bypassed. `typecheck`, `lint`, `format:check`, and production build pass. Five existing API lint warnings remain.

All work is additive; `/` and legacy handlers are unchanged. API, worker, data, deployment configuration and shared QA files remain their owners' responsibility. No push or deploy was performed.
