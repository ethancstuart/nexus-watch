/** The public edition is the only data source. Unknown JSON stays unknown until read. */
export type Row = Record<string, unknown>;
export type Lens = 'all' | 'travel' | 'security' | 'markets' | 'risk' | 'readiness';
export const LENSES: Lens[] = ['all', 'travel', 'security', 'markets', 'risk', 'readiness'];
export const DOMAINS = ['hazards', 'aviation', 'cyber', 'ai', 'energy', 'conflict', 'markets'];
export const row = (value: unknown): Row =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? (value as Row) : {};
export const rows = (value: unknown): Row[] =>
  Array.isArray(value) ? value.filter((v) => v !== null && typeof v === 'object' && !Array.isArray(v)) : [];
export const str = (value: unknown, fallback = ''): string =>
  typeof value === 'string' ? value : typeof value === 'number' ? String(value) : fallback;
export const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [];
export const num = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null;
export const idOf = (value: Row): string =>
  str(value.id || value.evidence_id || value.event_id || value.question_id || value.link_id);
export const healthy = (value: unknown): boolean => value === 'ok' || value === 'unchanged';
export function provenance(value: Row): string {
  if (value.sample !== false) return '';
  if (value.provenance === 'live' && str(value.read_at)) return 'LIVE';
  if (value.checked === true || value.provenance === 'checked') return 'CHECKED';
  if (value.verified === true || value.provenance === 'verified') return 'VERIFIED';
  return '';
}
export interface Edition {
  meta: Row;
  files: Record<string, Row>;
  domains: Row[];
  lenses: Row[];
  events: Row[];
  lines: Row[];
  links: Row[];
  forecasts: Row[];
  evidence: Map<string, Row>;
  coverage: Row[];
  guidance: Row[];
  rules: Row[];
  withheld: number;
}
const collections: Record<string, string> = {
  domains: 'domains',
  brief: 'lines',
  events: 'events',
  evidence: 'evidence',
  links: 'links',
  coverage: 'sources',
  forecasts: 'forecasts',
  guidance: 'items',
  'readiness-rules': 'rules',
};
function hasSample(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(hasSample);
  const object = row(value);
  return (
    object.sample === true ||
    Object.values(object).some((child) => child !== null && typeof child === 'object' && hasSample(child))
  );
}
export function sourced(value: Row, model: Pick<Edition, 'evidence'>): boolean {
  const ids = strings(value.evidence_ids);
  return ids.length > 0 && ids.every((id) => model.evidence.has(id));
}
export function claimOk(value: Row, model: Pick<Edition, 'evidence'>): boolean {
  return (
    !!provenance(value) &&
    ['FACT', 'INFERENCE', 'FORECAST'].includes(str(value.kind)) &&
    !!str(value.title || value.text) &&
    sourced(value, model) &&
    (value.kind !== 'INFERENCE' || ['weak', 'moderate', 'strong'].includes(str(value.strength)))
  );
}
export function linkOk(value: Row, model: Pick<Edition, 'evidence'>): boolean {
  return (
    value.sample === false &&
    sourced(value, model) &&
    (value.kind === 'FACT'
      ? !!str(value.quote || value.basis)
      : value.kind === 'INFERENCE' && ['weak', 'moderate', 'strong'].includes(str(value.strength)))
  );
}
export function parseEdition(input: unknown): Edition {
  const data = row(input),
    meta = row(data.meta),
    rawFiles = row(data.files);
  if (
    meta.contract !== 'edition/1' ||
    !str(meta.edition_id) ||
    !Number.isFinite(Date.parse(str(meta.as_of))) ||
    hasSample(data)
  )
    throw new Error('Invalid public edition');
  if (Object.keys(rawFiles).some((key) => !(key in collections))) throw new Error('Unexpected edition file');
  const win = row(meta.window);
  if (
    !Number.isFinite(Date.parse(str(win.from))) ||
    !Number.isFinite(Date.parse(str(win.to))) ||
    Date.parse(str(win.from)) > Date.parse(str(win.to))
  )
    throw new Error('Invalid edition window');
  const files: Record<string, Row> = {};
  for (const [file, collection] of Object.entries(collections)) {
    const document = row(rawFiles[file]);
    if (
      !Array.isArray(document[collection]) ||
      (document[collection] as unknown[]).some((v) => !v || typeof v !== 'object' || Array.isArray(v))
    )
      throw new Error('Incomplete public edition');
    files[file] = document;
  }
  const evidence = new Map(
    rows(files.evidence.evidence)
      .filter((e) => e.sample === false && idOf(e))
      .map((e) => [idOf(e), e]),
  );
  let withheld = 0;
  const claims = (values: unknown) =>
    rows(values).filter((value) => {
      const ok = claimOk(value, { evidence });
      if (!ok) withheld++;
      return ok;
    });
  const events = claims(files.events.events),
    lines = claims(files.brief.lines),
    guidance = claims(files.guidance.items);
  const links = rows(files.links.links).filter((value) => {
    const ok = linkOk(value, { evidence });
    if (!ok) withheld++;
    return ok;
  });
  const forecasts = claims(files.forecasts.forecasts).filter((value) => {
    const ok =
      ['REGISTERED', 'APPROVED', 'LAPSED'].includes(str(value.status)) &&
      (/^[a-f\d]{64}$/i.test(str(value.body_sha256)) ||
        (value.status === 'APPROVED' && value.body_sha256 == null && !!str(value.body_sha256_note)));
    if (!ok) withheld++;
    return ok;
  });
  return {
    meta,
    files,
    events,
    lines,
    links,
    forecasts,
    evidence,
    guidance,
    withheld,
    domains: rows(files.domains.domains),
    lenses: rows(files.domains.lenses),
    coverage: rows(files.coverage.sources),
    rules: rows(files['readiness-rules'].rules).filter((value) => linkOk(value, { evidence })),
  };
}
export type EditionResult = { ok: true; model: Edition } | { ok: false; reason: string; cached?: Edition };
export async function loadEdition(fetcher: typeof fetch = fetch, signal?: AbortSignal): Promise<EditionResult> {
  try {
    const response = await fetcher('/api/v2/edition', { cache: 'no-store', credentials: 'omit', signal });
    if (response.status === 503) return { ok: false, reason: 'No edition is available yet (503).' };
    if (!response.ok) return { ok: false, reason: `Edition unavailable (HTTP ${response.status}).` };
    try {
      const model = parseEdition(await response.json());
      // cached-at also catches young, unmarked fallbacks from the prior worker.
      if (
        response.headers.get('x-sw-stale') === 'true' ||
        response.headers.has('x-sw-cached-at') ||
        response.headers.has('x-sw-age-seconds')
      ) {
        return { ok: false, reason: 'The latest edition request failed.', cached: model };
      }
      return { ok: true, model };
    } catch {
      return { ok: false, reason: 'The edition was incomplete or failed the public-data checks.' };
    }
  } catch {
    return { ok: false, reason: 'The edition request failed. Try again.' };
  }
}
const lensDomains: Record<Lens, string[]> = {
  all: DOMAINS,
  travel: ['aviation', 'hazards'],
  security: ['cyber', 'ai'],
  markets: ['markets', 'energy'],
  risk: ['hazards', 'energy', 'conflict'],
  readiness: [],
};
export function lensKeep(value: Row, lens: Lens, model: Edition): boolean {
  if (lens === 'all' || strings(value.lenses).includes(lens)) return true;
  if (lens === 'readiness') return false;
  const supplied = model.lenses.find((def) => def.id === lens);
  return (supplied ? strings(supplied.domains) : lensDomains[lens]).includes(str(value.domain));
}
export function lensWindow(model: Edition, lens: Lens): { from: string; to: string } {
  const base = row(model.meta.window);
  const to = str(base.to);
  return { to, from: lens === 'markets' ? new Date(Date.parse(to) - 7 * 86400000).toISOString() : str(base.from) };
}
export function isStale(value: Row, model: Edition): boolean {
  const event = model.events.find((e) => idOf(e) === value.event_id);
  if (value.stale === true || event?.stale === true) return true;
  const adapter = str(value.adapter || value.issuer || event?.adapter || event?.issuer);
  if (rows(model.meta.adapters).some((a) => a.adapter === adapter && a.health !== 'ok')) return true;
  return strings(value.evidence_ids).some((id) => {
    const health = model.evidence.get(id)?.read_health;
    return health != null && !healthy(health);
  });
}
export function currentItems(values: Row[], model: Edition, lens: Lens): Row[] {
  const win = lensWindow(model, lens);
  return values.filter((value) => {
    const time = Date.parse(str(row(value.time).iso));
    return (
      lensKeep(value, lens, model) &&
      !isStale(value, model) &&
      time >= Date.parse(win.from) &&
      time <= Date.parse(win.to)
    );
  });
}
/** FAA as-read claims need positive membership at this edition's successful read. */
function faaMembership(value: Row, model: Edition): boolean | null {
  const event = model.events.find((e) => idOf(e) === value.event_id);
  const record = { ...event, ...value };
  const isFaa =
    record.issuer === 'faa_nas' ||
    record.adapter === 'faa_nas' ||
    (record.domain === 'aviation' &&
      (!!record.as_read || str(row(record.source).url).startsWith('https://nasstatus.faa.gov/')));
  if (!isFaa) return null;
  const latest = rows(model.meta.adapters).find((a) => a.adapter === 'faa_nas');
  if (
    latest?.health !== 'ok' ||
    !Number.isFinite(Date.parse(str(latest.read_at))) ||
    ['EXPIRED', 'CANCELLED'].includes(str(record.status)) ||
    ['EXPIRED', 'CANCELLED'].includes(str(event?.status)) ||
    isStale(value, model)
  )
    return false;
  const check = row(record.live_check);
  if (record.live_check != null) return check.listed === true && check.read_at === latest.read_at;
  // A non-terminal live record from the successful active-list read is itself membership evidence.
  return record.provenance === 'live' && record.issuer === 'faa_nas' && record.read_at === latest.read_at;
}
export function topFive(values: Row[], model: Edition, lens: Lens, stackKeys: string[] = []): Row[] {
  const win = lensWindow(model, lens);
  const candidates = values.filter(
    (v) =>
      lensKeep(v, lens, model) &&
      !isStale(v, model) &&
      (lens !== 'travel' || faaMembership(v, model) !== false) &&
      !v.nas_listing &&
      (v.so_what || v.kev) &&
      !/\bGA\s+ACFT\b|general aviation|\bAD AP CLSD TO\b/i.test(str(v.title)) &&
      Date.parse(str(row(v.time).iso)) <= Date.parse(win.to),
  );
  const inWindow = (v: Row) => Date.parse(str(row(v.time).iso)) >= Date.parse(win.from);
  const priority = (v: Row) => (lens === 'security' ? !!v.kev : lens === 'travel' && faaMembership(v, model) === true);
  candidates.sort((a, b) => {
    if (lens === 'security') {
      const stack = (v: Row) => strings(v.watch_keys).some((key) => stackKeys.includes(key));
      const k = (v: Row) => row(v.kev);
      const order =
        Number(stack(b)) - Number(stack(a)) ||
        Number(inWindow(b)) - Number(inWindow(a)) ||
        (Date.parse(str(k(b).date_added)) || 0) - (Date.parse(str(k(a).date_added)) || 0) ||
        Number(k(b).known_ransomware === 'Known') - Number(k(a).known_ransomware === 'Known') ||
        str(k(a).due_date, '9999').localeCompare(str(k(b).due_date, '9999'));
      if (order) return order;
    }
    return (
      Number(priority(b)) - Number(priority(a)) ||
      Number(inWindow(b)) - Number(inWindow(a)) ||
      (num(b.relevance) ?? 0) - (num(a.relevance) ?? 0)
    );
  });
  const out: Row[] = [],
    domains = new Set<string>(),
    ids = new Set<string>();
  for (const value of candidates) {
    const id = str(row(value.kev).cve || value.event_id || value.id),
      domain = str(value.domain);
    if (ids.has(id) || (!priority(value) && domains.has(domain))) continue;
    out.push(value);
    ids.add(id);
    domains.add(domain);
    if (out.length === 5) break;
  }
  return out;
}

/** Nested curated claims inherit provenance, never the parent's claim or issuer time. */
export function nestedClaim(child: Row, parent: Row): Row {
  return {
    sample: parent.sample,
    checked: parent.checked,
    verified: parent.verified,
    provenance: parent.provenance,
    read_at: parent.read_at,
    domain: parent.domain,
    ...child,
    title: str(child.title || child.text),
    time: child.time ?? { text: child.at_text, iso: child.at },
  };
}
