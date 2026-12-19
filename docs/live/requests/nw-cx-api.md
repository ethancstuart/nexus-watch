# Worker storage contract, 2026-11-30

Migration: `docs/migrations/2026-11-30-live-editions.sql`. Public snapshot in `live_editions.body` (jsonb); newest read: `ORDER BY created_at DESC, id DESC LIMIT 1`. Columns: id, created_at, edition_id, contract, body, size_bytes. Body is the fixed edition/1 contract. Worker rejects encoded bodies over 4,000,000 bytes.

Do not query live_reads or live_state from the public API: raw bodies and internal snapshots are worker-only. Apply the additive migration before enabling the new cron routes; this seat does not apply it or deploy. Existing DATABASE_URL and CRON_SECRET names are required, with pg8000 installed by Vercel from requirements.txt.

The runtime uses seven adapter snapshots and a transaction advisory lock. Failure-only runs preserve the latest successful as_of; first-run failures fall back to the last actual curated read. Never-run feeds remain visible as could_not_read. Approved forecast F-C1 has no registered body hash in the source: its null value and explanation are preserved, not fabricated.
