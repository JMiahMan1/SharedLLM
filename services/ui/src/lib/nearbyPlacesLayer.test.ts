import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  PLACES_DOT_LAYER,
  PLACES_KINDS_KEY,
  PLACES_LABEL_LAYER,
  PLACES_LAYERS,
  PLACES_MIN_ZOOM,
  PLACES_SOURCE,
  drawNearbyPlaces,
  fuelPriceText,
  nearbyPlaceLayers,
  placeDetailLines,
  placesCentreKey,
  placesFeatureCollection,
  placesRadiusForZoom,
  removeNearbyPlaces,
  setStoredPlaceKinds,
  storedPlaceKinds,
  toggleKind,
} from './nearbyPlacesLayer';
import type { NearbyPlace } from '../types/api';

beforeEach(() => localStorage.clear());

describe('storedPlaceKinds', () => {
  it('reads the comma list, ignores unknown names, keeps order, and drops duplicates', () => {
    localStorage.setItem(PLACES_KINDS_KEY, 'shop,unknown,fuel,shop,food');
    expect(storedPlaceKinds()).toEqual(['food', 'fuel', 'shop']);
  });

  it('migrates the old Gas key to fuel when the new key is absent', () => {
    localStorage.setItem('wander.map.gas', 'on');
    expect(storedPlaceKinds()).toEqual(['fuel']);
  });

  it('returns an empty list when no key is stored', () => {
    expect(storedPlaceKinds()).toEqual([]);
  });

  it('returns an empty list on storage errors', () => {
    const original = localStorage.getItem;
    localStorage.getItem = () => {
      throw new Error('blocked');
    };
    try {
      expect(storedPlaceKinds()).toEqual([]);
    } finally {
      localStorage.getItem = original;
    }
  });
});

describe('setStoredPlaceKinds', () => {
  it('writes the comma list and removes the old Gas key', () => {
    localStorage.setItem('wander.map.gas', 'on');
    setStoredPlaceKinds(['park', 'food']);
    expect(localStorage.getItem(PLACES_KINDS_KEY)).toBe('park,food');
    expect(localStorage.getItem('wander.map.gas')).toBeNull();
  });

  it('removes the key when empty and removes the old Gas key', () => {
    localStorage.setItem(PLACES_KINDS_KEY, 'fuel');
    localStorage.setItem('wander.map.gas', 'on');
    setStoredPlaceKinds([]);
    expect(localStorage.getItem(PLACES_KINDS_KEY)).toBeNull();
    expect(localStorage.getItem('wander.map.gas')).toBeNull();
  });
});

describe('toggleKind', () => {
  it('adds or removes a kind and keeps PLACE_KINDS order', () => {
    expect(toggleKind(['fuel'], 'food')).toEqual(['food', 'fuel']);
    expect(toggleKind(['food', 'fuel'], 'food')).toEqual(['fuel']);
  });
});

describe('placesRadiusForZoom', () => {
  it('returns the radius for each band', () => {
    expect(placesRadiusForZoom(16)).toBe(1000);
    expect(placesRadiusForZoom(17)).toBe(1000);
    expect(placesRadiusForZoom(15)).toBe(1500);
    expect(placesRadiusForZoom(15.9)).toBe(1500);
    expect(placesRadiusForZoom(14)).toBe(2500);
    expect(placesRadiusForZoom(14.2)).toBe(2500);
    expect(placesRadiusForZoom(13.9)).toBe(4000);
    expect(placesRadiusForZoom(10)).toBe(4000);
  });
});

describe('placesCentreKey', () => {
  it('rounds coordinates to 3 decimals and includes the radius', () => {
    expect(placesCentreKey(45.12344, -122.98765, 15)).toBe('45.123,-122.988,1500');
  });
});

describe('placesFeatureCollection', () => {
  it('builds point features with [lon, lat] order and kind colours', () => {
    const places: NearbyPlace[] = [
      { id: '1', name: 'Taco Spot', kind: 'food', type: 'fast_food', lat: 45.5, lon: -122.6, distance_m: 100 },
      { id: '2', name: 'Green Park', kind: 'park', type: 'park', lat: 45.6, lon: -122.7, distance_m: 200 },
    ];
    const collection = placesFeatureCollection(places);
    expect(collection.type).toBe('FeatureCollection');
    expect(collection.features).toHaveLength(2);
    expect(collection.features[0].geometry.coordinates).toEqual([-122.6, 45.5]);
    expect(collection.features[0].properties).toEqual({
      id: '1',
      name: 'Taco Spot',
      kind: 'food',
      color: '#ef4444',
    });
    expect(collection.features[1].properties!.color).toBe('#22c55e');
  });
});

describe('nearbyPlaceLayers', () => {
  it('uses the places source with no source-layer and minzoom 13', () => {
    const layers = nearbyPlaceLayers('light');
    expect(layers.map((layer) => layer.id)).toEqual([PLACES_DOT_LAYER, PLACES_LABEL_LAYER]);
    expect([...PLACES_LAYERS]).toEqual([PLACES_DOT_LAYER, PLACES_LABEL_LAYER]);
    for (const layer of layers) {
      expect('source-layer' in layer).toBe(false);
      if ('source' in layer) {
        expect(layer.source).toBe(PLACES_SOURCE);
      }
      expect(layer.minzoom).toBe(PLACES_MIN_ZOOM);
      expect(layer.minzoom).toBe(13);
    }
  });

  it('uses different label colours for light and dark schemes', () => {
    const light = nearbyPlaceLayers('light')[1];
    const dark = nearbyPlaceLayers('dark')[1];
    expect(light.type).toBe('symbol');
    expect(dark.type).toBe('symbol');
    if (light.type !== 'symbol' || dark.type !== 'symbol') return;
    expect(light.paint?.['text-color']).toBe('#1e293b');
    expect(dark.paint?.['text-color']).toBe('#e2e8f0');
    expect(light.paint?.['text-halo-color']).toBe('#ffffff');
    expect(dark.paint?.['text-halo-color']).toBe('#0b1118');
    expect(light.paint?.['text-color']).not.toBe(dark.paint?.['text-color']);
  });
});

