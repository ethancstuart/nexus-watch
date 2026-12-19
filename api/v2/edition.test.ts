import type { VercelRequest, VercelResponse } from '@vercel/node';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import editionHandler from './edition.js';
import healthHandler from './live-health.js';

const { sql, neon } = vi.hoisted(() => {
  const sql = vi.fn();
  return { sql, neon: vi.fn(() => sql) };
});
vi.mock('@neondatabase/serverless', () => ({ neon }));

function storedEdition() {
  return {
    edition_id: '2026-11-30T13:30:00Z',
    created_at: '2026-11-30T13:31:00Z',
    contract: 'edition/1',
    size_bytes: 1024,
    body: {
      meta: {
        edition_id: '2026-11-30T13:30:00Z',
        as_of: '2026-11-30T13:00:00Z',
        window: { from: '2026-11-29T13:00:00Z', to: '2026-11-30T13:00:00Z' },
        adapters: [
          { adapter: 'usgs', health: 'ok', read_at: '2026-11-30T13:00:00Z', items: 0, note: '' },
          {
            adapter: 'nws',
            health: 'could_not_read',
            read_at: '2026-11-30T13:30:00Z',
            items: 0,
            note: 'Issuer feed could not be read.',
          },
          {
            adapter: 'ai_feeds',
            health: 'degraded',
            read_at: '2026-11-30T13:00:00Z',
            items: 0,
            note: 'One feed could not be parsed.',
          },
        ],
        generator: 'live-build/1',
        contract: 'edition/1',
      },
      files: {
        domains: {},
        brief: {},
        events: {},
        evidence: {},
        links: {},
        coverage: {},
        forecasts: {},
        guidance: {},
        'readiness-rules': {},
      },
    },
  };
}

function response() {
  const result = {
    statusCode: 200,
    headers: {} as Record<string, string | number | readonly string[]>,
    body: undefined as unknown,
    ended: false,
    setHeader(name: string, value: string | number | readonly string[]) {
      this.headers[name.toLowerCase()] = value;
      return this;
    },
    status(code: number) {
      this.statusCode = code;
      return this;
    },
    json(body: unknown) {
      this.body = body;
      this.ended = true;
      return this;
    },
    end() {
      this.ended = true;
      return this;
    },
  };
  return result;
}

async function invoke(handler = editionHandler, request: Partial<VercelRequest> = {}) {
  const res = response();
  await handler(
    { method: 'GET', headers: {}, query: {}, ...request } as VercelRequest,
    res as unknown as VercelResponse,
  );
  return res;
}

beforeEach(() => {
  vi.resetAllMocks();
  neon.mockReturnValue(sql);
  vi.stubEnv('DATABASE_URL', 'postgresql://test.invalid/live');
  sql.mockResolvedValue([storedEdition()]);
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-11-30T13:40:30Z'));
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.useRealTimers();
});

describe.each([
  ['edition', editionHandler],
  ['live-health', healthHandler],
] as const)('%s availability and read-only boundary', (_name, handler) => {
  it.each(['POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])('rejects %s before database access', async (method) => {
    const res = await invoke(handler, { method });
    expect(res.statusCode).toBe(405);
    expect(res.headers.allow).toBe('GET, HEAD');
    expect(res.body).toEqual({ error: 'method_not_allowed' });
    expect(neon).not.toHaveBeenCalled();
  });

  it('returns an uncached 503 when no edition exists', async () => {
    sql.mockResolvedValue([]);
    const res = await invoke(handler, { headers: { 'if-none-match': '*' } });
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'no_edition' });
    expect(res.headers['cache-control']).toBe('no-store');
    expect(res.headers.etag).toBeUndefined();
  });

  it('returns no_edition when the table has not been migrated', async () => {
    sql.mockRejectedValue({ code: '42P01', message: 'relation does not exist' });
    const res = await invoke(handler);
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'no_edition' });
  });

  it('does not expose database errors or disguise an outage as an empty edition', async () => {
    sql.mockRejectedValue(new Error('Connection failed: sensitive connection details'));
    const res = await invoke(handler);
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'edition_unavailable' });
    expect(res.headers['cache-control']).toBe('no-store');
  });

  it('fails closed when DATABASE_URL is absent', async () => {
    vi.stubEnv('DATABASE_URL', '');
    const res = await invoke(handler);
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'edition_unavailable' });
    expect(neon).not.toHaveBeenCalled();
  });

  it('never uses request input in SQL and selects one newest row deterministically', async () => {
    const attack = "'; DROP TABLE live_editions; --";
    await invoke(handler, {
      query: { edition_id: attack, limit: attack, sort: attack },
      headers: { 'if-none-match': attack },
      body: { contract: attack },
    });
    expect(sql).toHaveBeenCalledTimes(1);
    const [parts, ...parameters] = sql.mock.calls[0];
    expect(Array.isArray(parts.raw)).toBe(true);
    const query = parts.join('?').replace(/\s+/g, ' ').trim();
    expect(query).toMatch(/^SELECT .+ FROM live_editions ORDER BY created_at DESC, id DESC LIMIT 1$/);
    expect(query).not.toContain(attack);
    expect(parameters).not.toContain(attack);
    expect(parameters).toEqual([]);
  });

  it('serves HEAD with the GET status and no body', async () => {
    const res = await invoke(handler, { method: 'HEAD' });
    expect(res.statusCode).toBe(200);
    expect(res.body).toBeUndefined();
    expect(res.ended).toBe(true);
    expect(res.headers['content-type']).toBe('application/json; charset=utf-8');
  });

  it('suppresses the error body on HEAD too', async () => {
    sql.mockResolvedValue([]);
    const res = await invoke(handler, { method: 'HEAD' });
    expect(res.statusCode).toBe(503);
    expect(res.body).toBeUndefined();
    expect(res.ended).toBe(true);
  });

  it('does not serve an incompatible edition contract', async () => {
    sql.mockResolvedValue([{ ...storedEdition(), contract: 'edition/2' }]);
    const res = await invoke(handler);
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'edition_unavailable' });
  });
});

