import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';

// Meet in the middle on a phone: open it from a person card, pick a place,
// hand off to directions, then reopen it from the family list and close it
// with Back.

const ROUTE = {
  duration_s: 900,
  distance_m: 12000,
  summary: 'Test route',
  geometry: [
    [-104.9903, 39.7392],
    [-104.9998, 39.7484],
  ],
  turns: 1,
  highway_m: 0,
  label: 'fastest',
  steps: [
    { text: 'Head north', distance_m: 12000, duration_s: 900, type: 'depart', modifier: '', location: [-104.9903, 39.7392] },
  ],
};

async function mockDirectionsRoute(page: Page) {
  await page.route((url: URL) => url.pathname === '/api/geo/route', (route) =>
    route.fulfill({ json: { mode: 'driving', routes: [ROUTE] } }));
}

test('meet in the middle from a person card and from the family list', async ({ page, context }, info) => {
  test.skip((info.project.use.viewport?.width ?? 1000) > 500, 'phone layout only');
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: 39.7392, longitude: -104.9903 });
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await mockDirectionsRoute(page);
  await page.goto('/wander');

  // Open Jordan's card, then meet with them.
  await page.getByTestId('member-row-jordan').click();
  await page.getByTestId('person-card-meet').click();
  const panel = page.getByTestId('meetup-panel');
  await expect(panel).toBeVisible();
  await expect(page.getByTestId('wander-sheet')).toHaveAttribute('data-snap', 'half');
  // You and Jordan are pre-picked; the places render with per-person times.
  await expect(panel.getByTestId('meetup-place-0')).toContainText('Home');
  await expect(panel.getByTestId('meetup-place-1')).toContainText('Riverside Elementary');
  await expect(panel.getByText(/Everyone there in about/).first()).toBeVisible();
  await expect(panel.getByText('Fairest')).toBeVisible();
  // Each place is a numbered pin on the map, not hidden under the place's own icon.
  const pins = page.getByTestId('meetup-pin');
  await expect(pins).toHaveCount(2);
  // Let the map finish framing the pins.
  await page.waitForTimeout(1200);
  for (const i of [0, 1]) {
    const pin = pins.nth(i);
    const box = await pin.boundingBox();
    expect(box).not.toBeNull();
    const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.getAttribute('data-testid'), { x: box!.x + box!.width / 2, y: box!.y + box!.height / 2 });
    expect(hit).toBe('meetup-pin');
  }
  // Raising the sheet resized the map; its credit stays folded off the legend.
  await expect(page.locator('.maplibregl-compact-show')).toHaveCount(0);
  await page.screenshot({ path: '../../.tmp/wander-meetup-mobile.png' });

  // Tapping a pin picks its row; pick the second place, then hand off to directions.
  await pins.nth(1).click();
  await expect(page.getByTestId('meetup-place-1')).toHaveAttribute('aria-pressed', 'true');
  await page.getByTestId('meetup-directions').click();
  await expect(page.getByTestId('directions-panel')).toBeVisible();
  await expect(page.getByTestId('meetup-panel')).toHaveCount(0);

  // Back returns to the family list, not to a stale sheet.
  await page.goBack();
  await expect(page.getByTestId('wander-sheet-family')).toBeVisible();

  // Reopen from the family list: only You is pre-selected.
  await page.getByTestId('meetup-open-family').click();
  await expect(page.getByTestId('meetup-panel')).toBeVisible();
  await expect(panel.getByText('Pick at least 2 people')).toBeVisible();
  await page.getByTestId('meetup-chip-jordan').click();
  await expect(panel.getByTestId('meetup-place-0')).toContainText('Home');

  // Back closes meetup, back to the family list.
  await page.goBack();
  await expect(page.getByTestId('meetup-panel')).toHaveCount(0);
  await expect(page.getByTestId('wander-sheet-family')).toBeVisible();
});
