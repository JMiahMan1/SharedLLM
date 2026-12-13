import type { GeoJSONSource, Map as MapLibreMap } from 'maplibre-gl';
import type { DirectionsRoute } from '../types/api';

/** Directions drawn on a MapLibre map: the chosen route on top, the alternatives grey under it. */

export const ROUTE_SOURCE = 'directions-route';
export const ROUTE_LAYERS = ['directions-route-alt', 'directions-route-casing', 'directions-route-line', 'directions-route-end'] as const;

interface RouteFeature {
  type: 'Feature';
  properties: { index: number; selected: number; end?: number };
  geometry: { type: 'LineString'; coordinates: [number, number][] } | { type: 'Point'; coordinates: [number, number] };
}
interface RouteFeatures {
  type: 'FeatureCollection';
  features: RouteFeature[];
}

export function routeFeatures(routes: DirectionsRoute[], selected: number): RouteFeatures {
  const features: RouteFeature[] = routes.map((route, index): RouteFeature => ({
    type: 'Feature',
    properties: { index, selected: index === selected ? 1 : 0 },
    geometry: { type: 'LineString', coordinates: route.geometry },
  }));
  // The chosen one last, so it is drawn over the others where they share a road.
  features.sort((a, b) => a.properties.selected - b.properties.selected);
  const chosen = routes[selected];
  const start = chosen?.geometry[0];
  const end = chosen?.geometry[chosen.geometry.length - 1];
  if (start && end) {
    features.push({ type: 'Feature', properties: { index: selected, selected: 1, end: 0 }, geometry: { type: 'Point', coordinates: start } });
    features.push({ type: 'Feature', properties: { index: selected, selected: 1, end: 1 }, geometry: { type: 'Point', coordinates: end } });
  }
  return { type: 'FeatureCollection', features };
}

/** [[west, south], [east, north]] around a route, or null for an empty one. */
export function routeBounds(route: DirectionsRoute | undefined): [[number, number], [number, number]] | null {
  if (!route?.geometry.length) return null;
  let [w, s] = route.geometry[0];
  let [e, n] = route.geometry[0];
  for (const [lon, lat] of route.geometry) {
    w = Math.min(w, lon);
    e = Math.max(e, lon);
    s = Math.min(s, lat);
    n = Math.max(n, lat);
  }
  return [[w, s], [e, n]];
}

/** The point half way along a route's line, where its duration label sits. */
export function routeMidpoint(route: DirectionsRoute): [number, number] | null {
  const points = route.geometry;
  if (points.length === 0) return null;
  if (points.length === 1) return points[0];
  const legs = points.slice(1).map((p, i) => Math.hypot(p[0] - points[i][0], p[1] - points[i][1]));
  const total = legs.reduce((sum, leg) => sum + leg, 0);
  if (total === 0) return points[Math.floor(points.length / 2)];
  let walked = 0;
  for (let i = 0; i < legs.length; i += 1) {
    if (walked + legs[i] >= total / 2) {
      // Part way along this leg is the middle of the line.
      const t = (total / 2 - walked) / legs[i];
      const [ax, ay] = points[i];
      const [bx, by] = points[i + 1];
      return [ax + (bx - ax) * t, ay + (by - ay) * t];
    }
    walked += legs[i];
  }
  return points[points.length - 1];
}

/**
 * Put the routes on the map, adding the source and layers the first time
 * (and again after a style change, which drops them). Under the map's labels,
 * so street names stay readable. Throws while the style itself is still loading.
 */
export function drawRoutes(map: MapLibreMap, routes: DirectionsRoute[], selected: number): void {
  const data = routeFeatures(routes, selected);
  const source = map.getSource(ROUTE_SOURCE) as GeoJSONSource | undefined;
  if (source) {
    source.setData(data as never);
    return;
  }
  if (!routes.length) return;
  // Not isStyleLoaded(): that also waits for every tile, and on a slow
  // connection the route would not appear until the whole map had loaded.
  // addSource throws only while the style itself is loading; the caller retries.
  const beforeLabels = map.getStyle().layers?.find((layer) => layer.type === 'symbol')?.id;
  map.addSource(ROUTE_SOURCE, { type: 'geojson', data: data as never });
  const lines = ['all', ['==', ['geometry-type'], 'LineString']] as const;
  map.addLayer(
    {
      id: 'directions-route-alt',
      type: 'line',
      source: ROUTE_SOURCE,
      filter: [...lines, ['==', ['get', 'selected'], 0]] as never,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#94a3b8', 'line-width': 5, 'line-opacity': 0.75 },
    },
    beforeLabels,
  );
  map.addLayer(
    {
      id: 'directions-route-casing',
      type: 'line',
      source: ROUTE_SOURCE,
      filter: [...lines, ['==', ['get', 'selected'], 1]] as never,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#0c4a6e', 'line-width': 9 },
    },
    beforeLabels,
  );
  map.addLayer(
    {
      id: 'directions-route-line',
      type: 'line',
      source: ROUTE_SOURCE,
      filter: [...lines, ['==', ['get', 'selected'], 1]] as never,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#38bdf8', 'line-width': 5 },
    },
    beforeLabels,
  );
  map.addLayer({
    id: 'directions-route-end',
    type: 'circle',
    source: ROUTE_SOURCE,
    filter: ['==', ['geometry-type'], 'Point'],
    // The start white (where you are), the end blue.
    paint: {
      'circle-radius': 7,
      'circle-color': ['case', ['==', ['get', 'end'], 1], '#38bdf8', '#ffffff'],
      'circle-stroke-color': '#0c4a6e',
      'circle-stroke-width': 3,
    },
  });
}
