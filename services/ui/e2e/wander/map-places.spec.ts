import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

// Nearby places on Wander's family map: a kind toggle group, a price chip when
// Gas is on, and place markers drawn from the geo places endpoint at street zoom.
const FUEL_PRICES = {
  location: 'Phoenix, AZ',
  source: 'Phoenix-Mesa metro daily average',
  prices: { regular: 3.29, midgrade: 3.49, premium: 3.69, diesel: 3.89 },
};

const NEARBY = {
  available: true,
  places: [
    { id: 'N1', name: 'Corner Diner', kind: 'food', type: 'restaurant', cuisine: 'american', lat: 33.4484, lon: -112.074, distance_m: 120, address: '12 Main St' },
    { id: 'W2', name: 'Shade Park', kind: 'park', type: 'park', lat: 33.449, lon: -112.073, distance_m: 300 },
    { id: 'N3', name: 'Quick Fuel', kind: 'fuel', type: 'fuel', brand: 'Circle K', lat: 33.447, lon: -112.075, distance_m: 450 },
    { id: 'N4', name: 'Grocer', kind: 'shop', type: 'supermarket', lat: 33.4495, lon: -112.0755, distance_m: 600 },
  ],
  fuel_prices: { source: 'Phoenix-Mesa metro daily average', regular: 3.29, diesel: 3.89 },
};

// Shape of the MapLibre style the test reads to prove the place layers exist.
interface StyleLayerInfo {
  id: string;
  filter?: unknown;
  minzoom?: number;
  source?: string;
}
type ExposedMap = { getStyle: () => { layers?: StyleLayerInfo[] } };

