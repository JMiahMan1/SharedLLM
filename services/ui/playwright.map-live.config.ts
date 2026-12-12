import { defineConfig, devices } from '@playwright/test';

/**
 * The live map check: Wander's map drawn with REAL tiles and label fonts from a
 * Jarvis server, on phone screens, with the page and the tiles on different
 * origins exactly as in the Android app (pages from https://localhost, tiles
 * from the server). The hermetic tests mock tiles away, so a map that renders
 * black on phones (a CORS or tile server fault) passed them; this one fails.
 *
 *   npm run test:map-live                         # against jarvis.sumemail.com
 *   MAP_TILES_ORIGIN=https://other.example npm run test:map-live
 *
 * Only tiles and fonts are fetched from the server; the API is mocked, so no
 * account is used and nothing is written.
 */
const PORT = process.env.MAP_LIVE_PORT || '5183';
const BASE_URL = `http://localhost:${PORT}`;
const MAP_TILES_ORIGIN = process.env.MAP_TILES_ORIGIN || 'https://jarvis.sumemail.com';

export default defineConfig({
  testDir: './e2e/map-live',
  timeout: 60_000,
  retries: 0,
  reporter: [['list']],
  webServer: {
    command: `npx vite --port ${PORT} --strictPort`,
    url: BASE_URL,
    reuseExistingServer: false,
    env: { VITE_MAP_TILES_ORIGIN: MAP_TILES_ORIGIN },
  },
  use: { baseURL: BASE_URL, screenshot: 'only-on-failure' },
  projects: [
    { name: 'map-live-android', use: { ...devices['Pixel 7'] } },
    { name: 'map-live-small-phone', use: { ...devices['Pixel 5'], viewport: { width: 360, height: 740 } } },
    // iPhone screen and touch in Chromium: WebKit is not installed everywhere.
    { name: 'map-live-iphone', use: { ...devices['iPhone 14'], browserName: 'chromium' } },
    { name: 'map-live-desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
  ],
});
