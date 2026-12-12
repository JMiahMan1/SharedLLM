import { beforeEach, describe, expect, it } from 'vitest';
import {
  GAS_LABEL_LAYER,
  GAS_PRICE_MIN_ZOOM,
  GAS_RING_LAYER,
  GAS_SOURCE_LAYER,
  GAS_STATION_MIN_ZOOM,
  GAS_TOGGLE_KEY,
  gasCentreKey,
  gasFilter,
  gasPriceChipText,
  gasStationLayers,
  gasStationName,
  gasToggleStored,
  setGasToggleStored,
} from './gasStations';

beforeEach(() => localStorage.clear());

describe('gasStationLayers', () => {
  it('draws only fuel points from the basemap poi layer, from zoom 13', () => {
    const layers = gasStationLayers('light');
    expect(layers.map((layer) => layer.id)).toEqual([GAS_RING_LAYER, GAS_LABEL_LAYER]);
    for (const layer of layers) {
      // Only point layers read the basemap's poi source; a background layer
      // would be a bug, so skip it rather than reading properties off it.
      if (layer.type !== 'circle' && layer.type !== 'symbol') continue;
      expect(layer['source-layer']).toBe(GAS_SOURCE_LAYER);
      expect(layer.minzoom).toBe(GAS_STATION_MIN_ZOOM);
      expect(layer.filter).toEqual(['==', ['get', 'class'], 'fuel']);
    }
  });

  it('puts the station name under the ring', () => {
    const label = gasStationLayers('light')[1];
    expect(label.type).toBe('symbol');
    if (label.type !== 'symbol') return;
    expect(label.layout?.['text-field']).toEqual(['coalesce', ['get', 'name:latin'], ['get', 'name']]);
  });

  it('uses a readable label colour on both schemes', () => {
    const light = gasStationLayers('light')[1];
    const dark = gasStationLayers('dark')[1];
    if (light.type !== 'symbol' || dark.type !== 'symbol') return;
    expect(light.paint?.['text-color']).toBe('#92400e');
    expect(dark.paint?.['text-color']).toBe('#fde68a');
  });
});

describe('gasFilter', () => {
  it('matches the OMT class for petrol stations', () => {
    expect(gasFilter()).toEqual(['==', ['get', 'class'], 'fuel']);
  });
});

describe('gasCentreKey', () => {
  it('rounds to about a kilometre so the same corner reuses the answer', () => {
    expect(gasCentreKey(33.42551, -111.94012)).toBe('33.43,-111.94');
    expect(gasCentreKey(33.43, -111.94)).toBe('33.43,-111.94');
  });
});

describe('gasPriceChipText', () => {
  it('says the price is the area average and names the area', () => {
    expect(
      gasPriceChipText({ source: 'Phoenix-Mesa metro daily average', prices: { regular: 3.291 } }),
    ).toBe('Regular about $3.29 here (Phoenix-Mesa metro daily average)');
  });

  it('still reads clearly without a source label', () => {
    expect(gasPriceChipText({ source: '  ', prices: { regular: 3.5 } })).toBe('Regular about $3.50 here');
  });

  it('shows nothing when the lookup had no regular price', () => {
    expect(gasPriceChipText(undefined)).toBeNull();
    expect(gasPriceChipText({ prices: { regular: null } })).toBeNull();
  });
});

describe('gasStationName', () => {
  it('prefers the latin name and falls back to the plain one', () => {
    expect(gasStationName({ 'name:latin': 'Chevron', name: 'Other' })).toBe('Chevron');
    expect(gasStationName({ name: ' Shell ' })).toBe('Shell');
  });

  it('never shows an empty popup title', () => {
    expect(gasStationName({})).toBe('Gas station');
    expect(gasStationName(null)).toBe('Gas station');
  });
});

describe('gas toggle storage', () => {
  it('starts off and remembers the choice', () => {
    expect(gasToggleStored()).toBe(false);
    setGasToggleStored(true);
    expect(gasToggleStored()).toBe(true);
    expect(localStorage.getItem(GAS_TOGGLE_KEY)).toBe('on');
    setGasToggleStored(false);
    expect(gasToggleStored()).toBe(false);
    expect(localStorage.getItem(GAS_TOGGLE_KEY)).toBeNull();
  });
});

describe('price zoom threshold', () => {
  it('waits for a city-scale view before naming an area price', () => {
    expect(GAS_PRICE_MIN_ZOOM).toBe(10);
  });
});
