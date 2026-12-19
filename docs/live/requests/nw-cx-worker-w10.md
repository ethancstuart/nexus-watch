# W10 worker fixes — ready for lead commit

Changes are UNCOMMITTED. No network, live database, migration, dependency install,
deployment, commit or push was performed. Concurrent UI/service-worker changes
belong to their owners.

- **W10-02 FIXED:** NWS, USGS and KEV validate document and required record fields before absence handling. Malformed collections/records fail the read as `could_not_read` and preserve last-good state as stale. Genuine empty collections and NWS Test/Exercise exclusions remain valid. Reducer regressions cover malformed-only and mixed valid/malformed responses.
- **W10-03 FIXED:** Checked/verified cases retain their historical values and provenance; matching live observations publish independently as events and Brief lines. Revised values, terminal status and failed-read stale carries remain visible, with reciprocal historical/live IDs. Regression uses the actual `cy-E3` identity and a corrected KEV due date.
- **W10-04 FIXED:** NWS fetches `alerts/active?area=CA` plus `alerts/active?severity=Severe,Extreme`, deduplicates overlap, validates both scopes, rejects incomplete pages, and states the public scope in coverage. Generic User-Agent; zone keys derive from issuer records. The former hard-coded county/marine pair and WATCH mapping are removed. The saved historical fixture now produces two eligible alerts; its moderate marine alert is outside the new scope.
- **W10-05 FIXED (worker half):** Curated FAA programmes receive `live_check` membership from the latest successful FAA snapshot, excluding terminal, stale and older-read records. Failed/missing reads produce unknown membership. Checks propagate to Brief lines, alongside an evidenced `nas_listing` summary for successful reads, including an empty programme list. UI priority gating remains the UI owner's half.
- **W10-06 FIXED:** Federal Register fingerprints use issuer-document content hashes, retaining observed hashes across page eviction. Query count/description/page membership changes do not create revisions; changed document content and additional thread versions do. Parser version advances to rebaseline prior snapshots. Tests cover identical reads, unrelated additions/removals, fixed-size page eviction/reappearance, current and historical document corrections, and new versions.
- **W10-07 FIXED:** Brief `counts` and `counts_by_lens` exclude stale/failed events using the client's stale rules; `carried` reports excluded in-window records separately. A successful-read→failed-read regression feeds generated editions into the actual TypeScript `parseEdition`/`currentItems` consumer and compares every lens.

## Verification

- Python: **40 tests passed**, including all saved adapters and W10 regressions.
- Typecheck, lint, format check and build: **passed**. Lint has five existing warnings in `api/og.ts` and `api/v1/docs.test.ts`, no errors.
- `npm test`: **2053 passed, 1 failed**. The existing FX self-contained subprocess test cannot create the `tsx` CLI IPC socket in this sandbox (`listen EPERM`). All equivalent FX subprocess assertions passed using `node --import tsx`; the repository test is unchanged.
- `npm run guards`: the CLI launchers encounter the same sandbox IPC restriction. **All ten guards passed** when invoked with `node --import tsx` using their package-script arguments. The optional collector DB check has no configured database connection.
- `bash scripts/scan-secrets.sh --all`: **clean**.
- Independent review found one additional Federal Register page-eviction edge; fixed with a failing-then-passing regression. Follow-up review found no remaining issues in the assigned worker scope.

Primary new regression file: `api/_live/tests/test_w10.py`. Runtime changes are
limited to the four affected adapters, the revision reducer and the edition
builder, plus worker documentation and the NWS fixture count.
