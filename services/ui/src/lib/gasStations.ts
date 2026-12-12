import type { LayerSpecification, Map as MapLibreMap } from 'maplibre-gl';
import type { MapScheme } from './mapStyle';

/**
 * Gas stations and the area's average fuel price, drawn on Wander's map.
 *
 * Stations come from the household basemap's own "poi" layer (class "fuel"),
 * so showing them costs no requests. Prices are AAA daily averages for the
 * metro or state, not per-station prices: a chip says "about", names the area
 * it came from, and never ties a price to a station.
 */

/** The station points live in the basemap's existing vector source. */
export const GAS_SOURCE = 'omt';
export const GAS_SOURCE_LAYER = 'poi';
export const GAS_RING_LAYER = 'gas-station';
export const GAS_LABEL_LAYER = 'gas-station-label';
export const GAS_LAYERS = [GAS_RING_LAYER, GAS_LABEL_LAYER] as const;

/** Off until asked for; the choice is remembered on this device. */
export const GAS_TOGGLE_KEY = 'wander.map.gas';

/** Fuel icons and names only once streets are distinguishable. */
export const GAS_STATION_MIN_ZOOM = 13;
/** Below this the view spans a region, so an area average says little. */
export const GAS_PRICE_MIN_ZOOM = 10;

/** The basemap tags petrol stations as poi class "fuel". */
export function gasFilter(): unknown[] {
  return ['==', ['get', 'class'], 'fuel'];
}

/** A station's name, or a plain fallback when the tile has none. */
export function gasStationName(properties: Record<string, unknown> | null | undefined): string {
  const name = properties?.['name:latin'] ?? properties?.name;
  return typeof name === 'string' && name.trim() ? name.trim() : 'Gas station';
}

/**
 * The price query key for the map centre: two decimals (about a kilometre),
 * so settling back on the same corner reuses the cached answer.
 */
export function gasCentreKey(lat: number, lon: number): string {
  return `${lat.toFixed(2)},${lon.toFixed(2)}`;
}

export interface FuelPricesHere {
  source?: string;
  prices?: { regular?: number | null } | null;
}

/**
 * One short line for the map chip, or null while there is no regular price.
 * The wording makes clear the number is the area's average, not this station's.
 */
export function gasPriceChipText(report: FuelPricesHere | undefined): string | null {
  const regular = report?.prices?.regular;
  if (typeof regular !== 'number' || !Number.isFinite(regular)) return null;
  const source = report?.source?.trim();
  return source
    ? `Regular about $${regular.toFixed(2)} here (${source})`
    : `Regular about $${regular.toFixed(2)} here`;
}

/** Whether the Gas toggle was left on, last time this device used the map. */
export function gasToggleStored(): boolean {
  try {
    return localStorage.getItem(GAS_TOGGLE_KEY) === 'on';
  } catch {
    // A private WebView can refuse storage; gas simply starts off there.
    return false;
  }
}

export function setGasToggleStored(on: boolean): void {
  try {
    if (on) localStorage.setItem(GAS_TOGGLE_KEY, 'on');
    else localStorage.removeItem(GAS_TOGGLE_KEY);
  } catch {
    // Same as above: the toggle still works for this visit.
  }
}

/**
 * The two layers for the stations, as plain specs so tests can check them
 * without a map. Light and dark differ only in the label colour.
 */
export function gasStationLayers(scheme: MapScheme): LayerSpecification[] {
  const dark = scheme === 'dark';
  return [
    {
      id: GAS_RING_LAYER,
      type: 'circle',
      source: GAS_SOURCE,
      'source-layer': GAS_SOURCE_LAYER,
      minzoom: GAS_STATION_MIN_ZOOM,
      filter: gasFilter() as never,
      paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 4, 16, 6] as never,
        'circle-color': '#f59e0b',
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 1.5,
      },
    },
    {
      id: GAS_LABEL_LAYER,
      type: 'symbol',
      source: GAS_SOURCE,
      'source-layer': GAS_SOURCE_LAYER,
      minzoom: GAS_STATION_MIN_ZOOM,
      filter: gasFilter() as never,
      layout: {
        'text-field': ['coalesce', ['get', 'name:latin'], ['get', 'name']] as never,
        'text-font': ['Open Sans SemiBold'],
        'text-size': 11,
        'text-anchor': 'top',
        'text-offset': [0, 1.1],
        'text-max-width': 8,
        'text-allow-overlap': false,
        'text-padding': 2,
      },
      paint: {
        'text-color': dark ? '#fde68a' : '#92400e',
        'text-halo-color': dark ? '#0b1118' : '#ffffff',
        'text-halo-width': 1.2,
      },
    },
  ];
}

/**
 * Add or refresh the station layers. The basemap source is always present, so
 * only layers are added; a style change drops them and the caller draws again
 * on "styledata", as the route layers do. Throws while the style is loading.
 */
export function drawGasStations(map: MapLibreMap, scheme: MapScheme): void {
  if (!map.getSource(GAS_SOURCE)) return;
  // Under the map's labels, like the routes, so street names stay on top.
  const beforeLabels = map.getStyle().layers?.find((layer) => layer.type === 'symbol')?.id;
  for (const layer of gasStationLayers(scheme)) {
    if (map.getLayer(layer.id)) {
      // A style diff can keep the layer; make sure it follows the scheme.
      if (layer.type === 'symbol') {
        map.setPaintProperty(layer.id, 'text-color', layer.paint?.['text-color']);
        map.setPaintProperty(layer.id, 'text-halo-color', layer.paint?.['text-halo-color']);
      }
      continue;
    }
    map.addLayer(layer, beforeLabels);
  }
}

/** Take the station layers off the map; safe when they are not there. */
export function removeGasStations(map: MapLibreMap): void {
  for (const id of [...GAS_LAYERS].reverse()) {
    if (map.getLayer(id)) map.removeLayer(id);
  }
}
