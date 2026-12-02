export type Child = Node | string | number | null | undefined | false | Child[];
export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  const append = (child: Child): void => {
    if (Array.isArray(child)) child.forEach(append);
    else if (child instanceof Node) element.append(child);
    else if (child !== null && child !== undefined && child !== false)
      element.append(document.createTextNode(String(child)));
  };
  children.forEach(append);
  return element;
}
export function button(label: string, action: () => void, className = ''): HTMLButtonElement {
  const element = h('button', className, label);
  element.type = 'button';
  element.addEventListener('click', action);
  return element;
}
export function link(label: string, href: string): HTMLAnchorElement {
  const element = h('a', '', label);
  element.href = href;
  return element;
}
export function panel(title: string, ...children: Child[]): HTMLElement {
  return h('section', 'live-panel', h('h2', '', title), ...children);
}
export function message(text: string, failure = false): HTMLElement {
  const element = h('p', failure ? 'live-notice live-failure' : 'live-notice', text);
  element.setAttribute('role', 'status');
  return element;
}
export function terms(entries: [string, Child][]): HTMLElement {
  return h(
    'dl',
    'live-terms',
    entries.map(([name, value]) => [h('dt', '', name), h('dd', '', value)]),
  );
}
export function svg<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number>,
): SVGElementTagNameMap[K] {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, String(value));
  return element;
}
