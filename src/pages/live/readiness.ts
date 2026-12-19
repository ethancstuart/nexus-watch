import { h, message, panel } from '../../live/dom';
import { claim } from '../../live/components';
import { evidenceRefs } from '../../live/evidence';
import { localEditor } from '../../live/editor';
import { str, strings, type Edition } from '../../live/model';
export function renderReadiness(root: HTMLElement, model?: Edition): void {
  root.append(message('Official guidance and your own planning inputs. No affiliate links. No product links.'));
  if (model) {
    root.append(
      panel(
        'Official guidance',
        model.guidance.length
          ? model.guidance.map((g) =>
              h(
                'article',
                'live-claim',
                claim(g, model),
                strings(g.evidence_ids).map((id) => {
                  const evidence = model.evidence.get(id);
                  return evidence?.quote
                    ? h('div', '', h('blockquote', 'live-quote', str(evidence.quote)), evidenceRefs([id], model))
                    : message('No verbatim quote supplied for this guidance reference.');
                }),
              ),
            )
          : message('No official guidance supplied in this edition.'),
      ),
    );
    root.append(
      panel(
        'How signals connect to readiness',
        h(
          'p',
          'live-meta',
          'These are labelled guidance relationships. They do not predict earthquakes or trigger notifications.',
        ),
        model.rules.map((r) =>
          h(
            'article',
            'live-claim',
            h('p', 'live-tag', `${str(r.kind)} ${str(r.strength)}`),
            h(
              'h3',
              '',
              `${str(r.from_label || r.event_class)} → ${str(r.to_label || strings(r.kit_categories).join(', '))}`,
            ),
            h('p', '', str(r.basis)),
            evidenceRefs(r.evidence_ids, model),
          ),
        ),
      ),
    );
  } else root.append(message('Could not read official guidance. Your device-only kit remains available.', true));
  root.append(localEditor('kit', model));
}
