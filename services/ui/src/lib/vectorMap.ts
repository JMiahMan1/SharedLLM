import {
  Map as MapLibreMap,
  setWorkerUrl,
  type MapOptions,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import { getMapStyle, resolveMapScheme, type MapScheme } from './mapStyle';
import { getServerOrigin } from './serverUrl';

/**
 * The self-hosted North America basemap, served by Martin as XYZ vector tiles.
 *
 * Caddy proxies /map-tiles/* to the Martin container. The tiles are MVT (gzip)
 * at z0-14, 16 OpenMapTiles layers. Ocean (water class ocean) only exists to
 * z10; at z11+ sea uses the style background.
 */
const TILES_PATH = '/map-tiles/north-america-latest/{z}/{x}/{y}';
export const MAP_ATTRIBUTION = '\u00a9 OpenStreetMap contributors \u00b7 OpenMapTiles schema';
export const MAP_MAX_ZOOM = 16;

/**
 * Where tiles and label fonts come from: the Jarvis server, unless a build sets
 * VITE_MAP_TILES_ORIGIN. The live map test (e2e/map-live) sets it so the page
 * and the tiles are on different origins, as they are in the phone app, and a
 * cross-origin (CORS) failure shows up as a blank map in the test too.
 */
export function mapServerOrigin(): string {
  const override = (import.meta.env.VITE_MAP_TILES_ORIGIN as string | undefined)?.trim();
  return (override || getServerOrigin()).replace(/\/+$/, '');
}

/** Read at call time so tests and the dev server can change location. */
export function tileArchiveUrl(): string {
  const override = (import.meta.env.VITE_MAP_TILES_URL as string | undefined)?.trim();
  if (override) return override;
  // getServerOrigin, not window.location: the Android app serves the UI from
  // https://localhost, where no tiles live. The archive is on the Jarvis server.
  try {
    return `${getServerOrigin().replace(/\/+$/, '')}${TILES_PATH}`;
  } catch {
    if (typeof window !== 'undefined' && window.location?.origin) {
      return `${window.location.origin}${TILES_PATH}`;
    }
    return TILES_PATH;
  }
}

/** Build the vector tile source for the Martin XYZ endpoint. */
export function createVectorSource(): {
  type: 'vector';
  tiles: string[];
  minzoom: number;
  maxzoom: number;
  attribution: string;
} {
  const origin = mapServerOrigin();
  return {
    type: 'vector',
    tiles: [`${origin}/map-tiles/north-america-latest/{z}/{x}/{y}`],
    minzoom: 0,
    maxzoom: 14,
    attribution: MAP_ATTRIBUTION,
  };
}

let workerConfigured = false;

/**
 * Point MapLibre at the worker Vite emitted. MapLibre otherwise looks for
 * `maplibre-gl-worker.mjs` next to its own module, which a bundled build does
 * not copy there, so the map stays blank with a 404 in the console.
 */
function configureWorker(): void {
  if (workerConfigured) return;
  workerConfigured = true;
  setWorkerUrl(maplibreWorkerUrl);
}

/**
 * The style for one map. Light and dark share the same source and layer ids,
 * so changing scheme is a style diff, not a tile reload.
 */
export type VectorStyle = Exclude<Parameters<MapLibreMap['setStyle']>[0], string | null>;

export function createBaseStyle(scheme: MapScheme): VectorStyle {
  const dark = scheme === 'dark';

  return {
    version: 8,
    glyphs: `${mapServerOrigin()}/map-tiles/font/{fontstack}/{range}`,
    sources: {
      omt: {
        ...createVectorSource(),
      },
    },
    layers: [
      {
        id: 'background',
        type: 'background',
        paint: { 'background-color': dark ? '#0b1118' : '#f2efe9' },
      },
      {
        id: 'landcover',
        type: 'fill',
        source: 'omt',
        'source-layer': 'landcover',
        paint: {
          'fill-color': [
            'match',
            ['get', 'class'],
            'wood', dark ? '#16281b' : '#bcd3a4',
            'grass', dark ? '#1a2c1d' : '#d5e6c0',
            'farmland', dark ? '#20251a' : '#e8e2c8',
            'wetland', dark ? '#10261f' : '#c7ded2',
            'ice', dark ? '#26313d' : '#e8f0f5',
            'rock', dark ? '#24272b' : '#dcdcdc',
            'sand', dark ? '#2c2a1f' : '#f1e6c8',
            dark ? '#1b2028' : '#e6e4de',
          ],
          'fill-opacity': dark ? 0.5 : 0.55,
        },
      },
      {
        id: 'landuse',
        type: 'fill',
        source: 'omt',
        'source-layer': 'landuse',
        paint: {
          'fill-color': dark ? '#121a24' : '#e9e5df',
          'fill-opacity': dark ? 0.35 : 0.35,
        },
      },
      {
        id: 'park',
        type: 'fill',
        source: 'omt',
        'source-layer': 'park',
        paint: {
          'fill-color': dark ? '#13271b' : '#c7e5c9',
          'fill-opacity': dark ? 0.6 : 0.55,
        },
      },
      {
        id: 'water',
        type: 'fill',
        source: 'omt',
        'source-layer': 'water',
        paint: { 'fill-color': dark ? '#102a3a' : '#aad3df' },
      },
      {
        id: 'waterway',
        type: 'line',
        source: 'omt',
        'source-layer': 'waterway',
        minzoom: 8,
        paint: {
          'line-color': dark ? '#17384a' : '#aad3df',
          'line-width': ['interpolate', ['linear'], ['zoom'], 8, 1, 14, 3],
        },
      },
      {
        id: 'building',
        type: 'fill',
        source: 'omt',
        'source-layer': 'building',
        minzoom: 13,
        paint: {
          'fill-color': dark ? '#1a2330' : '#d9d0c9',
          'fill-opacity': dark ? 0.8 : 0.65,
        },
      },
      {
        id: 'road-casing',
        type: 'line',
        source: 'omt',
        'source-layer': 'transportation',
        minzoom: 10,
        filter: ['in', ['get', 'class'], ['literal', ['motorway', 'trunk', 'primary', 'secondary']]],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: {
          'line-color': dark ? '#05090f' : '#ffffff',
          'line-width': ['interpolate', ['linear'], ['zoom'], 10, 2, 14, 7, 16, 12],
        },
      },
      {
        id: 'roads',
        type: 'line',
        source: 'omt',
        'source-layer': 'transportation',
        filter: ['!=', 'class', 'rail'],
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: {
          'line-color': [
            'match',
            ['get', 'class'],
            'motorway', dark ? '#8e5a66' : '#e892a2',
            'trunk', dark ? '#8b6452' : '#f9b29c',
            'primary', dark ? '#8b7445' : '#fcd6a4',
            'secondary', dark ? '#6e7047' : '#f7fabf',
            'tertiary', dark ? '#3f4755' : '#ffffff',
            'minor', dark ? '#3a414e' : '#ffffff',
            'service', dark ? '#343b47' : '#ffffff',
            'track', dark ? '#4a4437' : '#d8c8a8',
            'path', dark ? '#4a4034' : '#c9a77c',
            dark ? '#3a414e' : '#ffffff',
          ],
          'line-width': ['interpolate', ['linear'], ['zoom'], 4, 0.5, 8, 0.9, 12, 1.8, 14, 3.2, 16, 6],
        },
      },
      {
        id: 'rail',
        type: 'line',
        source: 'omt',
        'source-layer': 'transportation',
        filter: ['==', 'class', 'rail'],
        paint: {
          'line-color': dark ? '#4b5563' : '#9e9e9e',
          'line-width': 1,
          'line-dasharray': [2, 2],
        },
      },
      {
        id: 'boundary',
        type: 'line',
        source: 'omt',
        'source-layer': 'boundary',
        filter: ['<=', ['get', 'admin_level'], 4],
        paint: {
          'line-color': dark ? '#3b4452' : '#9e9e9e',
          'line-width': ['match', ['get', 'admin_level'], 2, 1.6, 1.0],
          'line-dasharray': [3, 2],
          'line-opacity': 0.7,
        },
      },
      {
        id: 'transportation_name',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'transportation_name',
        minzoom: 8,
        filter: ['==', ['get', 'class'], 'motorway'],
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans SemiBold'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 8, 10, 12, 12, 14, 14],
          'text-allow-overlap': false,
          'text-padding': 8,
          'text-max-width': 10,
          'symbol-placement': 'line',
        },
        paint: {
          'text-color': dark ? '#d7e0ea' : '#333333',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1.3,
        },
      },
      {
        id: 'place-city',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'place',
        minzoom: 3,
        filter: ['in', ['get', 'class'], ['literal', ['city', 'town']]],
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans SemiBold'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 4, 10, 8, 13, 12, 16],
          'text-allow-overlap': false,
          'text-padding': 8,
          'text-max-width': 10,
        },
        paint: {
          'text-color': dark ? '#d7e0ea' : '#333333',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1.3,
        },
      },
      {
        id: 'place-village',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'place',
        minzoom: 8,
        filter: [
          'in',
          ['get', 'class'],
          ['literal', ['village', 'hamlet', 'suburb', 'neighbourhood', 'isolated_dwelling']],
        ],
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans SemiBold'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 8, 10, 14, 12],
          'text-allow-overlap': false,
          'text-padding': 6,
          'text-max-width': 10,
        },
        paint: {
          'text-color': dark ? '#b8c3d1' : '#444444',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1.2,
        },
      },
      {
        id: 'poi',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'poi',
        minzoom: 12,
        filter: ['in', ['get', 'class'], ['literal', ['poi', 'shop', 'amenity', 'tourism']]],
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans Regular'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 12, 10, 14, 11, 16, 12],
          'text-allow-overlap': false,
          'text-padding': 4,
          'text-max-width': 8,
        },
        paint: {
          'text-color': dark ? '#b8c3d1' : '#444444',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1,
        },
      },
      {
        id: 'water_name',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'water_name',
        minzoom: 10,
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans Regular'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 10, 10, 14, 12, 16, 14],
          'text-allow-overlap': false,
          'text-padding': 4,
          'text-max-width': 10,
        },
        paint: {
          'text-color': dark ? '#6aa7c8' : '#2a6f8f',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1.2,
        },
      },
      {
        id: 'aerodrome_label',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'aerodrome_label',
        minzoom: 8,
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans SemiBold'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 8, 10, 12, 11, 14, 12],
          'text-allow-overlap': false,
          'text-padding': 4,
          'text-max-width': 10,
        },
        paint: {
          'text-color': dark ? '#d7e0ea' : '#333333',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1.2,
        },
      },
      {
        id: 'mountain_peak',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'mountain_peak',
        minzoom: 8,
        layout: {
          'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']],
          'text-font': ['Open Sans Regular'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 8, 9, 12, 10, 14, 11],
          'text-allow-overlap': false,
          'text-padding': 4,
          'text-max-width': 8,
        },
        paint: {
          'text-color': dark ? '#b8c3d1' : '#444444',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 1,
        },
      },
      {
        id: 'housenumber',
        type: 'symbol',
        source: 'omt',
        'source-layer': 'housenumber',
        minzoom: 14,
        layout: {
          'text-field': ['get', 'housenumber'],
          'text-font': ['Open Sans Regular'],
          'text-size': 10,
          'text-allow-overlap': false,
          'text-padding': 2,
        },
        paint: {
          'text-color': dark ? '#888888' : '#666666',
          'text-halo-color': dark ? '#0b1118' : '#ffffff',
          'text-halo-width': 0.5,
        },
      },
    ],
  };
}

