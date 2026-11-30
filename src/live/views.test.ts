import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';
import { parseEdition } from './model';
import { fixture, item } from './test-fixtures';
import { closeEvidence, evidenceRefs, openEvidence } from './evidence';
import { renderLive } from '../pages/live';
import { renderBrief } from '../pages/live/brief';
import { renderDeep } from '../pages/live/deep';
import { rawBrier, renderForecasts } from '../pages/live/forecasts';
import { localEditor } from './editor';
import { geometry } from './geometry';
const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => store.set(key, value),
});
beforeEach(() => {
  document.body.replaceChildren();
  store.clear();
});
afterEach(() => {
  closeEvidence();
  vi.restoreAllMocks();
});

describe('sourced views', () => {
  it('renders malicious evidence as text and restores drawer focus', () => {
    const model = parseEdition(fixture());
    const refs = evidenceRefs(['evidence-1'], model);
    document.body.append(refs);
    const trigger = refs.querySelector('button')!;
    trigger.focus();
    trigger.click();
    const dialog = document.querySelector('dialog')!;
    expect(dialog.textContent).toContain('<script>verbatim text</script>');
    expect(dialog.querySelector('script')).toBeNull();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.querySelector('dialog')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });
  it('shows unavailable evidence visibly', () => {
    openEvidence('missing', parseEdition(fixture()));
    expect(document.querySelector('dialog')?.textContent).toContain('Could not read this evidence');
  });
  it('renders the Brief and supports Markets and Travel failure states', () => {
    const root = document.createElement('main');
    document.body.append(root);
    renderBrief(root, parseEdition(fixture()));
    expect(root.textContent).toContain('Overnight in 60 seconds');
    [...root.querySelectorAll('button')].find((b) => b.textContent === 'Markets')!.click();
    expect(root.textContent).toContain('This week (7 days to');
    [...root.querySelectorAll('button')].find((b) => b.textContent === 'Travel')!.click();
    expect(root.textContent).toContain('Could not read the latest FAA status');
  });
  it('shows 503 and network failures without saying conditions are quiet', async () => {
    const root = document.createElement('div');
    document.body.append(root);
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{"error":"no_edition"}', { status: 503 }));
    await renderLive(root, 'brief');
    expect(root.textContent).toContain('Could not read');
    expect(root.textContent).toContain('503');
    expect(root.textContent).not.toContain('Overnight in 60 seconds');
  });
  it('does not let a late edition overwrite a new route', async () => {
    const root = document.createElement('div');
    document.body.append(root);
    let resolve!: (response: Response) => void;
    vi.spyOn(globalThis, 'fetch')
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolve = r;
          }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify(fixture())));
    const old = renderLive(root, 'brief');
    await renderLive(root, 'coverage');
    resolve(new Response(JSON.stringify(fixture())));
    await old;
    expect(root.querySelector('h1')?.textContent).toBe('Source coverage');
  });
  it('retains every supplied revision and issuer timestamp', () => {
    const data = fixture();
    data.files.events.events[0].revisions = [
      {
        issuer_time: '2026-11-30T12:01:00Z',
        issuer_time_text: 'Original revision stamp',
        rev: 2,
        status: 'REVISED',
        summary: 'Updated bulletin',
        evidence_ids: ['evidence-1'],
      },
    ];
    const root = document.createElement('main');
    renderDeep(root, parseEdition(data), 'event-1');
    expect(root.textContent).toContain('Original revision stamp');
    expect(root.querySelectorAll('.live-timeline li')).toHaveLength(2);
  });
  it('renders nested evidence text and its own issuer stamp, not its parent title', () => {
    const data = fixture();
    data.files.events.events[0].deep_dive = {
      why: [
        {
          id: 'why-1',
          text: 'The actual nested claim',
          kind: 'FACT',
          at_text: 'Nested issuer stamp',
          evidence_ids: ['evidence-1'],
        },
      ],
    };
    const root = document.createElement('main');
    renderDeep(root, parseEdition(data), 'event-1');
    expect(root.textContent).toContain('The actual nested claim');
    expect(root.textContent).toContain('Nested issuer stamp');
  });
  it('does not reintroduce withheld claims through evidence citations', () => {
    const data = fixture();
    data.files.events.events.push(item({ id: 'bad', title: 'Withheld unsourced inference', kind: 'INFERENCE' }));
    openEvidence('evidence-1', parseEdition(data));
    expect(document.querySelector('dialog')?.textContent).not.toContain('Withheld unsourced inference');
  });
  it('never scores approved, lapsed or unresolved cards', () => {
    expect(rawBrier({ status: 'APPROVED', probability: 0.5, outcome: true })).toBeNull();
    expect(rawBrier({ status: 'LAPSED', probability: 0.5, outcome: false })).toBeNull();
    expect(rawBrier({ status: 'REGISTERED', probability: 0.5 })).toBeNull();
    expect(rawBrier({ status: 'REGISTERED', probability: 0.5, outcome: false })).toBe(0.25);
    const root = document.createElement('main');
    renderForecasts(root, parseEdition(fixture()));
    expect(root.textContent).toContain('Calibration is unavailable');
  });
  it('passes automated semantic accessibility checks for the shell and evidence drawer', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(fixture())));
    const root = document.createElement('div');
    document.body.append(root);
    await renderLive(root, 'brief');
    const options = {
      rules: {
        'color-contrast': { enabled: false },
        'document-title': { enabled: false },
        'html-has-lang': { enabled: false },
      },
    };
    expect((await axe.run(root, options)).violations).toEqual([]);
    openEvidence('evidence-1', parseEdition(fixture()));
    expect((await axe.run(document.querySelector('dialog')!, options)).violations).toEqual([]);
  });
});
describe('private editor', () => {
  it('starts empty, saves locally, and contains private content inside a closed shadow root', () => {
    const spy = vi.spyOn(HTMLElement.prototype, 'attachShadow');
    const fetcher = vi.spyOn(globalThis, 'fetch');
    const host = localEditor('watch', parseEdition(fixture()));
    document.body.append(host);
    expect(host.shadowRoot).toBeNull();
    const shadow = spy.mock.results[0].value as ShadowRoot;
    expect(shadow.textContent).toContain('Your watchlist is empty');
    [...shadow.querySelectorAll('button')].find((b) => b.textContent === 'Add item')!.click();
    const form = shadow.querySelector('form')!;
    const inputs = form.querySelectorAll('input');
    inputs[0].value = 'Private local value';
    inputs[1].value = 'test-key';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(store.get('nw.live.watch.v1')).toContain('Private local value');
    expect(document.body.textContent).not.toContain('Private local value');
    expect(fetcher).not.toHaveBeenCalled();
  });
});
it('retains failed-save edits in memory for export and shows their unsaved state', () => {
  const spy = vi.spyOn(HTMLElement.prototype, 'attachShadow');
  vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => {
    throw new Error('blocked');
  });
  const host = localEditor('watch');
  document.body.append(host);
  const shadow = spy.mock.results[0].value as ShadowRoot;
  [...shadow.querySelectorAll('button')].find((b) => b.textContent === 'Add item')!.click();
  const form = shadow.querySelector('form')!,
    inputs = form.querySelectorAll('input');
  inputs[0].value = 'Unsaved local item';
  inputs[1].value = 'public-key';
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  [...shadow.querySelectorAll('button')].find((b) => b.textContent === 'Cancel edit')!.click();
  expect(shadow.textContent).toContain('Unsaved local item');
  expect(shadow.textContent).toContain('memory only');
  expect(store.size).toBe(0);
});
describe('map geography', () => {
  it('never guesses a position for named areas or sensitive domains', () => {
    expect(geometry(item({ geo: { type: 'area', precision: 'issuer_area', label: 'Named place' } }))).toBeNull();
    expect(
      geometry(item({ domain: 'cyber', geo: { type: 'point', precision: 'issuer_point', coords: [0, 0] } })),
    ).toBeNull();
    expect(geometry(item({ geo: { type: 'point', precision: 'issuer_point', coords: [190, 0] } }))).toBeNull();
    expect(geometry(item({ geo: { type: 'point', precision: 'issuer_point', coords: [0, 0] } }))).toEqual({
      type: 'Point',
      coordinates: [0, 0],
    });
  });
});

