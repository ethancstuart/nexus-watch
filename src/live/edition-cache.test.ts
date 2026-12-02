import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { loadEdition } from './model';
import { fixture } from './test-fixtures';
import { renderLive } from '../pages/live';

const source = readFileSync('public/sw.js', 'utf8');
const origin = 'https://nexuswatch.dev';
/** Dispatch through the real worker fetch listener, including its Cache Storage writes. */
function worker(network: () => Promise<Response>, initial?: Response) {
  const handlers: Record<string, (event: unknown) => void> = {};
  let cached = initial;
  const fetchNetwork = vi.fn(network);
  runInNewContext(source, {
    self: {
      location: { origin },
      addEventListener: (name: string, fn: (event: unknown) => void) => {
        handlers[name] = fn;
      },
      skipWaiting() {},
      clients: { claim() {} },
    },
    caches: {
      open: async () => ({
        put: async (_request: unknown, response: Response) => {
          cached = response.clone();
        },
      }),
      match: async () => cached?.clone(),
    },
    fetch: fetchNetwork,
    URL,
    Response,
    Headers,
    Date,
    JSON,
    String,
    parseInt,
  });
  const request: typeof fetch = async (input) => {
    let result: Promise<Response> | undefined;
    handlers.fetch({
      request: { url: new URL(String(input), origin).href, mode: 'cors' },
      respondWith: (response: Promise<Response>) => {
        result = response;
      },
    });
    if (!result) throw new Error('Request was not intercepted');
    return result;
  };
  return { request, fetchNetwork };
}
function cachedEdition(ageMinutes?: number) {
  return new Response(JSON.stringify(fixture()), {
    headers: ageMinutes === undefined ? {} : { 'x-sw-cached-at': String(Date.now() - ageMinutes * 60000) },
  });
}
const offline = async (): Promise<Response> => {
  throw new TypeError('offline');
};
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

describe('W10-01: worker fallbacks are failed latest reads', () => {
  it.each([1, 120, undefined])(
    'marks a cached fallback stale at age %s minutes, including unknown age',
    async (age) => {
      const sw = worker(offline, cachedEdition(age));
      const response = await sw.request('/api/v2/edition');
      expect(response.headers.get('x-sw-stale')).toBe('true');
      const result = await loadEdition(sw.request);
      expect(result.ok).toBe(false);
      expect('cached' in result && result.cached?.meta.as_of).toBe(fixture().meta.as_of);
      expect(sw.fetchNetwork).toHaveBeenCalledTimes(2);
    },
  );
  it('shows the exact failed-request banner while retaining cached content and Retry', async () => {
    const sw = worker(offline, cachedEdition(1));
    vi.spyOn(globalThis, 'fetch').mockImplementation(sw.request);
    const root = document.createElement('div');
    document.body.append(root);
    await renderLive(root, 'brief');
    expect(root.textContent).toContain(
      `Showing the last edition we could read, from ${fixture().meta.as_of} — latest request failed`,
    );
    expect(root.textContent).toContain('Overnight in 60 seconds');
    expect([...root.querySelectorAll('button')].some((b) => b.textContent === 'Try again')).toBe(true);
    [...root.querySelectorAll('button')].find((b) => b.textContent === 'Travel')!.click();
    expect(root.textContent).toContain('latest request failed');
  });
  it('caches a real success, then labels fallback and clears the warning on recovery', async () => {
    const network = vi
      .fn()
      .mockResolvedValueOnce(cachedEdition())
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(cachedEdition());
    const sw = worker(network);
    expect((await loadEdition(sw.request)).ok).toBe(true);
    expect((await loadEdition(sw.request)).ok).toBe(false);
    expect((await loadEdition(sw.request)).ok).toBe(true);
  });
  it('clears the cached warning after a successful Retry in the rendered shell', async () => {
    const network = vi.fn().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(cachedEdition());
    vi.spyOn(globalThis, 'fetch').mockImplementation(worker(network, cachedEdition(1)).request);
    const root = document.createElement('div');
    document.body.append(root);
    await renderLive(root, 'coverage');
    expect(root.textContent).toContain('latest request failed');
    [...root.querySelectorAll('button')].find((b) => b.textContent === 'Try again')!.click();
    await vi.waitFor(() =>
      expect(root.querySelector('.live-header')?.textContent).toContain(`Edition ${fixture().meta.edition_id}`),
    );
    expect(root.textContent).not.toContain('latest request failed');
  });
  it('marks fallbacks on other v2 endpoints, leaving their network request first', async () => {
    const sw = worker(offline, cachedEdition(1));
    expect((await sw.request('/api/v2/status')).headers.get('x-sw-stale')).toBe('true');
    expect(sw.fetchNetwork).toHaveBeenCalledTimes(1);
  });
  it('uses a marked fallback for HTTP 503, never caching the error response', async () => {
    const sw = worker(async () => new Response('{"error":"no_edition"}', { status: 503 }), cachedEdition(1));
    const result = await loadEdition(sw.request);
    expect(result.ok).toBe(false);
    expect('cached' in result && result.cached?.meta.as_of).toBe(fixture().meta.as_of);
  });
  it('without a cached copy, stays a visible could-not-read failure', async () => {
    expect(await loadEdition(worker(offline).request)).toEqual({
      ok: false,
      reason: 'No edition is available yet (503).',
    });
  });
  it('does not render an invalid cached body', async () => {
    const result = await loadEdition(worker(offline, new Response('{}')).request);
    expect(result.ok).toBe(false);
    expect('cached' in result).toBe(false);
  });
  it('recognizes a young unmarked fallback from the previously installed worker', async () => {
    const result = await loadEdition(vi.fn().mockResolvedValue(cachedEdition(1)));
    expect(result.ok).toBe(false);
    expect('cached' in result && result.cached?.meta.as_of).toBe(fixture().meta.as_of);
  });
  it('preserves the legacy API fallback policy', async () => {
    const response = await worker(offline, cachedEdition(1)).request('/api/v1/brief');
    expect(response.status).toBe(200);
    expect(response.headers.get('x-sw-stale')).toBeNull();
  });
});
