import { row, rows, str, strings, num, type Row } from './model';
export type LocalKind = 'watch' | 'kit';
export interface Range {
  min: number;
  max: number;
}
export interface LocalData {
  version: 1;
  items: Row[];
  inputs?: Record<string, Range>;
}
const key = (kind: LocalKind) => `nw.live.${kind}.v1`;
export const emptyLocal = (): LocalData => ({ version: 1, items: [], inputs: {} });
export function range(value: unknown): Range | null {
  const r = row(value),
    min = num(r.min),
    max = num(r.max);
  return min !== null && max !== null && min >= 0 && max >= min && max <= 1e9 ? { min, max } : null;
}
export function parseLocal(kind: LocalKind, text: string): LocalData {
  if (text.length > 250000) throw new Error('File too large. Limit: 250 KB.');
  let input: Row;
  try {
    input = row(JSON.parse(text));
  } catch {
    throw new Error('Invalid JSON. Existing data was kept.');
  }
  if (input.version !== 1 || !Array.isArray(input.items) || input.items.length > 200)
    throw new Error('Expected version 1 and at most 200 items.');
  const ids = new Set<string>();
  const items = input.items.map((value: unknown) => {
    const r = row(value),
      id = str(r.id),
      label = str(r.label);
    if (!id || id.length > 100 || ids.has(id) || !label.trim() || label.length > 200 || r.sample === true)
      throw new Error('Each item needs a unique id and a label of at most 200 characters.');
    ids.add(id);
    if (kind === 'watch') {
      const match = str(r.match_key);
      if (
        !match.trim() ||
        match.length > 200 ||
        !['entity', 'place', 'region', 'vendor', 'product', 'system'].includes(str(r.type)) ||
        typeof r.enabled !== 'boolean'
      )
        throw new Error('Watch items need a match key, type and enabled flag.');
      return { id, label, match_key: match, type: str(r.type), enabled: r.enabled };
    }
    if (
      str(r.note).length > 1000 ||
      str(r.unit).length > 40 ||
      str(r.category).length > 60 ||
      (r.quantity != null && !range(r.quantity))
    )
      throw new Error('Invalid kit quantity or text.');
    return { id, label, category: str(r.category), unit: str(r.unit), note: str(r.note), quantity: range(r.quantity) };
  });
  const inputs: Record<string, Range> = {};
  if (kind === 'kit')
    for (const [name, value] of Object.entries(row(input.inputs))) {
      if (!INPUTS.some((field) => field.key === name) || !range(value))
        throw new Error('Invalid calculator input range.');
      const bounds = range(value)!;
      if (name === 'people' && (bounds.min < 1 || !Number.isInteger(bounds.min) || !Number.isInteger(bounds.max)))
        throw new Error('People must be positive whole numbers.');
      if (name === 'hours' && bounds.max > 24) throw new Error('Run hours cannot exceed 24 per day.');
      inputs[name] = bounds;
    }
  return { version: 1, items, inputs };
}
export function readLocal(kind: LocalKind): { value: LocalData; error?: string } {
  try {
    const stored = window.localStorage.getItem(key(kind));
    return { value: stored ? parseLocal(kind, stored) : emptyLocal() };
  } catch {
    return { value: emptyLocal(), error: 'Could not read saved device data. It has not been overwritten.' };
  }
}
export function writeLocal(kind: LocalKind, value: LocalData): boolean {
  try {
    const safe = parseLocal(kind, JSON.stringify(value));
    window.localStorage.setItem(key(kind), JSON.stringify(safe));
    return true;
  } catch {
    return false;
  }
}
export function exportLocal(kind: LocalKind, data: LocalData): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob),
    anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `nexuswatch-${kind}.json`;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
