import maplibregl from 'maplibre-gl/dist/maplibre-gl-csp.js';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-csp-worker.js?url';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { FeatureCollection, Feature, Geometry } from 'geojson';
import type { GeoJSONSource, Map as MapInstance } from 'maplibre-gl';
import { button, h, message, panel } from '../../live/dom';
import { claim, healthSummary } from '../../live/components';
import { geometry } from '../../live/geometry';
import {
  DOMAINS,
  idOf,
  isStale,
  lensKeep,
  lensWindow,
  provenance,
  row,
  str,
  type Edition,
  type Lens,
} from '../../live/model';
import { lensControls } from './brief';
maplibregl.setWorkerUrl(workerUrl);
export function renderMap(root: HTMLElement, model: Edition): () => void {
  let map: MapInstance | undefined,
    lens: Lens = 'all',
    earlier = false,
    end = Date.parse(str(row(model.meta.window).to)),
    disposed = false;
  const enabled = new Set(DOMAINS);
  const controls = h('div', 'live-toolbar'),
    lenses = h('div'),
    viewport = h('div', 'live-map');
  viewport.setAttribute('role', 'region');
  viewport.setAttribute('aria-label', 'Issuer event map');
  const status = message('Loading basemap…'),
    selected = panel('Selected record', message('Choose a mapped item or a record in the lists below.'));
  const lists = h('div', 'live-two-col');
  const slider = h('input');
  slider.type = 'range';
  slider.step = '900000';
  slider.setAttribute('aria-label', 'Map window end');
  const windowLabel = h('output');
  const older = h('input');
  older.type = 'checkbox';
  controls.append(
    h('label', 'live-field', h('span', '', 'Map window end'), slider),
    windowLabel,
    h('label', '', older, ' Include earlier context'),
  );
  for (const domain of DOMAINS) {
    const check = h('input');
    check.type = 'checkbox';
    check.checked = true;
    check.addEventListener('change', () => {
      if (check.checked) enabled.add(domain);
      else enabled.delete(domain);
      update();
    });
    controls.append(h('label', '', check, ` ${domain}`));
  }
  root.append(
    lenses,
    healthSummary(model),
    message(
      'Basemap: OpenFreeMap. Tile requests reveal the viewed map area. Your watchlist and kit are never sent. Places without supplied coordinates stay in the tray.',
    ),
    controls,
    viewport,
    status,
    selected,
    lists,
  );
  let features: Feature<Geometry>[] = [];
  function update(): void {
    const win = lensWindow(model, lens);
    slider.min = String(Date.parse(win.from));
    slider.max = String(Date.parse(win.to));
    slider.value = String(end);
    windowLabel.textContent = `${win.from} → ${new Date(end).toISOString()}`;
    lenses.replaceChildren(
      lensControls(lens, (next) => {
        lens = next;
        end = Date.parse(lensWindow(model, lens).to);
        update();
        lenses.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus();
      }),
    );
    const events = model.events.filter((e) => {
      const time = Date.parse(str(row(e.time).iso));
      return (
        lensKeep(e, lens, model) &&
        enabled.has(str(e.domain)) &&
        (Number.isFinite(time) ? time <= end && (earlier || time >= Date.parse(win.from)) : earlier)
      );
    });
    features = [];
    const mapped = [],
      noCoordinates = [];
    for (const event of events) {
      const shape = geometry(event);
      const card = claim(event, model, lens);
      const precision = str(row(event.geo).precision);
      if (shape) {
        const feature: Feature<Geometry> = {
          type: 'Feature',
          geometry: shape,
          properties: { id: idOf(event), stale: isStale(event, model), provenance: provenance(event) },
        };
        features.push(feature);
        card.append(
          h(
            'p',
            'live-meta',
            `${['approximate', 'schematic'].includes(precision) ? 'Approximate position' : precision} · ${str(row(event.geo).note)}`,
          ),
        );
        card.append(
          button('Select on map', () => {
            selected.replaceChildren(h('h2', '', 'Selected record'), claim(event, model, lens));
            if (shape.type === 'Point') map?.jumpTo({ center: [shape.coordinates[0], shape.coordinates[1]], zoom: 5 });
            selected.scrollIntoView({ block: 'nearest' });
          }),
        );
        mapped.push(card);
      } else {
        card.append(
          h('p', 'live-meta', str(row(event.geo).note, 'No permitted source coordinates; no position guessed.')),
        );
        noCoordinates.push(card);
      }
    }
    lists.replaceChildren(
      panel(`On the map · ${mapped.length}`, mapped.length ? mapped : message('No mapped records in this window.')),
      panel(
        `No coordinates · ${noCoordinates.length}`,
        noCoordinates.length ? noCoordinates : message('No coordinate-free records in this window.'),
      ),
    );
    const source = map?.getSource('edition-events') as GeoJSONSource | undefined;
    source?.setData({ type: 'FeatureCollection', features } satisfies FeatureCollection);
  }
  slider.addEventListener('input', () => {
    end = Number(slider.value);
    update();
  });
  older.addEventListener('change', () => {
    earlier = older.checked;
    update();
  });
  update();
  try {
    map = new maplibregl.Map({
      container: viewport,
      style: 'https://tiles.openfreemap.org/styles/dark',
      center: [0, 20],
      zoom: 1.4,
      attributionControl: false,
    });
    map.addControl(new maplibregl.AttributionControl({ compact: true }));
    map.addControl(new maplibregl.NavigationControl());
    map.on('error', () => {
      if (!disposed)
        status.textContent = 'Could not read part of the map or basemap. The sourced record lists remain available.';
    });
    map.on('load', () => {
      if (!map || disposed) return;
      status.textContent =
        'Basemap loaded. LIVE, VERIFIED and CHECKED identify record provenance; STALE means a failed source read.';
      map.addSource('edition-events', { type: 'geojson', data: { type: 'FeatureCollection', features } });
      const color = getComputedStyle(root).getPropertyValue('--nw-accent').trim();
      map.addLayer({
        id: 'edition-areas',
        type: 'fill',
        source: 'edition-events',
        filter: ['==', ['geometry-type'], 'Polygon'],
        paint: { 'fill-color': color, 'fill-opacity': 0.18 },
      });
      map.addLayer({
        id: 'edition-points',
        type: 'circle',
        source: 'edition-events',
        filter: ['==', ['geometry-type'], 'Point'],
        paint: { 'circle-color': color, 'circle-radius': 7, 'circle-opacity': ['case', ['get', 'stale'], 0.4, 0.9] },
      });
      for (const layer of ['edition-areas', 'edition-points'])
        map.on('click', layer, (event) => {
          const id = event.features?.[0]?.properties?.id;
          const record = model.events.find((e) => idOf(e) === id);
          if (record) selected.replaceChildren(h('h2', '', 'Selected record'), claim(record, model, lens));
        });
    });
  } catch {
    status.textContent =
      'Could not initialize the map (WebGL or worker unavailable). Use the sourced record lists below.';
  }
  return () => {
    disposed = true;
    map?.remove();
    map = undefined;
  };
}
