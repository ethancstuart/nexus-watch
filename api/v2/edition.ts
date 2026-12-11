import type { VercelRequest, VercelResponse } from '@vercel/node';
import { latestLiveEdition, liveEditionEtag, liveJson, matchesEditionEtag } from '../_lib/liveEdition.js';

export const config = { runtime: 'nodejs' };

export default async function handler(req: VercelRequest, res: VercelResponse) {
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.setHeader('Allow', 'GET, HEAD');
    return liveJson(req, res, 405, { error: 'method_not_allowed' });
  }

  try {
    const edition = await latestLiveEdition();
    if (!edition) return liveJson(req, res, 503, { error: 'no_edition' });

    const etag = liveEditionEtag(edition);
    res.setHeader('ETag', etag);
    res.setHeader('Cache-Control', 'public, s-maxage=60, stale-while-revalidate=300');
    if (matchesEditionEtag(req.headers['if-none-match'], etag)) return res.status(304).end();
    return liveJson(req, res, 200, edition.body);
  } catch {
    // Driver errors can contain credentials or SQL details; never publish or log them.
    res.setHeader('Cache-Control', 'no-store');
    return liveJson(req, res, 503, { error: 'edition_unavailable' });
  }
}
