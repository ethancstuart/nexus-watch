import { h, link, message, panel } from '../../live/dom';
import { claim } from '../../live/components';
import { evidenceRefs } from '../../live/evidence';
import { graph } from '../../live/graph';
import { claimOk, nestedClaim, idOf, row, rows, str, strings, type Edition } from '../../live/model';
export function renderDeep(root: HTMLElement, model: Edition, id: string): void {
  const event = model.events.find((e) => idOf(e) === id);
  if (!event) {
    root.append(message('This event is not present in the available edition.'), link('Return to Brief', '/live'));
    return;
  }
  const edges = model.links.filter((e) => e.from === id || e.to === id);
  const adjacent = new Set([id, ...edges.flatMap((e) => [str(e.from), str(e.to)])]);
  const nearby = model.events.filter((e) => adjacent.has(idOf(e)));
  const timeline = nearby
    .flatMap((e) => {
      const revisions = rows(e.revisions);
      return [
        {
          label: str(e.title),
          time: str(row(e.time).text || row(e.time).iso),
          iso: str(row(e.time).iso),
          status: str(e.status),
          ids: strings(e.evidence_ids),
        },
        ...revisions.map((r) => ({
          label: str(r.summary, str(e.title)),
          time: str(r.issuer_time_text || r.issuer_time),
          iso: str(r.issuer_time),
          status: `${str(r.status)}${r.rev ? ` v${str(r.rev)}` : ''}`,
          ids: strings(r.evidence_ids),
        })),
      ];
    })
    .sort((a, b) => (Date.parse(a.iso) || 0) - (Date.parse(b.iso) || 0));
  root.append(
    claim(event, model),
    panel(
      'Timeline · every supplied revision',
      h(
        'ol',
        'live-timeline',
        timeline.map((t) =>
          h(
            'li',
            '',
            h('p', 'live-mono', t.time || 'Issuer time unknown'),
            h('strong', '', t.status),
            h('p', '', t.label),
            evidenceRefs(t.ids, model),
          ),
        ),
      ),
    ),
    panel('Ripple effects', graph(edges, model)),
  );
  const deep = row(event.deep_dive),
    competing = rows(deep.competing).filter(
      (c) =>
        c.question && strings(c.evidence_ids).length && (c.kind === 'FACT' || (c.kind === 'INFERENCE' && c.strength)),
    );
  root.append(
    panel(
      'Competing evidence',
      competing.length
        ? competing.map((c) => {
            const unknown = /\bUNKNOWN\b|\bnot (read|retrieved)\b/i;
            const a = str(c.side_a),
              b = str(c.side_b);
            return h(
              'article',
              'live-claim',
              h('h3', '', str(c.question)),
              h('p', 'live-tag', `${str(c.kind)} ${str(c.strength)}`),
              h(
                'div',
                'live-three-col',
                ...[
                  ['Reading A', unknown.test(a) ? '' : a],
                  ['Reading B', unknown.test(b) ? '' : b],
                  ['Unknown', [a, b].filter((s) => unknown.test(s)).join(' · ')],
                ].map(([label, text]) =>
                  h('section', '', h('h4', '', label), h('p', '', text || 'No supplied evidence.')),
                ),
              ),
              evidenceRefs(c.evidence_ids, model),
            );
          })
        : message('No competing readings supplied. This does not establish agreement.'),
    ),
  );
  for (const [key, title] of [
    ['why', 'Why it matters'],
    ['timeline', 'Timeline notes'],
  ]) {
    const entries = rows(deep[key])
      .map((c) => nestedClaim(c, event))
      .filter((c) => claimOk(c, model));
    if (entries.length)
      root.append(
        panel(
          title,
          entries.map((c) => claim(c, model)),
        ),
      );
  }
}
