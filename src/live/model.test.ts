import { describe, expect, it, vi } from 'vitest';
import { parseEdition, loadEdition, lensWindow, lensKeep, currentItems, topFive } from './model';
import { fixture, item } from './test-fixtures';

describe('public edition boundary', () => {
  it('requires the fixed contract and all public collections', () => {
    expect(parseEdition(fixture()).events).toHaveLength(1);
    expect(() => parseEdition({})).toThrow();
    const data = fixture();
    delete (data.files as Record<string, unknown>).events;
    expect(() => parseEdition(data)).toThrow();
  });
  it('rejects invented records and private top-level files', () => {
    const data = fixture();
    data.files.events.events[0].sample = true;
    expect(() => parseEdition(data)).toThrow();
    expect(() => parseEdition({ ...fixture(), files: { ...fixture().files, kit: {} } })).toThrow();
  });
  it('withholds claims without provenance, strength or evidence', () => {
    const data = fixture();
    data.files.events.events.push(
      item({ id: 'unlabelled', checked: false }),
      item({ id: 'unsourced', evidence_ids: [] }),
      item({ id: 'inferred', kind: 'INFERENCE' }),
    );
    expect(parseEdition(data).events).toHaveLength(1);
    expect(parseEdition(data).withheld).toBe(3);
  });
  it('keeps approved cards whose real fingerprint is pending lock', () => {
    const data = fixture();
    (data.files.forecasts.forecasts as Record<string, unknown>[]).push(
      item({ kind: 'FORECAST', status: 'APPROVED', body_sha256: null, body_sha256_note: 'Pending lock' }),
    );
    expect(parseEdition(data).forecasts).toHaveLength(1);
  });
  it('requests only the edition and exposes unavailable responses', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{"error":"no_edition"}', { status: 503 }));
    expect(await loadEdition(fetcher)).toEqual({ ok: false, reason: 'No edition is available yet (503).' });
    expect(fetcher).toHaveBeenCalledWith('/api/v2/edition', expect.objectContaining({ cache: 'no-store' }));
    fetcher.mockRejectedValue(new Error('private text must never escape'));
    expect(await loadEdition(fetcher)).toEqual({ ok: false, reason: 'The edition request failed. Try again.' });
  });
});

describe('edition windows and labels', () => {
  it('uses seven days for Markets and tagged-only Readiness', () => {
    const model = parseEdition(fixture());
    expect(Date.parse(lensWindow(model, 'markets').to) - Date.parse(lensWindow(model, 'markets').from)).toBe(
      7 * 86400000,
    );
    expect(lensKeep(item({ domain: 'hazards', lenses: ['all'] }), 'readiness', model)).toBe(false);
    expect(lensKeep(item({ domain: 'markets', lenses: ['all'] }), 'markets', model)).toBe(true);
  });
  it('does not count stale, future or earlier items as current', () => {
    const model = parseEdition(fixture());
    const rows = [
      item(),
      item({ stale: true }),
      item({ time: { iso: '2020-01-01' } }),
      item({ time: { iso: '2099-01-01' } }),
    ];
    expect(currentItems(rows, model, 'all')).toHaveLength(1);
    expect(topFive(rows, model, 'all').some((row) => row.stale)).toBe(false);
  });
});

describe('W10-05: Travel needs current successful FAA membership', () => {
  const at = '2026-11-30T13:30:00Z';
  function modelWithFaa(health = 'ok') {
    const data = fixture();
    (data.meta.adapters as Record<string, unknown>[]).push({ adapter: 'faa_nas', health, read_at: at });
    return parseEdition(data);
  }
  const programme = (extra: Record<string, unknown> = {}) =>
    item({
      id: 'faa-programme',
      domain: 'aviation',
      layer: 'airport',
      title: 'Historical FAA programme',
      active_as_read: true,
      as_read: { active: true, at: '2026-11-29T21:44:18Z' },
      relevance: 1,
      ...extra,
    });
  it.each([
    undefined,
    { listed: false, read_at: at },
    { listed: true, read_at: '2026-11-29T21:44:18Z' },
    { listed: true },
  ])('keeps absent or unreconciled programmes out of the top five: %j', (live_check) => {
    expect(topFive([programme({ live_check }), item()], modelWithFaa(), 'travel').map((r) => r.id)).toEqual([
      'event-1',
    ]);
  });
  it('prioritizes a programme explicitly listed at the latest successful read', () => {
    expect(
      topFive([item(), programme({ live_check: { listed: true, read_at: at } })], modelWithFaa(), 'travel')[0].id,
    ).toBe('faa-programme');
  });
  it.each(['EXPIRED', 'CANCELLED'])(
    'does not lead with a terminal programme even if a previous check said listed: %s',
    (status) => {
      expect(
        topFive([programme({ status, live_check: { listed: true, read_at: at } })], modelWithFaa(), 'travel'),
      ).toEqual([]);
    },
  );
  it.each(['degraded', 'could_not_read'])(
    'does not prioritize historical activity after a failed FAA read: %s',
    (health) => {
      expect(
        topFive([programme({ live_check: { listed: true, read_at: at } })], modelWithFaa(health), 'travel'),
      ).toEqual([]);
    },
  );
  it('accepts a current machine-read FAA programme, but not its stale carry', () => {
    const live = programme({ provenance: 'live', issuer: 'faa_nas', read_at: at });
    expect(topFive([live], modelWithFaa(), 'travel')).toHaveLength(1);
    expect(topFive([{ ...live, stale: true }], modelWithFaa(), 'travel')).toEqual([]);
  });
});
