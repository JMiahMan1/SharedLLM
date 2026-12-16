import { test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockDashboard } from '../fixtures/dashboardMocks';
import { trackNetwork } from '../fixtures/quietNetwork';

// Visual QA of the new themes across EVERY app route.
// Captures desktop + mobile for each theme so a vision model can review them.
const THEMES = ['porcelain', 'obsidian', 'sunset', 'earth'];
const SCHEME: Record<string, string> = { porcelain: 'light', obsidian: 'dark', sunset: 'dark', earth: 'light' };
const PAGES = [
  '/', '/admin', '/identity', '/notes', '/recipes', '/family', '/calendar',
  '/weather', '/media', '/wander', '/fitness', '/garden', '/guardian',
  '/devices', '/bible', '/remote', '/cameras', '/rooms', '/energy', '/history',
  '/lists', '/climate', '/automations', '/schedules', '/settings',
  '/knowledge', '/workspaces', '/artifacts', '/docs', '/lab', '/profile',
];

async function mockApi(page: Page, themeId: string) {
  await page.route((url: URL) => url.pathname.startsWith('/execute/'), (route: Route) => route.fulfill({ json: { status: 'SUCCESS' } }));
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route: Route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/users/me/theme') return route.fulfill({ json: { theme_id: themeId, packs: [] } });
    if (p === '/api/geo/stars') return route.fulfill({ json: { user_id: 'admin', stars: 0, grants: [] } });
    if (p === '/api/storage/learning') return route.fulfill({ json: { items: [] } });
    return route.fulfill({ json: [] });
  });
  page.on('pageerror', (e) => console.log(`[pageerror] ${page.url()} ${e.message}`));
}

for (const theme of THEMES) {
  for (const route of PAGES) {
    test(`theme ${theme} ${route}`, async ({ page }, testInfo) => {
      await page.addInitScript(({ t, m }) => {
        localStorage.setItem('jarvis_site_theme_id', t);
        localStorage.setItem('jarvis_theme_mode', m);
        localStorage.setItem('jarvis_dark_mode', m);
        localStorage.setItem('jarvis_api_key', 'test-token');
      }, { t: theme, m: SCHEME[theme] });
      await mockApi(page, theme);
      await mockHome(page, 'admin');
      await mockHealth(page);
      await mockDashboard(page);
      await seedAuth(page);
      const quiet = trackNetwork(page);
      await page.goto(route);
      await quiet();
      await page.waitForTimeout(700);
      await page.evaluate((t) => {
        const el = document.documentElement;
        el.setAttribute('data-theme-id', t);
        el.setAttribute('data-theme-scheme', t === 'porcelain' ? 'light' : 'dark');
      }, theme);
      await page.waitForFunction(
        (t) => document.documentElement.getAttribute('data-theme-id') === t,
        theme,
      );
      await page.waitForTimeout(700);
      const slug = route === '/' ? 'home' : route.slice(1);
      const name = testInfo.project.name.replace(/[^a-z0-9]+/gi, '-');
      await page.screenshot({
        path: `.tmp/theme-widgets/${theme}-${name}-${slug}.png`,
        fullPage: true,
      });
    });
  }
}