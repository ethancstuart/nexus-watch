import { h, link, panel, message } from './dom';
import { evidenceRefs } from './evidence';
import { idOf, isStale, lensWindow, provenance, row, str, type Edition, type Lens, type Row } from './model';
export function claim(value: Row, model: Edition, lens: Lens = 'all'): HTMLElement {
  const time = row(value.time),
    source = row(value.source),
    win = lensWindow(model, lens);
  const tags = h(
    'div',
    'live-tags',
    h('span', 'live-tag', `${str(value.kind)}${value.kind === 'INFERENCE' ? ` · ${str(value.strength)}` : ''}`),
  );
  const prov = provenance(value);
  if (prov) {
    const tag = h('span', 'live-tag', prov);
    tag.title =
      prov === 'LIVE'
        ? `Machine-read from the issuer at ${str(value.read_at)}`
        : prov === 'CHECKED'
          ? 'Independently checked case'
          : 'Verified against the official source';
    tags.append(tag);
  }
  if (value.status) tags.append(h('span', 'live-tag', str(value.status)));
  if (isStale(value, model)) tags.append(h('span', 'live-tag live-failure', 'STALE · could not read'));
  if (Date.parse(str(time.iso)) < Date.parse(win.from)) tags.append(h('span', 'live-tag', 'EARLIER'));
  if (Date.parse(str(time.iso)) > Date.parse(win.to)) tags.append(h('span', 'live-tag', 'AFTER EDITION WINDOW'));
  const body = h(
    'article',
    'live-claim',
    tags,
    h('h3', '', str(value.title || value.text)),
    value.so_what ? h('p', '', str(value.so_what)) : null,
    h(
      'p',
      'live-meta',
      [
        str(source.name || value.issuer),
        str(time.text || source.published_text || time.iso || source.published, 'Issuer time unknown'),
      ]
        .filter(Boolean)
        .join(' · '),
    ),
  );
  for (const name of ['status_note', 'attribution_note', 'translation_note', 'stale_note', 'values_note'])
    if (value[name]) body.append(h('p', 'live-meta', str(value[name])));
  if (row(value.as_read).label) body.append(h('p', 'live-meta', str(row(value.as_read).label)));
  if (row(value.live_check).listed === false)
    body.append(h('p', 'live-meta', `Not listed at the ${str(row(value.live_check).read_at)} read.`));
  if (row(value.kev).due_date)
    body.append(
      h(
        'p',
        'live-meta',
        `CISA KEV dueDate ${str(row(value.kev).due_date)} · federal civilian agency deadline; exposure UNKNOWN without declared versions.`,
      ),
    );
  body.append(evidenceRefs(value.evidence_ids, model));
  const eventId = str(value.event_id || value.id);
  if (model.events.some((event) => idOf(event) === eventId))
    body.append(link('Deep dive →', `/live/deep/${encodeURIComponent(eventId)}`));
  return body;
}
export function healthSummary(model: Edition): HTMLElement {
  const failed = model.coverage.filter((c) => c.read_health !== 'ok' && c.read_health !== 'unchanged');
  const adapters = Array.isArray(model.meta.adapters)
    ? model.meta.adapters.map(row).filter((a) => a.health !== 'ok')
    : [];
  return failed.length || adapters.length
    ? message(
        `Could not read all sources: ${failed.length} coverage row(s), ${adapters.length} adapter(s) require attention. Counts describe available records; they do not establish quiet conditions.`,
        true,
      )
    : message('Counts describe stored issuer records in this edition, not all activity.');
}
export function forecastPanel(model: Edition): HTMLElement {
  return panel(
    'Forecast strip',
    model.forecasts.length
      ? model.forecasts.map((f) =>
          h(
            'article',
            'live-claim',
            h('div', 'live-tags', h('span', 'live-tag', 'FORECAST'), h('span', 'live-tag', str(f.status))),
            h('h3', '', str(f.title || f.question)),
            h(
              'p',
              '',
              f.probability == null ? 'Probability unavailable' : `Forecast probability: ${str(f.probability)}`,
            ),
            evidenceRefs(f.evidence_ids, model),
          ),
        )
      : message('No eligible forecast cards in this edition.'),
    link('Forecasts & calibration →', '/live/forecasts'),
  );
}
