import { button, h, message, terms } from './dom';
import { claimOk, nestedClaim, healthy, idOf, row, rows, str, strings, type Edition, type Row } from './model';
let active: (() => void) | undefined;
export function closeEvidence(): void {
  active?.();
}
export function evidenceRefs(ids: unknown, model: Edition): HTMLElement {
  const group = h('span', 'live-evidence');
  for (const id of strings(ids)) {
    const trigger = button(id, () => openEvidence(id, model, trigger));
    trigger.setAttribute('aria-label', `Open evidence ${id}`);
    trigger.setAttribute('aria-haspopup', 'dialog');
    group.append(trigger);
  }
  return group;
}
export function openEvidence(id: string, model: Edition, trigger?: HTMLElement): void {
  closeEvidence();
  const heading = h('h2', '', 'Evidence');
  heading.id = 'live-evidence-title';
  const dialog = h('dialog', 'live-root live-drawer', heading, h('p', 'live-mono', id));
  dialog.setAttribute('aria-labelledby', heading.id);
  dialog.setAttribute('aria-modal', 'true');
  const returnTo = trigger ?? (document.activeElement instanceof HTMLElement ? document.activeElement : undefined);
  const background = [...document.body.children]
    .filter((e): e is HTMLElement => e instanceof HTMLElement)
    .map((e) => ({ e, inert: e.inert }));
  const close = () => {
    document.removeEventListener('keydown', onKey, true);
    window.removeEventListener('popstate', close);
    window.removeEventListener('hashchange', close);
    dialog.remove();
    for (const { e, inert } of background) e.inert = inert;
    if (returnTo?.isConnected) returnTo.focus();
    active = undefined;
  };
  const closeButton = button('Close evidence', close);
  function onKey(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
    if (event.key === 'Tab') {
      const controls = [...dialog.querySelectorAll<HTMLElement>('button, a[href]')];
      const first = controls[0],
        last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
  }
  dialog.append(closeButton);
  const evidence = model.evidence.get(id);
  if (!evidence) dialog.append(message('Could not read this evidence record. It is absent from this edition.', true));
  else {
    const e = evidence;
    if (!healthy(e.read_health))
      dialog.append(
        message(
          `Could not read — ${str(e.read_health, 'read health UNKNOWN')}. Stored quotations are not a new successful read.`,
          true,
        ),
      );
    dialog.append(
      h('h3', '', str(e.title, 'Source record')),
      terms([
        ['Issuer', str(e.issuer, 'Unknown')],
        ['Source URL (reference only)', str(e.url || e.item_url, 'Not supplied')],
        ['Published — issuer text', str(e.published_text || e.published_at, 'Unknown')],
        ['Fetched', str(e.fetched_at || e.read_at, 'Unknown')],
        ['Raw path (reference only)', str(e.raw_file || e.raw_path, 'Not supplied')],
        ['Raw SHA-256', str(e.raw_sha256 || e.sha256, 'Not supplied')],
        ['Received SHA-256', str(e.sha256_received, 'Not supplied')],
      ]),
      h('h3', '', 'Stored quote (verbatim)'),
      str(e.quote) ? h('blockquote', 'live-quote', str(e.quote)) : h('p', '', 'No quote supplied.'),
    );
    if (e.figure) dialog.append(h('h3', '', 'Recorded figure'), h('p', '', str(e.figure)));
    for (const figure of rows(e.figures))
      dialog.append(
        h('h4', '', str(figure.label, 'Additional quote')),
        h('blockquote', 'live-quote', str(figure.quote || figure.text)),
      );
    if (e.translation)
      dialog.append(
        h('h3', '', str(row(e.translation).label, 'Supplied translation')),
        h('p', '', str(row(e.translation).text)),
      );
    if (e.does_not_show) dialog.append(h('h3', '', 'Source limits'), h('p', '', str(e.does_not_show)));
  }
  const admitted = [
    ...model.events,
    ...model.lines,
    ...model.links,
    ...model.forecasts,
    ...model.guidance,
    ...model.rules,
    ...rows(model.files.forecasts.record).filter((c) => claimOk(c, model)),
  ];
  const children: Row[] = [];
  for (const parent of [...model.events, ...model.forecasts]) {
    const deep = row(parent.deep_dive);
    for (const value of [
      ...rows(deep.why),
      ...rows(deep.timeline),
      ...rows(parent.for),
      ...rows(parent.against),
      ...(parent.weighing ? [row(parent.weighing)] : []),
    ]) {
      const normalized = nestedClaim(value, parent);
      if (claimOk(normalized, model)) children.push(normalized);
    }
  }
  const seen = new Set<string>();
  const citations = [...admitted, ...children].filter((c) => {
    const key = idOf(c) || str(c.title || c.text);
    if (!strings(c.evidence_ids).includes(id) || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  dialog.append(
    h('h3', '', 'Items citing this evidence'),
    citations.length
      ? h(
          'ul',
          '',
          citations.map((c) =>
            h('li', '', `${str(c.kind)} · ${str(c.title || c.text || c.basis || c.from_label, idOf(c))}`),
          ),
        )
      : h('p', '', 'No citing items in this edition.'),
  );
  document.body.append(dialog);
  background.forEach(({ e }) => {
    e.inert = true;
  });
  active = close;
  document.addEventListener('keydown', onKey, true);
  window.addEventListener('popstate', close);
  window.addEventListener('hashchange', close);
  dialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    close();
  });
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', '');
  closeButton.focus();
}
