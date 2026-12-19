import type { VercelRequest, VercelResponse } from '@vercel/node';
import { latestLiveEdition, liveJson } from '../_lib/liveEdition.js';

export const config = { runtime: 'nodejs' };

export default async function handler(req: VercelRequest, res: VercelResponse) {
  // Age changes even when the edition does not. Do not validate it with the edition's ETag.
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.setHeader('Allow', 'GET, HEAD');
    return liveJson(req, res, 405, { error: 'method_not_allowed' });
  }

  try {
    const edition = await latestLiveEdition();
    if (!edition) return liveJson(req, res, 503, { error: 'no_edition' });

    const { edition_id, as_of, adapters } = edition.body.meta;
    return liveJson(req, res, 200, {
      edition_id,
      as_of,
      age_minutes: Math.max(0, (Date.now() - Date.parse(as_of)) / 60_000),
      adapters,
    });
  } catch {
    return liveJson(req, res, 503, { error: 'edition_unavailable' });
  }
}
