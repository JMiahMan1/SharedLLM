import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';

// Turn-by-turn navigation on a phone: follow a route, watch the instruction
// change as position moves, re-route when the device goes off course, and
// return to the directions sheet when navigation ends.
const PARK = { name: 'Civic Space Park', address: '424 North Central Avenue, Phoenix, AZ', lat: 33.4524, lon: -112.0737, kind: 'park', bbox: null };

const route = {
  duration_s: 600,
  distance_m: 1600,
  summary: 'Test route',
  geometry: [[-111.9400, 33.4255], [-111.9500, 33.4255], [-111.9600, 33.4255], [-112.0737, 33.4524]],
  turns: 2,
  highway_m: 0,
  label: 'fastest',
  steps: [
    { text: 'Head west on East 5th Street', distance_m: 800, duration_s: 300, type: 'depart', modifier: '', location: [-111.9400, 33.4255] },
    { text: 'Turn right onto North Central Avenue', distance_m: 700, duration_s: 260, type: 'turn', modifier: 'right', location: [-111.9600, 33.4255] },
    { text: 'Arrive at Civic Space Park', distance_m: 100, duration_s: 40, type: 'arrive', modifier: '', location: [-112.0737, 33.4524] },
  ],
};

const reroute = {
  ...route,
  summary: 'Reroute',
  geometry: [[-111.9600, 33.4273], [-111.9600, 33.4300], [-112.0737, 33.4524]],
  steps: [
    { text: 'Head north on North Mill Avenue', distance_m: 300, duration_s: 120, type: 'depart', modifier: '', location: [-111.9600, 33.4273] },
    { text: 'Turn left onto West University Drive', distance_m: 1200, duration_s: 440, type: 'turn', modifier: 'left', location: [-111.9600, 33.4300] },
    { text: 'Arrive at Civic Space Park', distance_m: 100, duration_s: 40, type: 'arrive', modifier: '', location: [-112.0737, 33.4524] },
  ],
};

async function mockDirections(page: Page, routeCalls: string[]) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (r) => {
    const url = new URL(r.request().url());
    if (url.pathname.includes('/api/users/me')) return r.fallback();
    if (url.pathname === '/api/geo/search') return r.fulfill({ json: { results: [PARK], available: true } });
    if (url.pathname === '/api/geo/route') {
      routeCalls.push(`${url.searchParams.get('from')}>${url.searchParams.get('to')}:${url.searchParams.get('mode')}`);
      const answer = routeCalls.length > 1 ? reroute : route;
      return new Promise((resolve) => {
        setTimeout(() => resolve(r.fulfill({ json: { mode: 'driving', routes: [answer] } })), routeCalls.length > 1 ? 400 : 0);
      });
    }
    if (url.pathname === '/api/integrations/status') {
      return r.fulfill({ json: { homehub: { enabled: true }, home_assistant: { enabled: false } } });
    }
    if (url.pathname === '/api/geo/saved-places' || url.pathname === '/api/geo/visit-suggestions') return r.fulfill({ json: [] });
    return r.fallback();
  });
}

test('phone navigation follows the route and reroutes when off course', async ({ page, context }, info) => {
  test.skip((info.project.use.viewport?.width ?? 1000) > 500, 'phone layout only');
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation({ latitude: 33.4255, longitude: -111.9400 });
  const routeCalls: string[] = [];

  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await mockDirections(page, routeCalls);
  await page.goto('/wander');

  // Pick a destination and open directions from the current phone position.
  await page.getByTestId('live-family-map').getByRole('combobox', { name: 'Search places' }).fill('Civic Space');
  await page.getByRole('option', { name: /Civic Space Park/ }).click();
  await page.getByTestId('search-pin-popup').getByRole('button', { name: 'Directions' }).click();

  const panel = page.getByTestId('directions-panel');
  await expect(panel).toBeVisible();
  await panel.getByRole('button', { name: 'Start this route' }).first().click();

  const nav = page.getByLabel('Turn by turn navigation');
  await expect(nav).toBeVisible();
  await expect(page.getByTestId('nav-instruction')).toContainText('Turn right onto North Central Avenue');
  await expect(page.getByTestId('nav-turn-distance')).toContainText('0.5 mi');
  await expect(page.getByTestId('wander-sheet')).toHaveCount(0);

  // Move along the route: the next turn gets closer.
  await context.setGeolocation({ latitude: 33.4255, longitude: -111.9500 });
  await expect(page.getByTestId('nav-instruction')).toContainText('Turn right onto North Central Avenue');
  await expect(page.getByTestId('nav-turn-distance')).toContainText(/0\.5 mi/);

  await context.setGeolocation({ latitude: 33.4255, longitude: -111.9580 });
  await expect(page.getByTestId('nav-turn-distance')).toContainText(/(500 ft|450 ft|550 ft)/);

  await page.screenshot({ path: '../../.tmp/wander-navigate-mobile.png' });

  // Move 200m off route: navigation asks for a new route and shows it.
  await context.setGeolocation({ latitude: 33.4273, longitude: -111.9600 });
  await context.setGeolocation({ latitude: 33.4273, longitude: -111.9601 });
  await expect.poll(() => routeCalls.length).toBeGreaterThan(1);
  await expect(page.getByText('Re-routing...')).toBeVisible();
  await expect(page.getByTestId('nav-instruction')).toContainText('Turn left onto West University Drive');

  // End returns to the normal directions sheet.
  await page.getByRole('button', { name: 'End' }).click();
  await expect(nav).toHaveCount(0);
  await expect(page.getByTestId('directions-panel')).toBeVisible();
  await expect(page.getByTestId('wander-sheet')).toBeVisible();

  // Start again so Back can end navigation while keeping directions.
  await page.getByTestId('directions-panel').getByRole('button', { name: 'Start this route' }).first().click();
  await expect(page.getByLabel('Turn by turn navigation')).toBeVisible();
  await page.goBack();
  await expect(page.getByLabel('Turn by turn navigation')).toHaveCount(0);
  await expect(page.getByTestId('directions-panel')).toBeVisible();
});
