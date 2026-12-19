# Nicole review follow-up — 2026-11-30

Changes are intentionally uncommitted, per the lead's instruction. The previous
worker commits (e66d7cb, 38beee6, 5c4eec4) are the baseline for this follow-up.

## Cron authentication

Each Python route now explicitly starts do_GET with the shared fail-closed
require_cron helper and returns on refusal. The shared worker method runs only
after that gate. The TS guard finds both .ts and .py routes, rejects ambiguous
dual implementations, and validates Python using a stdlib AST parser without
importing or executing its source. Python wrappers cannot opt out by exemption.
The parser rejects module/class side effects, decorators, evaluated defaults,
helper shadowing, missing or conditional gates, discarded auth results, and
work on the refusal path. Its deliberately narrow supported wrapper is documented
in scripts/check-python-cron-auth.py; unsupported forms fail closed.

The manifest test statically verifies every Python route with this same rule.
All TypeScript runtime refusal cases and existing static rules remain intact;
no Python import or skip-with-reason was introduced. The guard's subprocess tests
use node --import tsx so the sandbox does not need a tsx IPC listener.

## Public quake coverage

USGS keeps seven days of California bounding-region M>=2.5 events plus worldwide
M>=4.5. Inclusive rectangle: latitude 32.5..42.0, longitude -124.5..-114.0. The
owner-specific point, radius, place watch key, distance calculation and labels
are removed. User near-me calculations remain on-device. The saved worldwide raw
now yields 129 accepted events, independently counted from the fixture. The
curated 28 Nov LA CHECKED case and all other curated files are unchanged.

## Verification

- 30 Python tests pass, including magnitude/geographic/time boundaries, location-free query parameters, full edition replay, and actual cron auth behavior.
- 159 targeted JS tests pass across the cron guard and manifest/refusal test files.
- Whole-repo typecheck, lint, format check and production build pass. Lint has the same five existing warnings.
- All ten package-derived guards pass using node --import tsx equivalents; cron auth reports all 20 scheduled endpoints authenticated. No DB connection was attempted.
- Full npm test: 2,030 pass, one fails: the existing FX self-contained-copy subprocess test cannot start tsx's IPC socket in this sandbox (listen EPERM). All of that test's subprocess scenarios and assertions pass with the direct Node import hook; the original FX test file is unchanged.
- git diff --check passes. No commits, staging, push or deployment performed.