it('W10-05 keeps absent FAA programmes in historical detail, never the Travel lead panel', () => {
  const data = fixture();
  const at = data.meta.as_of;
  (data.meta.adapters as Record<string, unknown>[]).push({ adapter: 'faa_nas', health: 'ok', read_at: at });
  const old = item({
    id: 'historical-faa',
    title: 'Historical FAA ground stop',
    domain: 'aviation',
    layer: 'airport',
    active_as_read: true,
    as_read: { active: true, at: '2026-11-29T21:44:18Z', label: 'active at 2026-11-29T21:44Z (as read)' },
    live_check: { listed: false, read_at: at },
  });
  data.files.events.events.push(old);
  data.files.brief.lines.push(old);
  const root = document.createElement('main');
  document.body.append(root);
  renderBrief(root, parseEdition(data));
  [...root.querySelectorAll('button')].find((b) => b.textContent === 'Travel')!.click();
  const lead = [...root.querySelectorAll('section')].find(
    (s) => s.querySelector('h2')?.textContent === 'Overnight in 60 seconds',
  )!;
  expect(lead.textContent).not.toContain('Historical FAA ground stop');
  expect(root.textContent).toContain('Historical FAA ground stop');
  expect(root.textContent).toContain(`Not listed at the ${at} read.`);
  expect(root.textContent).toContain('active at 2026-11-29T21:44Z (as read)');
});
