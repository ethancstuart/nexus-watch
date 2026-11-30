import '../../styles/live.css';
import { button, h, link, message } from '../../live/dom';
import { closeEvidence } from '../../live/evidence';
import { localEditor } from '../../live/editor';
import { loadEdition, str } from '../../live/model';
import { renderBrief } from './brief';
import { renderCoverage } from './coverage';
import { renderDeep } from './deep';
import { renderForecasts } from './forecasts';
import { renderReadiness } from './readiness';
export type LivePage = 'brief' | 'map' | 'watch' | 'deep' | 'readiness' | 'coverage' | 'forecasts';
const titles: Record<LivePage, string> = {
  brief: 'Brief',
  map: 'Map',
  watch: 'Watchboard',
  deep: 'Deep Dive',
  readiness: 'Readiness',
  coverage: 'Source coverage',
  forecasts: 'Forecasts & calibration',
};
let disposePrevious: (() => void) | undefined;
export async function renderLive(root: HTMLElement, page: LivePage, id = ''): Promise<void> {
  disposePrevious?.();
  const controller = new AbortController();
  let mapCleanup: (() => void) | undefined;
  const shell = h('main', 'live-root');
  const content = h('div');
  const nav = h('nav', 'live-nav');
  nav.setAttribute('aria-label', 'Live edition');
  for (const [label, href, target] of [
    ['Brief', '/live', 'brief'],
    ['Map', '/live/map', 'map'],
    ['Watchboard', '/live/watch', 'watch'],
    ['Readiness', '/live/readiness', 'readiness'],
    ['Coverage', '/live/coverage', 'coverage'],
    ['Forecasts', '/live/forecasts', 'forecasts'],
  ]) {
    const anchor = link(label, href);
    if (target === page) anchor.setAttribute('aria-current', 'page');
    nav.append(anchor);
  }
  const editionLabel = h('p', 'live-meta', 'Reading the public edition…');
  shell.append(
    h('header', 'live-header', link('NexusWatch', '/'), h('h1', '', titles[page]), editionLabel, nav),
    content,
  );
  root.replaceChildren(shell);
  document.title = `${titles[page]} · NexusWatch`;
  const observer = new MutationObserver(() => {
    if (!shell.isConnected) dispose();
  });
  const dispose = () => {
    controller.abort();
    mapCleanup?.();
    mapCleanup = undefined;
    closeEvidence();
    observer.disconnect();
  };
  disposePrevious = dispose;
  observer.observe(root, { childList: true });
  const retry = () => {
    void renderLive(root, page, id);
  };
  content.append(message('Loading edition…'));
  const result = await loadEdition(fetch, controller.signal);
  if (controller.signal.aborted || !shell.isConnected) return;
  content.replaceChildren();
  if (!result.ok && !result.cached) {
    editionLabel.textContent = 'Could not read the public edition.';
    content.append(
      message(`Could not read — ${result.reason} Coverage and current conditions are unknown.`, true),
      button('Try again', retry),
    );
    if (page === 'watch') content.append(localEditor('watch'));
    if (page === 'readiness') renderReadiness(content);
    return;
  }
  const model = result.ok ? result.model : result.cached!;
  if (result.ok) editionLabel.textContent = `Edition ${str(model.meta.edition_id)} · as of ${str(model.meta.as_of)}`;
  else {
    editionLabel.textContent = `Showing the last edition we could read, from ${str(model.meta.as_of)} — latest request failed`;
    editionLabel.classList.add('live-failure');
    editionLabel.setAttribute('role', 'status');
    content.append(
      message(
        'Could not read the latest edition. Everything below is from the cached snapshot; current conditions and source health are unknown.',
        true,
      ),
      button('Try again', retry),
    );
  }
  if (model.withheld)
    content.append(
      message(
        `${model.withheld} record(s) withheld: missing required labels, provenance, evidence, or forecast fingerprint.`,
        true,
      ),
    );
  // Render into a child so each view can replace itself without removing boundary notices.
  const view = h('div');
  content.append(view);
  try {
    if (page === 'brief') renderBrief(view, model);
    else if (page === 'watch') view.append(localEditor('watch', model));
    else if (page === 'readiness') renderReadiness(view, model);
    else if (page === 'coverage') renderCoverage(view, model);
    else if (page === 'forecasts') renderForecasts(view, model);
    else if (page === 'deep') {
      let decoded = '';
      try {
        decoded = decodeURIComponent(id);
      } catch {
        /* Malformed route IDs never enter telemetry. */
      }
      renderDeep(view, model, decoded);
    } else {
      const module = await import('./map');
      if (controller.signal.aborted || !shell.isConnected) return;
      mapCleanup = module.renderMap(view, model);
    }
  } catch {
    // Do not forward exceptions or private editor values to shared error capture.
    view.replaceChildren(
      message('Could not read this view. The edition could not be displayed.', true),
      button('Try again', retry),
    );
  }
}
