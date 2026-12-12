import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

// Gas on Wander's family map: stations come from the household basemap, the
// chip is the area's average from the household geo service, and the toggle
// stays clear of the search box and the zoom buttons at every size.
const FUEL_PRICES = {
  location: 'Phoenix, AZ',
  source: 'Phoenix-Mesa metro daily average',
  prices: { regular: 3.29, midgrade: 3.49, premium: 3.69, diesel: 3.89 },
};

// Shape of the MapLibre style the test reads to prove the gas layers exist.
interface StyleLayerInfo {
  id: string;
  filter?: unknown;
  minzoom?: number;
}
type ExposedMap = { getStyle: () => { layers?: StyleLayerInfo[] } };

async function mockApi(page: Page, queries: string[]) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('/api/users/me')) return route.fallback();
    if (url.pathname === '/api/geo/fuel-prices') {
      queries.push(url.searchParams.get('location') ?? '');
      return route.fulfill({ json: FUEL_PRICES });
    }
    if (url.pathname === '/api/integrations/status') {
      return route.fulfill({ json: { homehub: { enabled: true }, home_assistant: { enabled: false } } });
    }
    if (url.pathname === '/api/geo/saved-places' || url.pathname === '/api/geo/visit-suggestions') {
      return route.fulfill({ json: [] });
    }
    return route.fulfill({ json: {} });
  });
}

async function overflowing(page: Page) {
  return page.evaluate(() => {
    const limit = window.innerWidth;
    return [...document.querySelectorAll<HTMLElement>('main *')]
      .filter((el) => !el.closest('.maplibregl-map'))
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.right > limit + 0.5;
      })
      .map((el) => `${el.tagName.toLowerCase()}[${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30)}]`);
  });
}

function overlaps(a: { x: number; y: number; width: number; height: number } | null, b: typeof a): boolean {
  if (!a || !b) return false;
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

test('the Gas toggle shows the area price, clear of the search box and zoom buttons', async ({ page }, info) => {
  const queries: string[] = [];
  await mockApi(page, queries);
  await seedAuth(page);
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  const gas = map.getByRole('button', { name: 'Gas' });
  await expect(gas).toBeVisible();
  await expect(gas).toHaveAttribute('aria-pressed', 'false');

  // The toggle never covers the search box or the zoom buttons, and the tap
  // target is at least 44 px high on a phone.
  const gasBox = await gas.boundingBox();
  const searchBox = await map.getByRole('combobox', { name: 'Search places' }).boundingBox();
  const zoomBox = await page.locator('.maplibregl-ctrl-zoom-in').boundingBox();
  expect(overlaps(gasBox, searchBox)).toBe(false);
  expect(overlaps(gasBox, zoomBox)).toBe(false);
  expect(gasBox?.height ?? 0).toBeGreaterThanOrEqual(44);
  expect(await overflowing(page)).toEqual([]);

  // Turned on at the continental view: no area price is fetched yet.
  await gas.click();
  await expect(gas).toHaveAttribute('aria-pressed', 'true');
  await expect(map.getByTestId('gas-price-chip')).toHaveCount(0);

  // Six zoom steps take the view from 4 to a city-scale 10. Each click eases
  // for about 500 ms, so wait past that before the next one or the next click
  // interrupts the easing and the zoom never reaches 10.
  for (let i = 0; i < 6; i += 1) {
    await page.locator('.maplibregl-ctrl-zoom-in').click();
    await page.waitForTimeout(700);
  }
  const chip = map.getByTestId('gas-price-chip');
  await expect(chip).toBeVisible();
  await expect(chip).toContainText('Regular about $3.29 here');
  await expect(chip).toContainText('Phoenix-Mesa metro daily average');
  // The price is the area's, never a particular station's.
  await expect(chip).not.toContainText('station');
  expect(queries.length).toBeGreaterThan(0);
  for (const query of queries) expect(query).toMatch(/^-?\d+\.\d{2},-?\d+\.\d{2}$/);
  expect(await overflowing(page)).toEqual([]);
  await page.screenshot({ path: `../../.tmp/map-gas-${info.project.name}.png` });

  // Zooming back out hides the area price again.
  await page.locator('.maplibregl-ctrl-zoom-out').click();
  await expect(chip).toHaveCount(0);

  // The choice sticks for the next visit.
  await page.reload();
  await expect(map.getByRole('button', { name: 'Gas' })).toHaveAttribute('aria-pressed', 'true');
});

test('with Gas on, stations are drawn from the basemap fuel points from zoom 13', async ({ page }, info) => {
  const queries: string[] = [];
  await mockApi(page, queries);
  await seedAuth(page);
  await page.goto('/wander');

  // Turn Gas on so station layers are drawn.
  const map = page.getByTestId('live-family-map');
  const gas = map.getByRole('button', { name: 'Gas' });
  await gas.click();
  await expect(gas).toHaveAttribute('aria-pressed', 'true');

  // Zoom in to 13+ to show station labels.
  for (let i = 0; i < 9; i += 1) {
    await page.locator('.maplibregl-ctrl-zoom-in').click();
    await page.waitForTimeout(700);
  }

  // The hermetic run has no tiles, so no station can be tapped here; check the
  // layers themselves: basemap poi points of class "fuel", from zoom 13.
  const layerInfo = await page.evaluate(() => {
    const map = (window as unknown as { mapRef?: ExposedMap }).mapRef;
    if (!map) return null;
    const layers = map.getStyle().layers ?? [];
    const gasRing = layers.find((layer) => layer.id === 'gas-station');
    const gasLabel = layers.find((layer) => layer.id === 'gas-station-label');
    return {
      gasRingExists: !!gasRing,
      gasLabelExists: !!gasLabel,
      gasRingFilter: gasRing?.filter,
      gasLabelFilter: gasLabel?.filter,
      gasRingMinzoom: gasRing?.minzoom,
      gasLabelMinzoom: gasLabel?.minzoom,
    };
  });

  expect(layerInfo).not.toBeNull();
  expect(layerInfo!.gasRingExists).toBe(true);
  expect(layerInfo!.gasLabelExists).toBe(true);
  expect(layerInfo!.gasRingFilter).toEqual(['==', ['get', 'class'], 'fuel']);
  expect(layerInfo!.gasLabelFilter).toEqual(['==', ['get', 'class'], 'fuel']);
  expect(layerInfo!.gasRingMinzoom).toBe(13);
  expect(layerInfo!.gasLabelMinzoom).toBe(13);

  await page.screenshot({ path: `../../.tmp/map-gas-layers-${info.project.name}.png` });
});
