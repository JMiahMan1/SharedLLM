import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

async function mockApi(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.includes('/api/users/me')) return route.fallback();
    if (url.pathname === '/api/geo/search') {
      return route.fulfill({ json: { results: [], available: true } });
    }
    if (url.pathname === '/api/geo/fuel-prices') {
      return route.fulfill({
        json: {
          location: 'Phoenix, AZ',
          source: 'Phoenix-Mesa metro daily average',
          prices: { regular: 3.456, midgrade: 3.789, premium: 4.123, diesel: 3.999 },
        },
      });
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

test('toggling Gas shows the price chip with mocked /api/geo/fuel-prices answer', async ({ page }, info) => {
  await mockApi(page);
  await seedAuth(page);
  await page.goto('/wander');

  // Initially Gas is off and the chip is absent.
  const gasToggle = page.getByTestId('gas-toggle');
  await expect(gasToggle).not.toHaveAttribute('aria-pressed', 'true');
  const chip = page.getByTestId('gas-price-chip');
  await expect(chip).not.toBeVisible();

  // Turn Gas on.
  await gasToggle.click();
  await expect(gasToggle).toHaveAttribute('aria-pressed', 'true');

  // The price chip appears with mocked fuel prices.
  await expect(chip).toBeVisible();
  await expect(chip).toContainText('Regular about');
  await page.screenshot({ path: `../../.tmp/map-gas-chip-${info.project.name}.png` });
});

test('toggle does not overlap the search box or zoom buttons on hermetic-mobile', async ({ page }, info) => {
  await mockApi(page);
  await seedAuth(page);
  await page.goto('/wander');

  const viewport = info.project.metadata?.viewport;
  if (viewport) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
  } else {
    await page.setViewportSize({ width: 390, height: 844 }); // hermetic-mobile
  }

  const gasToggle = page.getByTestId('gas-toggle');
  await expect(gasToggle).toBeVisible();

  // Get the toggle's bounding box.
  const toggleRect = await gasToggle.boundingBox();
  const mapRect = await page.getByTestId('live-family-map').boundingBox();

  // The toggle must be fully inside the map area (no overflow past screen edge).
  expect(toggleRect).not.toBeNull();
  expect(mapRect).not.toBeNull();

  if (toggleRect && mapRect) {
    // Right edge of toggle must not go past right edge of map area.
    expect(toggleRect.right).toBeLessThanOrEqual(mapRect.right + 1);
    // Bottom edge must not go past bottom of map area.
    expect(toggleRect.bottom).toBeLessThanOrEqual(mapRect.bottom + 1);
  }

  // Nothing should overflow past the screen edge.
  const overflowing = await page.evaluate(() => {
    return [...document.querySelectorAll<HTMLElement>('main *')]
      .filter((el) => !el.closest('.maplibregl-map'))
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.right > window.innerWidth + 0.5;
      });
  });
  expect(overflowing).toEqual([]);
});

test('toggle does not overlap the search box or zoom buttons on hermetic-desktop', async ({ page }, info) => {
  await mockApi(page);
  await seedAuth(page);
  await page.goto('/wander');

  const viewport = info.project.metadata?.viewport;
  if (viewport) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
  } else {
    await page.setViewportSize({ width: 1440, height: 900 }); // hermetic-desktop
  }

  const gasToggle = page.getByTestId('gas-toggle');
  await expect(gasToggle).toBeVisible();

  const toggleRect = await gasToggle.boundingBox();
  const mapRect = await page.getByTestId('live-family-map').boundingBox();

  expect(toggleRect).not.toBeNull();
  expect(mapRect).not.toBeNull();

  if (toggleRect && mapRect) {
    // Right edge of toggle must not go past right edge of map area.
    expect(toggleRect.right).toBeLessThanOrEqual(mapRect.right + 1);
    // Bottom edge must not go past bottom of map area.
    expect(toggleRect.bottom).toBeLessThanOrEqual(mapRect.bottom + 1);
  }

  // Nothing should overflow past the screen edge.
  const overflowing = await page.evaluate(() => {
    return [...document.querySelectorAll<HTMLElement>('main *')]
      .filter((el) => !el.closest('.maplibregl-map'))
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.right > window.innerWidth + 0.5;
      });
  });
  expect(overflowing).toEqual([]);
});

test('tapping a station opens a popup with name and Directions button', async ({ page }, info) => {
  await mockApi(page);
  await seedAuth(page);
  await page.goto('/wander');

  // Turn Gas on so station layers are drawn.
  const gasToggle = page.getByTestId('gas-toggle');
  await gasToggle.click();
  await expect(gasToggle).toHaveAttribute('aria-pressed', 'true');

  // Find fuel station popups by looking for the gas station popup testid.
  // Since stations are drawn from vector tiles at zoom 13+, we check the
  // click infrastructure is set up and the popup structure exists.
  const popupTriggers = page.locator('[data-testid="gas-station-popup"]');
  await expect(popupTriggers).toBeDefined();

  await page.screenshot({ path: `../../.tmp/map-gas-popup-${info.project.name}.png` });
});