describe('GET /api/v2/edition caching', () => {
  it('serves the stored body as-is with the required cache policy and a strong ETag', async () => {
    const res = await invoke();
    expect(res.statusCode).toBe(200);
    expect(res.body).toEqual(storedEdition().body);
    expect(res.headers['cache-control']).toBe('public, s-maxage=60, stale-while-revalidate=300');
    expect(res.headers.etag).toMatch(/^"[^"]+"$/);
  });

  it.each(['exact', 'weak', 'list', 'wildcard', 'head'])('returns a bodyless 304 for %s matches', async (kind) => {
    const etag = (await invoke()).headers.etag as string;
    const header = { exact: etag, weak: `W/${etag}`, list: `"old", W/${etag}`, wildcard: '*', head: etag }[kind];
    const res = await invoke(editionHandler, {
      method: kind === 'head' ? 'HEAD' : 'GET',
      headers: { 'if-none-match': header },
    });
    expect(res.statusCode).toBe(304);
    expect(res.body).toBeUndefined();
    expect(res.ended).toBe(true);
    expect(res.headers.etag).toBe(etag);
    expect(res.headers['cache-control']).toBe('public, s-maxage=60, stale-while-revalidate=300');
  });

  it('returns the body for a stale validator', async () => {
    const res = await invoke(editionHandler, { headers: { 'if-none-match': '"older-edition"' } });
    expect(res.statusCode).toBe(200);
    expect(res.body).toEqual(storedEdition().body);
  });

  it('keeps validators stable but changes them when either edition ID or size changes', async () => {
    const initial = (await invoke()).headers.etag;
    expect((await invoke()).headers.etag).toBe(initial);
    sql.mockResolvedValue([{ ...storedEdition(), size_bytes: 1025 }]);
    expect((await invoke()).headers.etag).not.toBe(initial);
    const next = storedEdition();
    next.edition_id = next.body.meta.edition_id = '2026-11-30T14:00:00Z';
    sql.mockResolvedValue([next]);
    expect((await invoke()).headers.etag).not.toBe(initial);
  });
});

describe('GET /api/v2/live-health', () => {
  it('preserves failed/degraded adapters and measures minutes since the last successful read', async () => {
    const res = await invoke(healthHandler);
    expect(res.statusCode).toBe(200);
    expect(res.body).toEqual({
      edition_id: '2026-11-30T13:30:00Z',
      as_of: '2026-11-30T13:00:00Z',
      age_minutes: 40.5,
      adapters: storedEdition().body.meta.adapters,
    });
    expect(res.headers['cache-control']).toBe('no-store');
  });

  it('keeps age live even when the edition has not changed', async () => {
    vi.setSystemTime(new Date('2026-11-30T14:00:00Z'));
    const res = await invoke(healthHandler, { headers: { 'if-none-match': '*' } });
    expect(res.statusCode).toBe(200);
    expect(res.body).toHaveProperty('age_minutes', 60);
    expect(res.headers.etag).toBeUndefined();
  });

  it('clamps negative age caused by clock skew to zero', async () => {
    vi.setSystemTime(new Date('2026-11-30T12:59:00Z'));
    expect((await invoke(healthHandler)).body).toHaveProperty('age_minutes', 0);
  });

  it('does not report a malformed timestamp as fresh', async () => {
    const row = storedEdition();
    row.body.meta.as_of = 'invalid';
    sql.mockResolvedValue([row]);
    const res = await invoke(healthHandler);
    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({ error: 'edition_unavailable' });
  });
});
