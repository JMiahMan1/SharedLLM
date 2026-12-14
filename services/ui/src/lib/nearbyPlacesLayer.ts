import type { GeoJSONSource, LayerSpecification, Map as MapLibreMap } from 'maplibre-gl';
import type { FuelPrices, NearbyKind, NearbyPlace } from '../types/api';
import type { MapScheme } from './mapStyle';

export const PLACES_SOURCE = 'nearby-places';
export const PLACES_DOT_LAYER = 'nearby-place';
export const PLACES_LABEL_LAYER = 'nearby-place-label';
export const PLACES_LAYERS = [PLACES_DOT_LAYER, PLACES_LABEL_LAYER] as const;
export const PLACES_KINDS_KEY = 'wander.map.places';
/** Pins only once streets are distinguishable; the query waits for this too. */
export const PLACES_MIN_ZOOM = 13;

export interface PlaceKindInfo {
  kind: NearbyKind;
  label: string;
  color: string;
}

/** Display order of the map's choice chips. */
export const PLACE_KINDS: PlaceKindInfo[] = [
  { kind: 'food', label: 'Food', color: '#ef4444' },
  { kind: 'park', label: 'Parks', color: '#22c55e' },
  { kind: 'fuel', label: 'Gas', color: '#f59e0b' },
  { kind: 'shop', label: 'Shops', color: '#8b5cf6' },
];

const OLD_GAS_KEY = 'wander.map.gas';

const KNOWN_KINDS = new Set<NearbyKind>(PLACE_KINDS.map((k) => k.kind));

function isKnownKind(value: string): value is NearbyKind {
  return KNOWN_KINDS.has(value as NearbyKind);
}

export function storedPlaceKinds(): NearbyKind[] {
  try {
    const raw = localStorage.getItem(PLACES_KINDS_KEY);
    if (raw === null) {
      return localStorage.getItem(OLD_GAS_KEY) === 'on' ? ['fuel'] : [];
    }
    const seen = new Set<NearbyKind>();
    for (const part of raw.split(',')) {
      if (isKnownKind(part)) seen.add(part);
    }
    return PLACE_KINDS.map((k) => k.kind).filter((kind) => seen.has(kind));
  } catch {
    return [];
  }
}

export function setStoredPlaceKinds(kinds: NearbyKind[]): void {
  try {
    if (kinds.length === 0) {
      localStorage.removeItem(PLACES_KINDS_KEY);
    } else {
      localStorage.setItem(PLACES_KINDS_KEY, kinds.join(','));
    }
    localStorage.removeItem(OLD_GAS_KEY);
  } catch {
    // Storage can be unavailable; the choice still works for this visit.
  }
}

export function toggleKind(kinds: NearbyKind[], kind: NearbyKind): NearbyKind[] {
  const set = new Set(kinds);
  if (set.has(kind)) {
    set.delete(kind);
  } else {
    set.add(kind);
  }
  return PLACE_KINDS.map((k) => k.kind).filter((k) => set.has(k));
}

export function placesRadiusForZoom(zoom: number): number {
  if (zoom >= 16) return 1000;
  if (zoom >= 15) return 1500;
  if (zoom >= 14) return 2500;
  return 4000;
}

export function placesCentreKey(lat: number, lon: number, zoom: number): string {
  return `${lat.toFixed(3)},${lon.toFixed(3)},${placesRadiusForZoom(zoom)}`;
}

function colorForKind(kind: NearbyKind): string {
  return PLACE_KINDS.find((k) => k.kind === kind)?.color ?? '#64748b';
}

export function placesFeatureCollection(places: NearbyPlace[]): GeoJSON.FeatureCollection<GeoJSON.Point> {
  return {
    type: 'FeatureCollection',
    features: places.map((place) => ({
      type: 'Feature',
      geometry: {
        type: 'Point',
        coordinates: [place.lon, place.lat],
      },
      properties: {
        id: place.id,
        name: place.name,
        kind: place.kind,
        color: colorForKind(place.kind),
      },
    })),
  };
}

export function nearbyPlaceLayers(scheme: MapScheme): LayerSpecification[] {
  const dark = scheme === 'dark';
  return [
    {
      id: PLACES_DOT_LAYER,
      type: 'circle',
      source: PLACES_SOURCE,
      minzoom: PLACES_MIN_ZOOM,
      paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 5, 16, 7] as never,
        'circle-color': ['get', 'color'] as never,
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 1.5,
      },
    },
    {
      id: PLACES_LABEL_LAYER,
      type: 'symbol',
      source: PLACES_SOURCE,
      minzoom: PLACES_MIN_ZOOM,
      layout: {
        'text-field': ['get', 'name'] as never,
        'text-font': ['Open Sans SemiBold'],
        'text-size': 11,
        'text-anchor': 'top',
        'text-offset': [0, 1.1],
        'text-max-width': 8,
        'text-allow-overlap': false,
        'text-padding': 2,
      },
      paint: {
        'text-color': dark ? '#e2e8f0' : '#1e293b',
        'text-halo-color': dark ? '#0b1118' : '#ffffff',
        'text-halo-width': 1.2,
      },
    },
  ];
}

export function drawNearbyPlaces(map: MapLibreMap, scheme: MapScheme, places: NearbyPlace[]): void {
  const data = placesFeatureCollection(places);
  const source = map.getSource(PLACES_SOURCE);
  if (source) {
    (source as GeoJSONSource).setData(data);
  } else {
    map.addSource(PLACES_SOURCE, { type: 'geojson', data });
  }
  const beforeLabels = map.getStyle().layers?.find((layer) => layer.type === 'symbol')?.id;
  for (const layer of nearbyPlaceLayers(scheme)) {
    if (map.getLayer(layer.id)) {
      if (layer.type === 'symbol') {
        map.setPaintProperty(layer.id, 'text-color', layer.paint?.['text-color']);
        map.setPaintProperty(layer.id, 'text-halo-color', layer.paint?.['text-halo-color']);
      }
      continue;
    }
    map.addLayer(layer, beforeLabels);
  }
}

export function removeNearbyPlaces(map: MapLibreMap): void {
  for (const id of [...PLACES_LAYERS].reverse()) {
    if (map.getLayer(id)) map.removeLayer(id);
  }
  if (map.getSource(PLACES_SOURCE)) map.removeSource(PLACES_SOURCE);
}

function readable(text: string): string {
  return text.replace(/_/g, ' ');
}

function capitalizeFirst(text: string): string {
  if (text.length === 0) return text;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function placeDetailLines(place: NearbyPlace): string[] {
  const lines: string[] = [];
  let typeLine = capitalizeFirst(readable(place.type));
  if (place.cuisine) {
    typeLine += `, ${readable(place.cuisine)}`;
  }
  lines.push(typeLine);
  if (place.address) {
    lines.push(place.address);
  }
  const m = place.distance_m;
  if (m < 1000) {
    lines.push(`${Math.round(m / 10) * 10} m away`);
  } else {
    lines.push(`${(m / 1000).toFixed(1)} km away`);
  }
  return lines;
}

export function fuelPriceText(prices: FuelPrices | undefined): string | null {
  const regular = prices?.regular;
  if (typeof regular !== 'number' || !Number.isFinite(regular)) return null;
  let text = `Regular about $${regular.toFixed(2)}`;
  const diesel = prices?.diesel;
  if (typeof diesel === 'number' && Number.isFinite(diesel)) {
    text += `, diesel about $${diesel.toFixed(2)}`;
  }
  const source = prices?.source?.trim();
  if (source) {
    text += ` (${source})`;
  }
  return text;
}
