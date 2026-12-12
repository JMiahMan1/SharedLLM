import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

// The search box over Wander's family map: it fits every screen, finds a
// place, and drops a pin with "Save as place" that opens the Places form.
const CAFE = {
  name: 'Starbucks',
  address: '680 South Mill Avenue, Tempe, AZ',
  lat: 33.4255,
  lon: -111.94,
  kind: 'place',
  bbox: null,
};

async function mockApi(page: Page, searches: string[]) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('/api/users/me')) return route.fallback();
    if (url.pathname === '/api/geo/search') {
      searches.push(url.searchParams.get('q') ?? '');
      return route.fulfill({ json: { results: [CAFE], available: true } });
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

test('search the family map, see the pin and save it as a place', async ({ page }, info) => {
  const searches: string[] = [];
  await mockApi(page, searches);
  await seedAuth(page);
  await page.goto('/wander');
  const box = page.getByTestId('live-family-map').getByRole('combobox', { name: 'Search places' });
  await expect(box).toBeVisible();

  // The box sits inside the map, clear of the zoom buttons, and nothing overflows.
  const map = await page.getByTestId('live-family-map').boundingBox();
  const field = await box.boundingBox();
  const zoom = await page.locator('.maplibregl-ctrl-zoom-in').boundingBox();
  expect(field && map && field.x >= map.x && field.x + field.width <= map.x + map.width + 1).toBeTruthy();
  if (zoom && field) expect(field.x).toBeGreaterThanOrEqual(zoom.x + zoom.width);
  expect(await overflowing(page)).toEqual([]);

  await box.fill('Starbucks');
  await page.getByRole('option', { name: /Starbucks/ }).click();
  expect(searches).toEqual(['Starbucks']);
  await expect(page.getByTestId('search-pin')).toBeVisible();
  const popup = page.getByTestId('search-pin-popup');
  await expect(popup).toContainText('680 South Mill Avenue');
  await page.screenshot({ path: `../../.tmp/map-search-${info.project.name}.png` });

  await popup.getByRole('button', { name: 'Save as place' }).click();
  const form = page.getByTestId('place-form');
  await expect(form).toBeVisible();
  await expect(form.getByLabel('Place name')).toHaveValue('Starbucks');
  await expect(form.getByLabel('Latitude')).toHaveValue('33.42550');
});