async function mockApi(
  page: Page,
  opts: { fuelQueries: string[]; placeQueries: URLSearchParams[] },
) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('/api/users/me')) return route.fallback();
    if (url.pathname === '/api/geo/fuel-prices') {
      opts.fuelQueries.push(url.searchParams.get('location') ?? '');
      return route.fulfill({ json: FUEL_PRICES });
    }
    if (url.pathname === '/api/geo/places/nearby') {
      opts.placeQueries.push(new URLSearchParams(url.searchParams));
      return route.fulfill({ json: NEARBY });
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

test('place kind toggles are visible, off, and clear of the map controls', async ({ page }) => {
  const fuelQueries: string[] = [];
  const placeQueries: URLSearchParams[] = [];
  await mockApi(page, { fuelQueries, placeQueries });
  await seedAuth(page);
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  const group = map.getByRole('group', { name: 'Show places' });
  await expect(group).toBeVisible();
  await expect(group).toHaveAttribute('data-testid', 'place-kinds');

  const food = map.getByRole('button', { name: 'Food' });
  const parks = map.getByRole('button', { name: 'Parks' });
  const gas = map.getByRole('button', { name: 'Gas' });
  const shops = map.getByRole('button', { name: 'Shops' });

  for (const button of [food, parks, gas, shops]) {
    await expect(button).toBeVisible();
    await expect(button).toHaveAttribute('aria-pressed', 'false');
  }
  await expect(food).toHaveAttribute('data-testid', 'place-kind-food');
  await expect(parks).toHaveAttribute('data-testid', 'place-kind-park');
  await expect(gas).toHaveAttribute('data-testid', 'place-kind-fuel');
  await expect(shops).toHaveAttribute('data-testid', 'place-kind-shop');

  const searchBox = await map.getByRole('combobox', { name: 'Search places' }).boundingBox();
  const zoomBox = await page.locator('.maplibregl-ctrl-zoom-in').boundingBox();
  const legend = page.locator('.wander-map-legend');
  const legendBox = (await legend.count()) > 0 ? await legend.boundingBox() : null;
  const credit = page.locator('.maplibregl-ctrl-attrib');
  const creditBox = (await credit.count()) > 0 ? await credit.boundingBox() : null;
  for (const button of [food, parks, gas, shops]) {
    const box = await button.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
    expect(overlaps(box, searchBox)).toBe(false);
    expect(overlaps(box, zoomBox)).toBe(false);
    if (legendBox) expect(overlaps(box, legendBox)).toBe(false);
    if (creditBox) expect(overlaps(box, creditBox)).toBe(false);
  }
  expect(await overflowing(page)).toEqual([]);
});

test('Gas at city scale shows the area price without diesel and without nearby places', async ({ page }) => {
  const fuelQueries: string[] = [];
  const placeQueries: URLSearchParams[] = [];
  await mockApi(page, { fuelQueries, placeQueries });
  await seedAuth(page);
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  await map.getByRole('button', { name: 'Gas' }).click();

  // Six zoom steps take the view from 4 to a city-scale 10. Each click eases
  // for about 500 ms, so wait past that before the next one or the next click
  // interrupts the easing and the zoom never reaches 10.
  for (let i = 0; i < 6; i += 1) {
    await page.locator('.maplibregl-ctrl-zoom-in').click();
    await page.waitForTimeout(700);
  }

  const chip = map.getByTestId('gas-price-chip');
  await expect(chip).toBeVisible();
  await expect(chip).toContainText('Regular about $3.29');
  await expect(chip).toContainText('Phoenix-Mesa metro daily average');
  await expect(chip).not.toContainText('diesel');
  await expect(chip).not.toContainText('station');

  expect(fuelQueries.length).toBeGreaterThan(0);
  for (const query of fuelQueries) expect(query).toMatch(/^-?\d+\.\d{2},-?\d+\.\d{2}$/);
  expect(placeQueries).toHaveLength(0);
});

test('Food and Gas at street level draw nearby places and show diesel in the chip', async ({ page }, info) => {
  const fuelQueries: string[] = [];
  const placeQueries: URLSearchParams[] = [];
  await mockApi(page, { fuelQueries, placeQueries });
  await seedAuth(page);
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  await map.getByRole('button', { name: 'Food' }).click();
  await map.getByRole('button', { name: 'Gas' }).click();

  // Zoom in to 13+ to show nearby place markers.
  for (let i = 0; i < 9; i += 1) {
    await page.locator('.maplibregl-ctrl-zoom-in').click();
    await page.waitForTimeout(700);
  }

  await expect.poll(() => placeQueries.length).toBeGreaterThan(0);
  const last = placeQueries[placeQueries.length - 1];
  expect(last.get('kinds')).toBe('food,fuel');
  expect(last.get('limit')).toBe('60');

  const chip = map.getByTestId('gas-price-chip');
  await expect(chip).toContainText('diesel about $3.89');

  const layerInfo = await page.evaluate(() => {
    const mapRef = (window as unknown as { mapRef?: ExposedMap }).mapRef;
    if (!mapRef) return null;
    const layers = mapRef.getStyle().layers ?? [];
    const circle = layers.find((layer) => layer.id === 'nearby-place');
    const label = layers.find((layer) => layer.id === 'nearby-place-label');
    return {
      circleMinzoom: circle?.minzoom,
      labelMinzoom: label?.minzoom,
      circleSource: circle?.source,
      labelSource: label?.source,
    };
  });

  expect(layerInfo).not.toBeNull();
  expect(layerInfo!.circleMinzoom).toBe(13);
  expect(layerInfo!.labelMinzoom).toBe(13);
  expect(layerInfo!.circleSource).toBe('nearby-places');
  expect(layerInfo!.labelSource).toBe('nearby-places');

  await page.screenshot({ path: `../../.tmp/map-places-${info.project.name}.png` });
});

test('the place choice is stored and restored on reload', async ({ page }) => {
  const fuelQueries: string[] = [];
  const placeQueries: URLSearchParams[] = [];
  await mockApi(page, { fuelQueries, placeQueries });
  await seedAuth(page);
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  await map.getByRole('button', { name: 'Parks' }).click();
  await map.getByRole('button', { name: 'Shops' }).click();
  await expect(map.getByRole('button', { name: 'Parks' })).toHaveAttribute('aria-pressed', 'true');
  await expect(map.getByRole('button', { name: 'Shops' })).toHaveAttribute('aria-pressed', 'true');

  await page.reload();

  await expect(map.getByRole('button', { name: 'Parks' })).toHaveAttribute('aria-pressed', 'true');
  await expect(map.getByRole('button', { name: 'Shops' })).toHaveAttribute('aria-pressed', 'true');
  await expect(map.getByRole('button', { name: 'Food' })).toHaveAttribute('aria-pressed', 'false');
  await expect(map.getByRole('button', { name: 'Gas' })).toHaveAttribute('aria-pressed', 'false');
});

test('an old gas-only choice turns Gas on', async ({ page }) => {
  const fuelQueries: string[] = [];
  const placeQueries: URLSearchParams[] = [];
  await mockApi(page, { fuelQueries, placeQueries });
  await seedAuth(page);
  await page.addInitScript(() => {
    localStorage.setItem('wander.map.gas', 'on');
  });
  await page.goto('/wander');

  const map = page.getByTestId('live-family-map');
  await expect(map.getByRole('button', { name: 'Gas' })).toHaveAttribute('aria-pressed', 'true');
});
