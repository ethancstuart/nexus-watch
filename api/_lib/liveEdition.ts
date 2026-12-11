import { createHash } from 'node:crypto';
import { neon } from '@neondatabase/serverless';
import type { VercelRequest, VercelResponse } from '@vercel/node';

export interface LiveAdapterHealth {
  adapter: string;
  health: 'ok' | 'degraded' | 'could_not_read';
  read_at: string | null;
  items: number;
  note: string;
}

export interface LiveEdition {
  edition_id: string;
  contract: 'edition/1';
  size_bytes: number;
  body: {
    meta: {
      edition_id: string;
      as_of: string;
      contract: 'edition/1';
      adapters: LiveAdapterHealth[];
      [key: string]: unknown;
    };
    files: Record<string, unknown>;
    [key: string]: unknown;
  };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Read only the newest snapshot; never fall back to an older contract or fabricate one. */
export async function latestLiveEdition(): Promise<LiveEdition | null> {
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) throw new Error('Edition database is not configured');

  const sql = neon(databaseUrl);
  let rows;
  try {
    rows = await sql`
      SELECT edition_id, contract, body, size_bytes
      FROM live_editions
      ORDER BY created_at DESC, id DESC
      LIMIT 1
    `;
  } catch (error: unknown) {
    // Undefined table is expected before the additive migration is applied.
    if (isObject(error) && error.code === '42P01') return null;
    throw error;
  }

  const row = rows[0];
  if (!row) return null;
  const body: unknown = row.body;
  if (
    row.contract !== 'edition/1' ||
    typeof row.edition_id !== 'string' ||
    !row.edition_id ||
    !Number.isSafeInteger(row.size_bytes) ||
    row.size_bytes < 0 ||
    !isObject(body) ||
    !isObject(body.meta) ||
    body.meta.contract !== 'edition/1' ||
    body.meta.edition_id !== row.edition_id ||
    typeof body.meta.as_of !== 'string' ||
    !Number.isFinite(Date.parse(body.meta.as_of)) ||
    !Array.isArray(body.meta.adapters) ||
    !isObject(body.files)
  ) {
    throw new Error('Invalid edition snapshot');
  }

  return row as LiveEdition;
}

/** The writer must keep edition IDs immutable; stored size is the second validator component. */
export function liveEditionEtag(edition: LiveEdition): string {
  const digest = createHash('sha256')
    .update(JSON.stringify([edition.edition_id, edition.size_bytes]))
    .digest('hex');
  return `"${digest}"`;
}

/** GET and HEAD use weak comparison for If-None-Match, even though our validator is strong. */
export function matchesEditionEtag(header: string | string[] | undefined, etag: string): boolean {
  const value = Array.isArray(header) ? header.join(',') : header;
  return (
    value?.split(',').some((candidate) => {
      const tag = candidate.trim();
      return tag === '*' || tag.replace(/^W\//, '') === etag;
    }) ?? false
  );
}

export function liveJson(req: VercelRequest, res: VercelResponse, status: number, body: unknown) {
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.status(status);
  return req.method === 'HEAD' ? res.end() : res.json(body);
}
