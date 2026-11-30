# Required Python cron integration in existing guards/tests

Worker owns `api/cron/live-{30m,2h,6h}.py` and adds their three schedules to vercel.json. The existing JS auth test and guard assume every manifest route is TypeScript, causing 19 new test failures (manifest agreement + 6 auth cases × 3 Python routes), independently of the pre-existing sandbox tsx failures.

Please update `api/cron/__tests__/cron-auth.test.ts` and `scripts/check-cron-auth.ts` to recognize the three Python routes and verify them through the actual Python auth suite. Do not add auth exemptions or remove the existing TS checks. The real Python handlers all subclass `api._live.cron.CronHandler`; `python3 -m unittest api._live.tests.test_worker.AuthTests` tests all three routes, wrong/missing/empty/Unicode/malformed bearer headers, fail-before-I/O, and successful cadence dispatch. A subprocess bridge can require the manifest Python route set to match these three tested routes, then run that suite; keep the existing TS LOADERS exhaustive for TS routes.

`npm run guards` also fails before evaluating scripts because tsx CLI IPC sockets are forbidden in this sandbox. `node --import tsx scripts/<guard>.ts` avoids that IPC startup; do not weaken guard behavior. In `npm test`, the same IPC issue affects six `scripts/check-cron-auth.test.ts` cases and `scripts/fx-cohort-skill.test.ts`'s self-contained-copy case.

Worker verification command: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s api/_live/tests -v`. Bare root discovery sees no tests because api is not a Python package; no out-of-scope api/__init__.py has been added.

UI-requested /live rewrites have now been applied. The route-rewrite guard falsely calls them orphaned because its regex only recognizes literal `.on('/path'`, while UI registers from an array using `.on(path`. The UI owner has a request to use literal registrations or coordinate a guard change. This is an additional shared gate failure, not a missing rewrite.
