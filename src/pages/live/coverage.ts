import { h, message, panel, terms } from '../../live/dom';
import { healthy, rows, str, type Edition } from '../../live/model';
export function renderCoverage(root: HTMLElement, model: Edition): void {
  root.append(
    message('Only ok and unchanged are successful reads. A failed or unknown read never means quiet conditions.'),
    panel(
      'Adapter reads',
      rows(model.meta.adapters).length
        ? rows(model.meta.adapters).map((a) =>
            h(
              'article',
              'live-claim',
              h('h3', '', str(a.adapter)),
              h(
                'p',
                a.health === 'ok' ? '' : 'live-failure',
                a.health === 'ok' ? 'Read ok' : `Could not read completely · ${str(a.health, 'UNKNOWN')}`,
              ),
              terms([
                ['Read at', str(a.read_at, 'Unknown')],
                ['Items', str(a.items, 'Unknown')],
                ['Note', str(a.note, 'Not supplied')],
              ]),
            ),
          )
        : message('Adapter read status unavailable.', true),
    ),
    panel(
      'Source health',
      model.coverage.length
        ? model.coverage.map((s) =>
            h(
              'article',
              'live-claim',
              h('h3', '', str(s.name || s.source_id)),
              h(
                'p',
                healthy(s.read_health) ? '' : 'live-failure',
                healthy(s.read_health)
                  ? `Read ${str(s.read_health)}`
                  : `Could not read · ${str(s.read_health, 'UNKNOWN')}`,
              ),
              terms([
                ['Domain', str(s.domain)],
                ['Last read', str(s.last_read, 'Unknown')],
                ['Cadence', str(s.cadence, 'Unknown')],
                ['Note', str(s.note, 'Not supplied')],
                ['Source reference', str(s.url, 'Not supplied')],
              ]),
            ),
          )
        : message('Source health is not supplied. Coverage is unknown.', true),
    ),
  );
}