describe('placeDetailLines', () => {
  it('formats a fast-food place with cuisine and address', () => {
    const place: NearbyPlace = {
      id: '1',
      name: 'Taco Spot',
      kind: 'food',
      type: 'fast_food',
      lat: 0,
      lon: 0,
      distance_m: 234,
      cuisine: 'mexican',
      address: '123 Main St',
    };
    expect(placeDetailLines(place)).toEqual(['Fast food, mexican', '123 Main St', '230 m away']);
  });

  it('formats a long distance as kilometres', () => {
    const place: NearbyPlace = {
      id: '2',
      name: 'Far Park',
      kind: 'park',
      type: 'park',
      lat: 0,
      lon: 0,
      distance_m: 1534,
    };
    expect(placeDetailLines(place)).toEqual(['Park', '1.5 km away']);
  });
});

describe('fuelPriceText', () => {
  it('formats regular price with diesel and source', () => {
    expect(fuelPriceText({ source: 'AAA', regular: 3.259, diesel: 3.899 })).toBe(
      'Regular about $3.26, diesel about $3.90 (AAA)',
    );
  });

  it('formats regular price without diesel or source', () => {
    expect(fuelPriceText({ source: '', regular: 3.2 })).toBe('Regular about $3.20');
  });

  it('returns null when regular is missing or not finite', () => {
    expect(fuelPriceText(undefined)).toBeNull();
    expect(fuelPriceText({ source: 'AAA', regular: Number.NaN })).toBeNull();
    expect(fuelPriceText({ source: 'AAA', regular: Infinity })).toBeNull();
  });
});

describe('drawNearbyPlaces and removeNearbyPlaces', () => {
  function makeFakeMap() {
    const sources = new Map<string, { setData: ReturnType<typeof vi.fn> }>();
    const layers = new Map<string, unknown>();
    const style = { layers: [{ id: 'road', type: 'line' }, { id: 'labels', type: 'symbol' }] };
    const map = {
      getSource: vi.fn((id: string) => sources.get(id)),
      addSource: vi.fn((id: string, source: { data: unknown }) => {
        sources.set(id, { setData: vi.fn() });
        return source;
      }),
      getLayer: vi.fn((id: string) => layers.get(id)),
      addLayer: vi.fn((layer: { id: string }, beforeId?: string) => {
        layers.set(layer.id, { ...layer, beforeId });
        return layer;
      }),
      removeLayer: vi.fn((id: string) => {
        layers.delete(id);
      }),
      removeSource: vi.fn((id: string) => {
        sources.delete(id);
      }),
      setPaintProperty: vi.fn(),
      getStyle: vi.fn(() => style),
    };
    return { map, sources, layers, style };
  }

  const sample: NearbyPlace[] = [
    { id: '1', name: 'Cafe', kind: 'food', type: 'cafe', lat: 1, lon: 2, distance_m: 100 },
  ];

  it('adds the source and both layers before the first symbol layer on first draw', () => {
    const { map } = makeFakeMap();
    drawNearbyPlaces(map as never, 'light', sample);

    expect(map.addSource).toHaveBeenCalledTimes(1);
    expect(map.addSource.mock.calls[0][0]).toBe(PLACES_SOURCE);
    expect(map.addLayer).toHaveBeenCalledTimes(2);
    expect(map.addLayer.mock.calls[0][0].id).toBe(PLACES_DOT_LAYER);
    expect(map.addLayer.mock.calls[0][1]).toBe('labels');
    expect(map.addLayer.mock.calls[1][0].id).toBe(PLACES_LABEL_LAYER);
    expect(map.addLayer.mock.calls[1][1]).toBe('labels');
  });

  it('updates data and refreshes label colours on second draw without adding layers', () => {
    const { map, sources } = makeFakeMap();
    drawNearbyPlaces(map as never, 'light', sample);
    drawNearbyPlaces(map as never, 'dark', sample);

    expect(map.addSource).toHaveBeenCalledTimes(1);
    expect(map.addLayer).toHaveBeenCalledTimes(2);
    const source = sources.get(PLACES_SOURCE);
    expect(source?.setData).toHaveBeenCalledTimes(1);
    expect(map.setPaintProperty).toHaveBeenCalledWith(PLACES_LABEL_LAYER, 'text-color', '#e2e8f0');
    expect(map.setPaintProperty).toHaveBeenCalledWith(PLACES_LABEL_LAYER, 'text-halo-color', '#0b1118');
  });

  it('removes both layers and the source', () => {
    const { map } = makeFakeMap();
    drawNearbyPlaces(map as never, 'light', sample);
    removeNearbyPlaces(map as never);

    expect(map.removeLayer.mock.calls.map((call) => call[0])).toEqual([
      PLACES_LABEL_LAYER,
      PLACES_DOT_LAYER,
    ]);
    expect(map.removeSource).toHaveBeenCalledWith(PLACES_SOURCE);
  });
});
