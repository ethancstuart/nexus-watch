import { h, message, panel, terms } from '../../live/dom';
import { claim } from '../../live/components';
import { probabilityBars } from '../../live/charts';
import { evidenceRefs } from '../../live/evidence';
import { claimOk, nestedClaim, num, row, rows, str, strings, type Edition, type Row } from '../../live/model';
const probability = (value: unknown) => {
  const n = num(value);
  return n !== null && n >= 0 && n <= 1 ? n : null;
};
export function rawBrier(card: Row): number | null {
  if (card.status !== 'REGISTERED') return null;
  const p = probability(card.probability),
    outcome = card.outcome;
  const y =
    outcome === true || outcome === 1 || outcome === 'YES'
      ? 1
      : outcome === false || outcome === 0 || outcome === 'NO'
        ? 0
        : null;
  return p !== null && y !== null ? (p - y) ** 2 : null;
}
export function renderForecasts(root: HTMLElement, model: Edition): void {
  root.append(
    message(
      'Predeclared questions with their original fingerprints. Approved cards are not locked; lapsed cards are not scored. Raw Brier is (probability − outcome)²; lower is better. No per-card skill claim.',
    ),
  );
  for (const f of model.forecasts) {
    const b = row(f.baseline),
      numerator = num(b.num),
      denominator = num(b.den);
    const baseline =
      numerator !== null && denominator !== null && denominator > 0 ? probability(numerator / denominator) : null;
    const p = probability(f.probability),
      score = rawBrier(f);
    const card = panel(
      str(f.title || f.question),
      h('p', 'live-tag', `FORECAST · ${str(f.status)}`),
      h('p', '', str(f.question)),
      h(
        'p',
        '',
        str(
          f.status_detail,
          f.status === 'REGISTERED'
            ? 'Registered; resolution follows the frozen criteria.'
            : f.status === 'APPROVED'
              ? 'Approved, not yet locked.'
              : 'Lapsed; not registered or scored.',
        ),
      ),
      h(
        'p',
        '',
        `Forecast: ${p ?? 'UNKNOWN'} · baseline: ${numerator ?? '?'}/${denominator ?? '?'}${b.provisional ? ' (PROVISIONAL)' : ''}`,
      ),
      p !== null ? probabilityBars(p, baseline) : null,
      terms([
        ['Baseline rule', str(f.baseline_rule || b.rule || b.note, 'Not supplied')],
        ['Window', `${str(row(f.window).start, '?')} → ${str(row(f.window).end, '?')} ${str(row(f.window).bounds)}`],
        ['Lock', str(f.lock_at, 'Not supplied')],
        ['Lock rule', str(f.lock_rule, 'Not supplied')],
        ['Registered at', str(f.registered_at, 'Not supplied')],
        ['Register receipt', str(f.register_timestamp, 'Not supplied')],
        ['Body SHA-256', str(f.body_sha256, 'Pending lock — no registered fingerprint')],
        ['Fingerprint note', str(f.body_sha256_note || f.body_rule, 'Not supplied')],
        ['File SHA-256', str(f.file_sha256, 'Not supplied')],
        ['Resolution source', str(row(f.resolution_source).url || f.resolution_source, 'Not supplied')],
        ['Resolution field', str(row(f.resolution_source).field, 'Not supplied')],
        ['Resolve from', str(f.resolve_from, 'Not supplied')],
        ['Deadline', `${str(f.resolve_deadline, 'Not supplied')} ${str(f.resolve_deadline_bounds)}`],
        ['Outcome', f.outcome == null ? 'Unresolved' : String(f.outcome)],
        ['Raw Brier', score === null ? 'Not scored' : score.toFixed(4)],
      ]),
      evidenceRefs(f.evidence_ids, model),
    );
    if (p !== null && f.status !== 'LAPSED')
      card.append(
        h(
          'table',
          'live-table',
          h('caption', '', 'Hypothetical raw Brier — not resolved results'),
          h(
            'thead',
            '',
            h(
              'tr',
              '',
              ['If outcome', 'Forecast', 'Baseline'].map((t) => h('th', '', t)),
            ),
          ),
          h(
            'tbody',
            '',
            [1, 0].map((y) =>
              h(
                'tr',
                '',
                h('th', '', y ? 'YES' : 'NO'),
                h('td', '', ((p - y) ** 2).toFixed(4)),
                h('td', '', baseline === null ? 'Unknown' : ((baseline - y) ** 2).toFixed(4)),
              ),
            ),
          ),
        ),
      );
    for (const [key, title] of [
      ['for', 'Evidence for'],
      ['against', 'Evidence against'],
    ]) {
      const evidence = rows(f[key])
        .map((c) => nestedClaim(c, f))
        .filter((c) => claimOk(c, model));
      card.append(
        h('h3', '', title),
        evidence.length
          ? h(
              'div',
              '',
              evidence.map((c) => claim(c, model)),
            )
          : h('p', '', 'No supplied lines.'),
      );
    }
    if (f.weighing) {
      const weighing = nestedClaim(row(f.weighing), f);
      if (claimOk(weighing, model)) card.append(h('h3', '', 'Weighing'), claim(weighing, model));
    }
    if (strings(f.void_rules).length)
      card.append(
        h(
          'details',
          '',
          h('summary', '', 'Void rules'),
          h(
            'ul',
            '',
            strings(f.void_rules).map((r) => h('li', '', r)),
          ),
        ),
      );
    root.append(card);
  }
  if (!model.forecasts.length) root.append(message('No eligible forecast cards in this edition.'));
  const scored = model.forecasts.map(rawBrier).filter((n): n is number => n !== null);
  root.append(
    panel(
      'Calibration',
      message(
        scored.length
          ? `${scored.length} resolved registered card(s). Mean raw Brier ${(scored.reduce((a, b) => a + b, 0) / scored.length).toFixed(4)} across these cards only. No skill estimate or calibration claim from this small set.`
          : 'No resolved registered cards in this edition. Calibration is unavailable.',
      ),
      rows(model.files.forecasts.record)
        .filter((c) => claimOk(c, model))
        .map((c) => claim(c, model)),
    ),
  );
}
