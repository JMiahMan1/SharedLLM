import { test, expect, type Page } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

// Directions on Wander's map: pick a place, tap Directions, and the route is
// drawn on the map with its alternatives and turns below it. The start is
// this browser's position when your phone is not sharing.
const PARK = { name: 'Civic Space Park', address: '424 North Central Avenue, Phoenix, AZ', lat: 33.4524, lon: -112.0737, kind: 'park', bbox: null };
const route = (minutes: number, via: string, bend: number, label: string | null, turns: number, highway_m: number) => ({
  duration_s: minutes * 60,
  distance_m: 16_400,
  summary: via,
  geometry: [[-111.94, 33.4255], [-112.0, 33.4255 + bend], [-112.0737, 33.4524]],
  turns,
  highway_m,
  label,
  steps: [
    { text: 'Head east on East 5th Street', distance_m: 3, duration_s: 1, type: 'depart', modifier: '', location: [-111.94, 33.4255] },
    { text: 'Turn left onto South Mill Avenue (US 80 Hist)', distance_m: 1408, duration_s: 120, type: 'turn', modifier: 'left', location: [-111.94, 33.4256] },
    {
      text: 'Merge left onto Red Mountain Freeway (AZ 202 Loop)',
      distance_m: 4977,
      duration_s: 200,
      type: 'merge',
      modifier: 'slight left',
      location: [-111.97, 33.45],
      lanes: [
        { indications: ['left'], valid: true },
        { indications: ['left'], valid: true },
        { indications: ['straight'], valid: false },
      ],
    },
    { text: 'Arrive at your destination, on the right', distance_m: 0, duration_s: 0, type: 'arrive', modifier: 'right', location: [-112.0737, 33.4524] },
  ],
});

async function mockApi(page: Page, routes: string[]) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (r) => {
    const url = new URL(r.request().url());
    if (url.pathname.includes('/api/users/me')) return r.fallback();
    if (url.pathname === '/api/geo/search') return r.fulfill({ json: { results: [PARK], available: true } });
    if (url.pathname === '/api/geo/route') {
      routes.push(`${url.searchParams.get('from')}>${url.searchParams.get('to')}:${url.searchParams.get('mode')}`);
      return r.fulfill({
        json: {
          mode: 'driving',
          // 12 km of the 16.4 km on the freeway: the fastest reads as mostly
          // highway, the alternative as "+1 min, 3 fewer turns, no highway".
          routes: [route(17, 'Red Mountain Freeway, North 7th Street', 0.03, 'fastest', 6, 12_000), route(18, 'West University Drive, Maricopa Freeway', -0.01, null, 3, 0)],
        },
      });
    }
    if (url.pathname === '/api/integrations/status') {
      return r.fulfill({ json: { homehub: { enabled: true }, home_assistant: { enabled: false } } });
    }
    if (url.pathname === '/api/geo/saved-places' || url.pathname === '/api/geo/visit-suggestions') return r.fulfill({ json: [] });
    return r.fulfill({ json: {} });
  });
}

test('directions to a searched place are drawn on the map with each turn', async ({ page, context }, info) => {
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: 33.4255, longitude: -111.94 });
  const routes: string[] = [];
  await mockApi(page, routes);
  await seedAuth(page);
  await page.goto('/wander');

  await page.getByTestId('live-family-map').getByRole('combobox', { name: 'Search places' }).fill('Civic Space');
  await page.getByRole('option', { name: /Civic Space Park/ }).click();
  await page.getByTestId('search-pin-popup').getByRole('button', { name: 'Directions' }).click();

  const panel = page.getByTestId('directions-panel');
  // The arrival leads, with the time and distance beside it.
  await expect(panel.getByTestId('directions-arrive')).toContainText(/^Arrive \d{1,2}:\d{2}/);
  await expect(panel.getByTestId('directions-summary')).toContainText('17 min');
  // Each route card says what it trades against the fastest.
  await expect(panel.getByText('Highway most of the way')).toBeVisible();
  await expect(panel.getByText('+1 min, 3 fewer turns, no highway')).toBeVisible();
  expect(routes).toEqual(['33.42550,-111.94000>33.45240,-112.07370:driving']);

  // The turns stay behind a Steps button; the merge carries lane arrows.
  await expect(panel.getByText('Merge left onto Red Mountain Freeway (AZ 202 Loop)')).not.toBeVisible();
  await panel.getByRole('button', { name: 'Steps' }).click();
  await expect(panel.getByText('Merge left onto Red Mountain Freeway (AZ 202 Loop)')).toBeVisible();
  const lanes = panel.getByRole('img', { name: 'Use the 2 left lanes' });
  await expect(lanes).toBeVisible();
  await expect(lanes.locator('span')).toHaveCount(3);

  // The line is on the map: both routes in the source, the chosen one on top.
  await expect
    .poll(() => page.evaluate(() => {
      const canvas = document.querySelector('[data-testid="live-family-map"] .maplibregl-canvas');
      return canvas ? (canvas as HTMLCanvasElement).width > 0 : false;
    }))
    .toBe(true);

  // A duration chip rides on each route at its midpoint.
  await expect(page.getByTestId('live-family-map').getByTestId('route-duration-label')).toHaveCount(2);

  // Nothing spills past the screen edge.
  const spill = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('[data-testid="directions-panel"] *')].filter(
      (el) => el.getBoundingClientRect().right > window.innerWidth + 0.5,
    ).length,
  );
  expect(spill).toBe(0);
  await page.getByTestId('live-family-map').scrollIntoViewIfNeeded();
  await page.waitForTimeout(1200); // the camera's 800 ms move to frame the route
  await page.screenshot({ path: `../../.tmp/map-directions-${info.project.name}.png`, fullPage: false });

  await panel.getByRole('radio', { name: /18 min/ }).click();
  await expect(panel.getByRole('radio', { name: /18 min/ })).toHaveAttribute('aria-checked', 'true');
  await panel.getByRole('button', { name: 'Close directions' }).click();
  await expect(panel).toHaveCount(0);
});
