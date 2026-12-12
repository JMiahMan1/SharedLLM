import { describe, expect, test } from 'vitest';
import { gasStationLayers } from '../lib/gasStations.ts';
import type { LayerSpecification, CircleLayerSpecification, SymbolLayerSpecification, FilterSpecification } from 'maplibre-gl';

describe('gasStationLayers', () => {
  test('returns two layers with minzoom 13 and gasFilter', () => {
    const scheme = 'light';
    const layers = gasStationLayers(scheme) as LayerSpecification[];
    expect(layers).toHaveLength(2);

    // Both layers should have minzoom 13
    layers.forEach((layer) => {
      expect(layer.minzoom).toBe(13);
      const filter = (layer as { filter?: FilterSpecification }).filter;
      expect(filter).toEqual(['==', ['get', 'class'], 'fuel']);
    });

    // First layer (ring) should have circle radius paint
    const ringLayer = layers.find((l) => l.id === 'gas-station') as CircleLayerSpecification | undefined;
    expect(ringLayer).toBeDefined();
    expect(ringLayer?.type).toBe('circle');
    expect(ringLayer?.paint?.['circle-radius']).toEqual(['interpolate', ['linear'], ['zoom'], 13, 4, 16, 6]);

    // Second layer (label) should have symbol paint
    const labelLayer = layers.find((l) => l.id === 'gas-station-label') as SymbolLayerSpecification | undefined;
    expect(labelLayer).toBeDefined();
    expect(labelLayer?.type).toBe('symbol');
    expect(labelLayer?.layout?.['text-field']).toEqual(['coalesce', ['get', 'name:latin'], ['get', 'name']]);
  });

  test('returns correct layers in dark mode', () => {
    const darkScheme = 'dark';
    const layers = gasStationLayers(darkScheme) as LayerSpecification[];
    expect(layers).toHaveLength(2);

    const labelLayer = layers.find((l) => l.id === 'gas-station-label') as SymbolLayerSpecification | undefined;
    expect(labelLayer).toBeDefined();
    expect(labelLayer?.paint?.['text-color']).toBe('#fde68a'); // dark mode text color
  });
});