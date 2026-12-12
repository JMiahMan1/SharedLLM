import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

// Wander's map must actually draw: roads, water and labels from the real tile
// server, fetched cross-origin as the phone app does. See
// playwright.map-live.config.ts for why this exists.
const TEMPE = { name: 'Tempe Town Lake', address: 'Tempe, AZ', lat: 33.4318, lon: -111.9381, kind: 'water', bbox: null };

async function mockApi(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('/api/users/me')) return route.fallback();
    if (url.pathname === '/api/geo/search') return route.fulfill({ json: { results: [TEMPE], available: true } });
    if (url.pathname === '/api/geo/saved-places' || url.pathname === '/api/geo/visit-suggestions') return route.fulfill({ json: [] });
    return route.fulfill({ json: {} });
  });
}

/** Share of sampled pixels that differ from the most common colour, and how many colours there are. */
async function mapPaint(page: Page): Promise<{ varied: number; colours: number }> {
  const shot = await page.getByTestId('live-family-map').locator('.maplibregl-canvas').screenshot();
  return page.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.width;
    canvas.height = img.height;
    const ctx = canvas.getContext('2d')!;
    ctx.drawImage(img, 0, 0);
    const { data } = ctx.getImageData(0, 0, img.width, img.height);
    const counts = new Map<number, number>();
    let samples = 0;
    for (let i = 0; i < data.length; i += 4 * 7) {
      // Coarse buckets, so anti-aliasing does not count as detail.
      const key = ((data[i] >> 4) << 8) | ((data[i + 1] >> 4) << 4) | (data[i + 2] >> 4);
      counts.set(key, (counts.get(key) ?? 0) + 1);
      samples += 1;
    }
    const top = Math.max(...counts.values());
    return { varied: 1 - top / samples, colours: counts.size };
  }, shot.toString('base64'));
}

test('the family map draws real roads and labels from the tile server', async ({ page }, info) => {
  const tileFailures: string[] = [];
  const tileLoads: number[] = [];
  page.on('requestfailed', (r) => {
    // ERR_ABORTED is MapLibre cancelling tiles it no longer needs as the map moves.
    const why = r.failure()?.errorText ?? '';
    if (r.url().includes('/map-tiles/') && !why.includes('ERR_ABORTED')) tileFailures.push(`${r.url()} ${why}`);
  });
  page.on('response', (r) => {
    if (r.url().includes('/map-tiles/')) tileLoads.push(r.status());
  });
  const corsErrors: string[] = [];
  page.on('console', (m) => {
    if (m.type() === 'error' && /CORS|Access-Control/i.test(m.text())) corsErrors.push(m.text());
  });

  await mockApi(page);
  await seedAuth(page);
  await page.goto('/wander');
  const map = page.getByTestId('live-family-map');
  await expect(map.locator('.maplibregl-canvas')).toBeVisible();

  // Fly to a city: streets, water and labels all draw there.
  await map.getByRole('combobox', { name: 'Search places' }).fill('Tempe Town Lake');
  await page.getByRole('option', { name: /Tempe Town Lake/ }).click();

  // Tiles arrive and the map has detail, not one flat colour.
  await expect.poll(() => tileLoads.filter((s) => s === 200).length, { timeout: 30_000 }).toBeGreaterThan(3);
  await expect
    .poll(async () => (await mapPaint(page)).varied, { timeout: 30_000, message: 'the map is one flat colour: tiles did not draw' })
    .toBeGreaterThan(0.08);
  const paint = await mapPaint(page);
  await page.screenshot({ path: `../../.tmp/map-live-${info.project.name}.png` });

  expect(corsErrors, 'the browser refused tiles or fonts (CORS)').toEqual([]);
  expect(tileFailures, 'tile or font requests failed').toEqual([]);
  expect(paint.colours, 'too few colours for a street map').toBeGreaterThan(6);
});
