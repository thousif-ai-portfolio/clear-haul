import { useEffect, useRef, useState } from 'react';
import * as maplibregl from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';
import { LEVELS, describe, localTime, pointAlong, truckAt } from './risk.js';
import { buildHeatmap } from './heatmap.js';

maplibregl.setWorkerUrl(workerUrl);
const STYLE = 'https://tiles.openfreemap.org/styles/positron';
const EMPTY = { type: 'FeatureCollection', features: [] };
const feature = (type, coordinates, properties = {}) => ({ type: 'Feature', geometry: { type, coordinates }, properties });
const collection = (features) => ({ type: 'FeatureCollection', features });
const levelColor = ['match', ['get', 'level'], ...LEVELS.flatMap((l, i) => [i, l.color]), '#000'];

export default function RouteMap({ plan, selected, onSelect, hour, showHeat }) {
  const box = useRef(null);
  const map = useRef(null);
  const heat = useRef(null);
  const select = useRef(onSelect);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  select.current = onSelect;

  useEffect(() => {
    let m;
    try { m = new maplibregl.Map({ container: box.current, style: STYLE, center: [-98, 39], zoom: 3.4, attributionControl: { compact: true } }); } catch { setFailed(true); return undefined; }
    map.current = m;
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    m.on('load', () => {
      for (const id of ['routes', 'checkpoints', 'ends', 'truck']) m.addSource(id, { type: 'geojson', data: EMPTY });
      const chosen = ['get', 'selected'];
      m.addLayer({ id: 'route-edge', type: 'line', source: 'routes', layout: { 'line-join': 'round', 'line-cap': 'round', 'line-sort-key': ['case', chosen, 1, 0] }, paint: { 'line-color': '#fff', 'line-width': ['case', chosen, 9, 6] } });
      m.addLayer({ id: 'route-line', type: 'line', source: 'routes', layout: { 'line-join': 'round', 'line-cap': 'round', 'line-sort-key': ['case', chosen, 1, 0] }, paint: { 'line-color': ['case', chosen, '#123b4a', '#7f929a'], 'line-width': ['case', chosen, 5, 3] } });
      m.addLayer({ id: 'checkpoints', type: 'circle', source: 'checkpoints', paint: { 'circle-color': levelColor, 'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, ['case', chosen, 4, 2.5], 9, ['case', chosen, 8, 5]], 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
      m.addLayer({ id: 'truck', type: 'circle', source: 'truck', paint: { 'circle-radius': 9, 'circle-color': '#fff', 'circle-stroke-color': '#123b4a', 'circle-stroke-width': 5 } });
      const font = m.getStyle().layers.find((l) => l.layout?.['text-font'])?.layout['text-font'] ?? ['Noto Sans Regular'];
      m.addLayer({ id: 'ends', type: 'symbol', source: 'ends', layout: { 'text-field': ['get', 'label'], 'text-font': font, 'text-size': 14, 'text-offset': [0, 1.3], 'text-anchor': 'top' }, paint: { 'text-color': '#0b252f', 'text-halo-color': '#fff', 'text-halo-width': 2 } });
      m.on('click', 'route-line', (e) => { if (!m.queryRenderedFeatures(e.point, { layers: ['checkpoints'] }).length) select.current(e.features[0].properties.id); });
      m.on('click', 'checkpoints', (e) => {
        const c = JSON.parse(e.features[0].properties.info);
        const text = document.createElement('div');
        for (const [tag, line] of [['strong', `${LEVELS[c.level].name}${c.level ? ` (${c.cause})` : ''}`], ['div', `Mile ${c.mile}, arriving ${localTime(c.eta, c.utc_offset)} local time`], ['div', describe(c)], ['div', `Gusts up to ${c.gust} mph`]]) text.append(Object.assign(document.createElement(tag), { textContent: line }));
        new maplibregl.Popup({ maxWidth: '280px' }).setLngLat([c.lon, c.lat]).setDOMContent(text).addTo(m);
      });
      for (const id of ['route-line', 'checkpoints']) {
        m.on('mouseenter', id, () => { m.getCanvas().style.cursor = 'pointer'; });
        m.on('mouseleave', id, () => { m.getCanvas().style.cursor = ''; });
      }
      setReady(true);
    });
    return () => m.remove();
  }, []);

  // A new trip: build the heatmap and move the map to it.
  useEffect(() => {
    const m = map.current;
    if (!ready || !plan) return undefined;
    heat.current = buildHeatmap(plan.heatmap);
    heat.current.draw(0);
    m.addSource('heat', { type: 'canvas', canvas: heat.current.canvas, coordinates: heat.current.corners, animate: false });
    m.addLayer({ id: 'heat', type: 'raster', source: 'heat', paint: { 'raster-fade-duration': 0, 'raster-resampling': 'linear' } }, 'route-edge');
    m.getSource('ends').setData(collection([plan.origin, plan.destination].map((p) => feature('Point', [p.lon, p.lat], { label: p.label.split(',')[0] }))));
    const bounds = new maplibregl.LngLatBounds();
    for (const r of plan.routes) for (const p of r.line) bounds.extend(p);
    m.fitBounds(bounds, { padding: 50, duration: 900 });
    return () => { if (m.getLayer('heat')) { m.removeLayer('heat'); m.removeSource('heat'); } };
  }, [ready, plan]);

  useEffect(() => {
    const m = map.current;
    if (!ready || !plan) return;
    m.getSource('routes').setData(collection(plan.routes.map((r) => feature('LineString', r.line, { id: r.id, selected: r.id === selected }))));
    m.getSource('checkpoints').setData(collection(plan.routes.flatMap((r) => r.checkpoints.map((c) => feature('Point', [c.lon, c.lat], { level: c.level, selected: r.id === selected, info: JSON.stringify(c) })))));
  }, [ready, plan, selected]);

  useEffect(() => {
    const m = map.current;
    if (!ready || !plan) return undefined;
    const frame = requestAnimationFrame(() => {
      heat.current.draw(hour);
      const source = m.getSource('heat');
      source?.play(); source?.pause(); // Copies the canvas to the map once.
      const route = plan.routes.find((r) => r.id === selected);
      const mile = truckAt(route.checkpoints, plan.departure, hour * 3600);
      m.getSource('truck').setData(mile === null ? EMPTY : collection([feature('Point', pointAlong(route.line, mile / route.miles))]));
    });
    return () => cancelAnimationFrame(frame);
  }, [ready, plan, selected, hour]);

  useEffect(() => {
    if (ready && plan) map.current.setLayoutProperty('heat', 'visibility', showHeat ? 'visible' : 'none');
  }, [ready, plan, showHeat]);

  if (failed) return <p className="map-error">The map needs WebGL, which this browser has turned off. The route details still work.</p>;
  return <div ref={box} className="map" role="region" aria-label="Map of the routes" />;
}