export interface VectorMapOptions {
  center?: [number, number];
  zoom?: number;
  scheme?: MapScheme;
  interactive?: boolean;
  attribution?: boolean;
  /** Collapse the credit to an info button on small screens. The credit stays. */
  compactAttribution?: boolean;
  cooperativeGestures?: boolean;
}

/** Create a MapLibre map on the shared basemap. */
export function createVectorMap(container: HTMLElement, options: VectorMapOptions = {}): MapLibreMap {
  configureWorker();
  const mapOptions: MapOptions = {
    container,
    style: createBaseStyle(options.scheme ?? 'light'),
    center: options.center ?? [-98.35, 39.5],
    zoom: options.zoom ?? 4,
    minZoom: 2,
    maxZoom: MAP_MAX_ZOOM,
    renderWorldCopies: false,
    interactive: options.interactive ?? true,
    cooperativeGestures: options.cooperativeGestures ?? false,
  };
  if (options.attribution === false) mapOptions.attributionControl = false;
  else if (options.compactAttribution) mapOptions.attributionControl = { compact: true };
  return new MapLibreMap(mapOptions);
}

/** The light or dark scheme the map should use at its current centre. */
export function schemeAtMapCentre(map: MapLibreMap): MapScheme {
  const centre = map.getCenter();
  return resolveMapScheme(getMapStyle(), Date.now(), { lat: centre.lat, lon: centre.lng });
}

/** Swap between the light and dark variants without touching tiles. */
export function setMapScheme(map: MapLibreMap, scheme: MapScheme): void {
  map.setStyle(createBaseStyle(scheme), { diff: true });
}