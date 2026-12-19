import { h, link, svg } from './dom';
import { evidenceRefs } from './evidence';
import { idOf, str, type Edition, type Row } from './model';
export function graph(edges: Row[], model: Edition): HTMLElement {
  const root = h('div', 'live-graph');
  if (!edges.length) {
    root.append(h('p', '', 'No sourced connections in this edition for this view.'));
    return root;
  }
  root.append(
    h(
      'p',
      'live-meta',
      'Solid: FACT, stated by a source. Dashed: INFERENCE, with strength. Each arrow reads left to right.',
    ),
  );
  const name = (id: string, fallback: unknown) => str(model.events.find((e) => idOf(e) === id)?.title || fallback, id);
  for (const edge of edges) {
    const from = str(edge.from),
      to = str(edge.to);
    const node = (id: string, label: string) =>
      model.events.some((e) => idOf(e) === id)
        ? link(label, `/live/deep/${encodeURIComponent(id)}`)
        : h('span', '', label);
    const arrow = svg('svg', { viewBox: '0 0 100 24', 'aria-hidden': 'true', class: 'live-edge-arrow' });
    arrow.append(
      svg('path', {
        d: 'M2 12H96M88 4L96 12L88 20',
        fill: 'none',
        class: edge.kind === 'INFERENCE' ? 'live-edge-inference' : 'live-edge-fact',
      }),
    );
    root.append(
      h(
        'article',
        'live-connection',
        h(
          'div',
          'live-edge',
          h('div', 'live-node', node(from, name(from, edge.from_label))),
          h(
            'div',
            'live-edge-label',
            h('span', 'live-tag', `${str(edge.kind)}${edge.strength ? ` · ${str(edge.strength)}` : ''}`),
            arrow,
          ),
          h('div', 'live-node', node(to, name(to, edge.to_label))),
        ),
        edge.quote ? h('blockquote', 'live-quote', str(edge.quote)) : null,
        edge.basis ? h('p', 'live-meta', str(edge.basis)) : null,
        evidenceRefs(edge.evidence_ids, model),
      ),
    );
  }
  return root;
}