export function historyFor(events: Row[], match: string): { day: string; count: number }[] {
  const days = new Map<string, number>();
  for (const event of events.filter((e) => strings(e.watch_keys).includes(match))) {
    const times = [str(row(event.time).iso), ...rows(event.revisions).map((r) => str(r.issuer_time))]
      .filter((t) => Number.isFinite(Date.parse(t)))
      .sort();
    const latest = times.at(-1);
    if (latest) {
      const day = latest.slice(0, 10);
      days.set(day, (days.get(day) ?? 0) + 1);
    }
  }
  return [...days].sort(([a], [b]) => a.localeCompare(b)).map(([day, count]) => ({ day, count }));
}
export const INPUTS = [
  { key: 'people', label: 'People', unit: 'people' },
  { key: 'water', label: 'Stored water', unit: 'gallons' },
  { key: 'waterRate', label: 'Water per person per day', unit: 'gal/person/day' },
  { key: 'petWater', label: 'Total pet water per day (enter 0 if none)', unit: 'gal/day' },
  { key: 'foodDays', label: 'Owner-stated food coverage, including pets', unit: 'days' },
  { key: 'medicationDays', label: 'Owner-stated medication coverage', unit: 'days' },
  { key: 'fuel', label: 'Stored fuel', unit: 'gallons' },
  { key: 'burn', label: 'Burn rate at planned load', unit: 'gal/hour' },
  { key: 'hours', label: 'Generator run time', unit: 'hours/day' },
  { key: 'output', label: 'Average generator output', unit: 'kW' },
  { key: 'battery', label: 'Usable battery energy', unit: 'kWh' },
  { key: 'load', label: 'Total daily load, including comms', unit: 'kWh/day' },
  { key: 'solar', label: 'Daily solar output (enter 0 if none)', unit: 'kWh/day' },
];
const combine = (a: Range | null, b: Range | null, fn: (x: number, y: number) => number): Range | null => {
  if (!a || !b) return null;
  const values = [fn(a.min, b.min), fn(a.min, b.max), fn(a.max, b.min), fn(a.max, b.max)];
  return values.every(Number.isFinite) ? { min: Math.min(...values), max: Math.max(...values) } : null;
};
const multiply = (a: Range | null, b: Range | null) => combine(a, b, (x, y) => x * y);
const divide = (a: Range | null, b: Range | null) => (b && b.min > 0 ? combine(a, b, (x, y) => x / y) : null);
export function calculateKit(inputs: Record<string, Range>): Record<string, Range | null> {
  const get = (name: string) => range(inputs[name]);
  const water = divide(
    get('water'),
    combine(multiply(get('people'), get('waterRate')), get('petWater'), (a, b) => a + b),
  );
  const waterHeat = divide(
    get('water'),
    combine(multiply(multiply(get('people'), get('waterRate')), { min: 2, max: 2 }), get('petWater'), (a, b) => a + b),
  );
  const fuel = divide(get('fuel'), multiply(get('burn'), get('hours')));
  const generation = multiply(get('output'), get('hours'));
  const countedFuel = fuel && generation ? fuel : { min: 0, max: 0 };
  const countedGeneration = fuel && generation ? generation : { min: 0, max: 0 };
  const battery = get('battery'),
    load = get('load'),
    solar = get('solar');
  // Every endpoint is evaluated; no household midpoint, fuel lifetime or solar rate is invented.
  let power: Range | null = null;
  if (battery && load && solar) {
    const values: number[] = [];
    for (const B of [battery.min, battery.max])
      for (const L of [load.min, load.max])
        for (const S of [solar.min, solar.max])
          for (const F of [countedFuel.min, countedFuel.max])
            for (const G of [countedGeneration.min, countedGeneration.max]) {
              const during = Math.max(L - S - G, 0),
                after = L - S;
              values.push(
                Math.min(
                  30,
                  during > 0 && during * F >= B ? B / during : after <= 0 ? 30 : F + (B - during * F) / after,
                ),
              );
            }
    power = { min: Math.min(...values), max: Math.max(...values) };
  }
  const food = get('foodDays'),
    medications = get('medicationDays');
  const essential = [water, food, medications, power];
  const household = essential.every((r): r is Range => r !== null)
    ? { min: Math.min(...essential.map((r) => r.min)), max: Math.min(...essential.map((r) => r.max)) }
    : null;
  return { water, waterHeat, food, medications, fuel, power, household };
}
export const FORMULAS: Record<string, string> = {
  water: 'stored water ÷ (people × water per person per day + total pet water per day)',
  waterHeat: 'stored water ÷ (2 × people × water per person per day + total pet water per day); sensitivity only',
  food: 'owner-stated days, including pets',
  medications: 'owner-stated days',
  fuel: 'stored fuel ÷ (burn rate × run hours per day)',
  power:
    'Generator excluded unless fuel lifetime and output are both quantified. F = counted fuel days; G = counted output × hours; dA = max(load − solar − G, 0). If dA × F ≥ battery and dA > 0: battery ÷ dA. Otherwise F + remaining battery ÷ (load − solar). Capped at 30 days; no surplus recharge assumed.',
  household: 'minimum of water, food, medications and power; all four are required in this conservative planning view',
};
