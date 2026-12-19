import css from '../styles/live.css?inline';
import { button, h, message, panel, terms } from './dom';
import {
  calculateKit,
  emptyLocal,
  exportLocal,
  FORMULAS,
  historyFor,
  INPUTS,
  parseLocal,
  readLocal,
  writeLocal,
  type LocalData,
  type LocalKind,
  type Range,
} from './local';
import { sparkline } from './charts';
import { claim } from './components';
import { row, str, strings, type Edition, type Row } from './model';

/** Closed shadow boundary retargets DOM telemetry events to this fixed host.
 * No local value enters a URL, telemetry call, document title, thrown error, or custom event.
 */
export function localEditor(kind: LocalKind, model?: Edition): HTMLElement {
  const host = h('div', 'live-private');
  host.setAttribute('data-sentry-block', '');
  const shadow = host.attachShadow({ mode: 'closed' });
  const root = h('section', 'live-root live-local');
  shadow.append(h('style', '', css), root);
  const loaded = readLocal(kind);
  let data: LocalData = loaded.value,
    error = loaded.error ?? '',
    editing: string | null = null;
  const save = (next: LocalData): boolean => {
    if (!writeLocal(kind, next)) {
      data = next;
      error =
        'Could not save on this device. Edits remain in memory only; export JSON before leaving. Existing saved data was kept.';
      return false;
    }
    data = next;
    error = '';
    return true;
  };
  const field = (label: string, value = '', type = 'text') => {
    const input = h('input');
    input.type = type;
    input.value = value;
    input.maxLength = 200;
    input.autocomplete = 'off';
    return { input, label: h('label', 'live-field', h('span', '', label), input) };
  };
  function draw(): void {
    root.replaceChildren(
      h('h2', '', kind === 'watch' ? 'Your Watchboard' : 'Your kit'),
      message(
        'Stored only in this browser. Starts empty. JSON import replaces this list after validation; export makes a local backup.',
      ),
    );
    if (error) root.append(message(error, true));
    const importFile = h('input');
    importFile.type = 'file';
    importFile.accept = '.json,application/json';
    importFile.addEventListener('change', () => {
      void (async () => {
        try {
          const file = importFile.files?.[0];
          if (!file) return;
          if (file.size > 250000) {
            error = 'File too large. Limit: 250 KB.';
            draw();
            return;
          }
          const next = parseLocal(kind, await file.text());
          save(next);
          editing = null;
        } catch {
          error =
            'Could not import: use a valid version 1 export with at most 200 items and valid ranges. Existing data was kept.';
        }
        draw();
      })();
    });
    root.append(
      h(
        'div',
        'live-toolbar',
        button('Export JSON', () => {
          try {
            exportLocal(kind, data);
          } catch {
            error = 'Could not export on this device.';
            draw();
          }
        }),
        h('label', 'live-field', h('span', '', 'Import JSON (replaces list)'), importFile),
        button('Add item', () => {
          editing = '';
          draw();
          root.querySelector<HTMLInputElement>('form input')?.focus();
        }),
      ),
    );
    if (!data.items.length)
      root.append(
        message(
          kind === 'watch'
            ? 'Your watchlist is empty. Add an item and choose a public match key.'
            : 'Your kit is empty. Add your own inventory and planning inputs.',
        ),
      );
    for (const item of data.items) {
      const card = panel(
        str(item.label),
        terms(
          kind === 'watch'
            ? [
                ['Type', str(item.type)],
                ['Match key', str(item.match_key)],
                ['Enabled', item.enabled ? 'Yes' : 'No'],
              ]
            : [
                ['Category', str(item.category)],
                [
                  'Quantity',
                  item.quantity
                    ? `${str(row(item.quantity).min)}–${str(row(item.quantity).max)} ${str(item.unit)}`
                    : 'Unknown',
                ],
                ['Note', str(item.note)],
              ],
        ),
        h(
          'div',
          'live-toolbar',
          button('Edit item', () => {
            editing = str(item.id);
            draw();
            root.querySelector<HTMLInputElement>('form input')?.focus();
          }),
          button('Remove item', () => {
            save({ ...data, items: data.items.filter((i) => i.id !== item.id) });
            draw();
          }),
        ),
      );
      if (kind === 'watch') {
        if (!model) card.append(message('Could not read edition. Matching status and history are unknown.', true));
        else if (!item.enabled) card.append(message('Disabled. No matches evaluated.'));
        else {
          const matching = model.events.filter((e) => strings(e.watch_keys).includes(str(item.match_key)));
          card.append(
            sparkline(historyFor(model.events, str(item.match_key))),
            matching.length
              ? h(
                  'details',
                  '',
                  h('summary', '', `${matching.length} stored matching event(s)`),
                  matching.map((e) => claim(e, model)),
                )
              : message('No matching stored events. Source coverage may be incomplete.'),
          );
        }
      }
      root.append(card);
    }
    if (editing !== null) renderForm();
    if (kind === 'kit') renderCalculator();
  }
  function renderForm(): void {
    const existing: Row = data.items.find((i) => i.id === editing) ?? {};
    const form = h('form', 'live-form');
    const label = field('Item label', str(existing.label));
    label.input.required = true;
    form.append(h('h3', '', editing ? 'Edit item' : 'Add item'), label.label);
    const match = field('Public match key (exact match)', str(existing.match_key));
    const type = h('select');
    for (const name of ['entity', 'place', 'region', 'vendor', 'product', 'system']) {
      const option = h('option', '', name);
      option.value = name;
      type.append(option);
    }
    type.value = str(existing.type, 'entity');
    const enabled = h('input');
    enabled.type = 'checkbox';
    enabled.checked = existing.enabled !== false;
    const category = field('Category', str(existing.category)),
      unit = field('Unit', str(existing.unit)),
      note = field('Note', str(existing.note));
    const min = field('Quantity minimum (blank = unknown)', str(row(existing.quantity).min), 'number'),
      max = field('Quantity maximum', str(row(existing.quantity).max), 'number');
    min.input.min = max.input.min = '0';
    min.input.step = max.input.step = 'any';
    if (kind === 'watch') {
      match.input.required = true;
      const list = h('datalist');
      list.id = 'live-public-keys';
      for (const key of [...new Set(model?.events.flatMap((e) => strings(e.watch_keys)) ?? [])].sort()) {
        const option = h('option');
        option.value = key;
        list.append(option);
      }
      match.input.setAttribute('list', list.id);
      form.append(
        match.label,
        list,
        h('label', 'live-field', h('span', '', 'Type'), type),
        h('label', '', enabled, ' Enabled'),
      );
    } else form.append(category.label, unit.label, min.label, max.label, note.label);
    const submit = h('button', '', 'Save item');
    submit.type = 'submit';
    form.append(
      submit,
      button('Cancel edit', () => {
        editing = null;
        draw();
      }),
    );
    const status = message('');
    form.append(status);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      try {
        const id = editing || `local-${crypto.randomUUID()}`;
        const item =
          kind === 'watch'
            ? {
                id,
                label: label.input.value.trim(),
                match_key: match.input.value.trim(),
                type: type.value,
                enabled: enabled.checked,
              }
            : {
                id,
                label: label.input.value.trim(),
                category: category.input.value,
                unit: unit.input.value,
                note: note.input.value,
                quantity:
                  min.input.value === '' && max.input.value === ''
                    ? null
                    : {
                        min: min.input.value === '' ? NaN : Number(min.input.value),
                        max: max.input.value === '' ? NaN : Number(max.input.value),
                      },
              };
        const next = parseLocal(
          kind,
          JSON.stringify({ ...data, items: [...data.items.filter((i) => i.id !== id), item] }),
        );
        if (save(next)) {
          editing = null;
          draw();
        } else status.textContent = error;
      } catch {
        status.textContent =
          'Could not save. Check labels, match keys and quantity bounds; both quantity bounds are required together.';
      }
    });
    root.append(form);
  }
  function renderCalculator(): void {
    const form = h('form', 'live-form'),
      fields = new Map<string, [HTMLInputElement, HTMLInputElement]>();
    form.append(
      h('h3', '', 'Days covered · your inputs'),
      h(
        'p',
        'live-meta',
        'Ranges remain ranges. No rates are assumed. Missing required inputs keep results UNKNOWN. Enter zero explicitly where none applies. Inventory is descriptive; enter measured totals here to avoid guessing conversions.',
      ),
    );
    for (const input of INPUTS) {
      const current = data.inputs?.[input.key];
      const min = field(`${input.label} · minimum (${input.unit})`, current ? String(current.min) : '', 'number');
      const max = field(`${input.label} · maximum (${input.unit})`, current ? String(current.max) : '', 'number');
      for (const control of [min.input, max.input]) {
        control.min = input.key === 'people' ? '1' : '0';
        control.step = input.key === 'people' ? '1' : 'any';
        if (input.key === 'hours') control.max = '24';
      }
      fields.set(input.key, [min.input, max.input]);
      form.append(h('div', 'live-two-col', min.label, max.label));
    }
    const submit = h('button', '', 'Save planning inputs');
    submit.type = 'submit';
    const status = message('');
    form.append(submit, status);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const inputs: Record<string, Range> = {};
      for (const [key, [min, max]] of fields) {
        if (!min.value && !max.value) continue;
        if (!min.value || !max.value) {
          status.textContent = 'Enter both bounds, or leave both blank.';
          return;
        }
        inputs[key] = { min: Number(min.value), max: Number(max.value) };
      }
      try {
        const next = parseLocal('kit', JSON.stringify({ ...data, inputs }));
        if (save(next)) draw();
        else status.textContent = error;
      } catch {
        status.textContent =
          'Invalid range. Use non-negative bounds in order, whole people counts, and at most 24 run hours per day.';
      }
    });
    root.append(form);
    const result = calculateKit(data.inputs ?? emptyLocal().inputs ?? {});
    root.append(
      panel(
        'Planning results',
        h(
          'p',
          'live-meta',
          'This is a planning calculation, not a household risk score. Power assumes entered daily output continues, counts no recharge surplus, and caps at 30 days. All displayed bounds are truncated to one decimal.',
        ),
        Object.entries(result).map(([key, bounds]) =>
          h(
            'article',
            'live-claim',
            h('h3', '', key),
            h(
              'strong',
              '',
              bounds
                ? `${(Math.floor(bounds.min * 10) / 10).toFixed(1)}–${(Math.floor(bounds.max * 10) / 10).toFixed(1)} days${key === 'power' && bounds.max === 30 ? ' (30-day horizon)' : ''}`
                : 'UNKNOWN — required inputs missing',
            ),
            h('p', 'live-meta', FORMULAS[key]),
          ),
        ),
      ),
    );
  }
  draw();
  return host;
}
