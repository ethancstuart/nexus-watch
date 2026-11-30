import { button, h, message, panel } from '../../live/dom';
import { claim, forecastPanel, healthSummary } from '../../live/components';
import { graph } from '../../live/graph';
import {
  DOMAINS,
  LENSES,
  currentItems,
  idOf,
  isStale,
  lensKeep,
  lensWindow,
  row,
  rows,
  str,
  strings,
  topFive,
  type Edition,
  type Lens,
} from '../../live/model';
import { readLocal } from '../../live/local';
export function lensControls(current: Lens, change: (lens: Lens) => void): HTMLElement {
  const controls = h('div', 'live-lenses');
  controls.setAttribute('role', 'group');
  controls.setAttribute('aria-label', 'Lens');
  for (const lens of LENSES) {
    const control = button(lens[0].toUpperCase() + lens.slice(1), () => change(lens));
    control.setAttribute('aria-pressed', String(lens === current));
    controls.append(control);
  }
  return controls;
}
export function renderBrief(root: HTMLElement, model: Edition): void {
  let lens: Lens = 'all',
    watchedOnly = false;
  const watch = readLocal('watch');
  const draw = () => {
    const win = lensWindow(model, lens);
    const matches = (keys: unknown) =>
      watch.value.items.some((w) => w.enabled === true && strings(keys).includes(str(w.match_key)));
    const lines = model.lines.filter((l) => lensKeep(l, lens, model) && (!watchedOnly || matches(l.watch_keys)));
    const stack = watch.value.items
      .filter((w) => w.enabled && ['vendor', 'product'].includes(str(w.type)))
      .map((w) => str(w.match_key));
    const top = topFive(lines, model, lens, stack);
    const toggle = button(watchedOnly ? 'Show all items' : 'Show watch matches', () => {
      watchedOnly = !watchedOnly;
      draw();
    });
    root.replaceChildren(
      lensControls(lens, (next) => {
        lens = next;
        draw();
        root.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus();
      }),
      h(
        'p',
        'live-meta',
        lens === 'markets' ? `This week (7 days to ${win.to})` : `Last 24 hours · ${win.from} → ${win.to}`,
      ),
      toggle,
      healthSummary(model),
    );
    if (watch.error) root.append(message(watch.error, true));
    if (watchedOnly && !watch.value.items.length)
      root.append(message('Your watchlist is empty. Add your own items on the Watchboard.'));
    const counts = currentItems(model.events, model, lens);
    root.append(
      h(
        'div',
        'live-domain-grid',
        DOMAINS.map((domain) => {
          const items = counts.filter((e) => e.domain === domain);
          const sources = model.coverage.filter((s) => s.domain === domain);
          const failed = sources.filter((s) => !['ok', 'unchanged'].includes(str(s.read_health))).length;
          const label = str(model.domains.find((d) => d.id === domain)?.name, domain);
          return h(
            'div',
            'live-domain',
            h('h2', '', label),
            h('strong', 'live-count', items.length),
            h(
              'p',
              'live-meta',
              `${items.filter((e) => e.status === 'NEW').length} new · ${items.filter((e) => str(e.status).startsWith('REVISED')).length} revised`,
            ),
            h(
              'p',
              failed ? 'live-failure' : 'live-meta',
              failed
                ? `${failed} source(s) could not read`
                : sources.length
                  ? 'See source coverage'
                  : 'Coverage unknown',
            ),
          );
        }),
      ),
    );
    if (lens === 'travel') {
      const faa = rows(model.meta.adapters).find((a) => a.adapter === 'faa_nas');
      const status = lines.find(
        (l) =>
          l.nas_listing && !isStale(l, model) && faa?.health === 'ok' && row(l.nas_listing).read_at === faa.read_at,
      );
      root.append(
        panel(
          'FAA at the latest read',
          status
            ? claim(status, model, lens)
            : message(
                faa?.health === 'ok'
                  ? 'No verified empty-list summary in this edition. See the FAA records below.'
                  : 'Could not read the latest FAA status. No quiet-airport conclusion is available.',
                faa?.health !== 'ok',
              ),
        ),
      );
    }
    const ids = new Set(top.map((l) => str(l.event_id || idOf(l))));
    root.append(
      h(
        'div',
        'live-two-col',
        panel(
          'Overnight in 60 seconds',
          h('p', 'live-meta', 'Top 5 · earlier context is labelled. Stale carries do not lead.'),
          top.length
            ? top.map((l) => claim(l, model, lens))
            : message('No eligible lead items in the available edition.'),
        ),
        panel(
          'How it connects',
          graph(
            model.links.filter((l) => ids.has(str(l.from)) || ids.has(str(l.to))),
            model,
          ),
        ),
      ),
      forecastPanel(model),
    );
    for (const domain of DOMAINS) {
      const selected = lines.filter((l) => l.domain === domain && !l.nas_listing);
      if (!selected.length) continue;
      root.append(
        panel(
          str(model.domains.find((d) => d.id === domain)?.name, domain),
          selected.slice(0, 4).map((l) => claim(l, model, lens)),
          selected.length > 4
            ? h(
                'details',
                '',
                h('summary', '', `Show ${selected.length - 4} more records`),
                selected.slice(4).map((l) => claim(l, model, lens)),
              )
            : null,
        ),
      );
    }
  };
  draw();
}
