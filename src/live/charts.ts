import { h, svg } from './dom';
export function sparkline(points: { day: string; count: number }[]): HTMLElement {
  if (!points.length) return h('p', 'live-meta', 'History unavailable: no matching stored events.');
  const chart = svg('svg', {
    viewBox: '0 0 280 64',
    role: 'img',
    'aria-label': 'Matching stored events per observed day',
    class: 'live-spark',
  });
  const max = Math.max(1, ...points.map((p) => p.count));
  const coords = points.map((p, i) => [12 + (i / Math.max(1, points.length - 1)) * 256, 52 - (p.count / max) * 40]);
  chart.append(
    svg('polyline', { points: coords.map((p) => p.join(',')).join(' '), class: 'live-chart-line', fill: 'none' }),
  );
  coords.forEach(([cx, cy]) => chart.append(svg('circle', { cx, cy, r: 3, class: 'live-chart-point' })));
  return h(
    'div',
    '',
    chart,
    h(
      'p',
      'live-meta',
      'Stored event counts, latest change per event. Days without stored records are omitted; this is not a complete activity history.',
    ),
    h(
      'details',
      '',
      h('summary', '', 'History values'),
      h(
        'ul',
        '',
        points.map((p) => h('li', '', `${p.day}: ${p.count}`)),
      ),
    ),
  );
}
export function probabilityBars(probability: number, baseline: number | null): HTMLElement {
  const chart = svg('svg', {
    viewBox: '0 0 320 80',
    role: 'img',
    'aria-label': `Forecast ${probability}; baseline ${baseline ?? 'unknown'}`,
    class: 'live-probability',
  });
  chart.append(svg('rect', { x: 0, y: 4, width: probability * 320, height: 24, class: 'live-chart-point' }));
  if (baseline !== null)
    chart.append(svg('rect', { x: 0, y: 44, width: baseline * 320, height: 24, class: 'live-chart-baseline' }));
  return h('div', '', chart, h('p', 'live-meta', 'Top: forecast · bottom: baseline · scale 0–1'));
}
