import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('./serverUrl', () => ({
  getServerOrigin: () => 'https://jarvis.example.com/',
}));

import { tileArchiveUrl, createVectorSource } from './vectorMap';

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('tileArchiveUrl', () => {
  it('reads the archive from the configured server, not the page origin', () => {
    // In the Android app the page is served from https://localhost while the
    // archive lives on the Jarvis server; using window.location made every
    // map request localhost/tiles and show a black canvas.
    expect(tileArchiveUrl()).toBe('https://jarvis.example.com/map-tiles/north-america-latest/{z}/{x}/{y}');
  });

  it('still honours an explicit override', () => {
    vi.stubEnv('VITE_MAP_TILES_URL', ' https://tiles.example.com/na.pmtiles ');
    expect(tileArchiveUrl()).toBe('https://tiles.example.com/na.pmtiles');
  });
});

describe('createVectorSource', () => {
  it('builds a vector source pointing at the Martin XYZ endpoint', () => {
    const source = createVectorSource();
    expect(source.type).toBe('vector');
    expect(source.tiles).toEqual(['https://jarvis.example.com/map-tiles/north-america-latest/{z}/{x}/{y}']);
    expect(source.minzoom).toBe(0);
    expect(source.maxzoom).toBe(14);
    expect(source.attribution).toBe('\u00a9 OpenStreetMap contributors \u00b7 OpenMapTiles schema');
  });
});