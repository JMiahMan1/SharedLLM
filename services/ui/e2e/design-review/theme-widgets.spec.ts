import { test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockDashboard } from '../fixtures/dashboardMocks';

// Visual QA of the three new themes across the widget-heavy pages.
// Captures desktop + mobile for each theme so a vision model can review them.
const THEMES = ['porcelain', 'obsidian', 'sunset'];
const PAGES = ['/', '/health', '/weather', '/calendar'];

async function mockApi(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/execute/'), (route: Route) => route.fulfill({ json: { status: 'SUCCESS' } }));
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route: Route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/geo/stars') return route.fulfill({ json: { user_id: 'admin', stars: 0, grants: [] } });
    if (p === '/api/storage/learning') return route.fulfill({ json: { items: [] } });
    return route.fulfill({ json: [] });
  });
  page.on('pageerror', (e) => console.log(`[pageerror] ${page.url()} ${e.message}`));
}

for (const theme of THEMES) {
  for (const route of PAGES) {
    test(`theme ${theme} widgets ${route}`, async ({ page }, testInfo) => {
      await page.addInitScript((t) => {
        localStorage.setItem('jarvis_site_theme_id', t);
        localStorage.setItem('jarvis_api_key', 'test-token');
      }, theme);
      await mockApi(page);
      await mockHome(page, 'admin');
      await mockHealth(page);
      await mockDashboard(page);
      await seedAuth(page);
      await page.goto(route);
      await page.waitForLoadState('networkidle');
      await page.waitForFunction(
        (t) => document.documentElement.getAttribute('data-theme-id') === t,
        theme,
      );
      await page.waitForTimeout(900);
      const slug = route === '/' ? 'home' : route.slice(1);
      const name = testInfo.project.name.replace(/[^a-z0-9]+/gi, '-');
      await page.screenshot({
        path: `.tmp/theme-widgets/${theme}-${name}-${slug}.png`,
        fullPage: true,
      });
    });
  }
}