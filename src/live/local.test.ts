import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readLocal, writeLocal, parseLocal, calculateKit, historyFor } from './local';
import { item } from './test-fixtures';

const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => store.set(key, value),
  clear: () => store.clear(),
});
beforeEach(() => store.clear());
describe('device-only state', () => {
  it('starts empty and rejects malformed imports without altering saved data', () => {
    expect(readLocal('watch').value.items).toEqual([]);
    const data = parseLocal(
      'watch',
      JSON.stringify({
        version: 1,
        items: [{ id: 'local-1', label: 'My item', match_key: 'test-key', enabled: true, type: 'vendor' }],
      }),
    );
    expect(writeLocal('watch', data)).toBe(true);
    expect(() => parseLocal('watch', '{')).toThrow();
    expect(readLocal('watch').value.items).toEqual(data.items);
  });
  it('never sends local values over the network', () => {
    const fetcher = vi.spyOn(globalThis, 'fetch');
    const data = parseLocal('watch', JSON.stringify({ version: 1, items: [] }));
    writeLocal('watch', data);
    readLocal('watch');
    expect(fetcher).not.toHaveBeenCalled();
    fetcher.mockRestore();
  });
  it('reports blocked storage without claiming to save', () => {
    const spy = vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(writeLocal('kit', { version: 1, items: [], inputs: {} })).toBe(false);
    spy.mockRestore();
  });
});
describe('range planning', () => {
  it('leaves missing pet demand and unknown quantities unknown', () => {
    expect(calculateKit({}).water).toBeNull();
    expect(
      calculateKit({ water: { min: 5, max: 20 }, people: { min: 3, max: 4 }, waterRate: { min: 1, max: 1 } }).water,
    ).toBeNull();
  });
  it('uses adverse and favorable endpoints rather than a midpoint', () => {
    expect(
      calculateKit({
        water: { min: 5, max: 20 },
        people: { min: 3, max: 4 },
        waterRate: { min: 1, max: 1 },
        petWater: { min: 0, max: 0 },
      }).water,
    ).toEqual({ min: 1.25, max: 20 / 3 });
  });
  it('never divides by a zero daily rate', () => {
    expect(
      calculateKit({ fuel: { min: 10, max: 20 }, burn: { min: 0, max: 0 }, hours: { min: 2, max: 4 } }).fuel,
    ).toBeNull();
  });
  it('computes conservative battery-only coverage when generator inputs are unavailable', () => {
    expect(
      calculateKit({ battery: { min: 4, max: 6 }, load: { min: 2, max: 3 }, solar: { min: 0, max: 0 } }).power,
    ).toEqual({ min: 4 / 3, max: 3 });
  });
  it('uses stored event history only, with no invented series', () => {
    expect(historyFor([], 'key')).toEqual([]);
    expect(historyFor([item({ watch_keys: ['key'] })], 'key')).toEqual([{ day: '2026-11-30', count: 1 }]);
  });
});
