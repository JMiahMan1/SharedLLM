import { test, type Page, type Route } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { seedAuth } from '../fixtures/mediaMocks';

/**
 * Design-review gallery: a full-page screenshot of every major route at the
 * project's viewport (desktop 1440x900 and iPhone 14), with the default theme
 * and empty-but-valid API data. Written to .tmp/design-review/ for a human (or
 * a vision model) to look at. Not an assertion: it never fails on findings.
 */
const OUT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../.tmp/design-review');
fs.mkdirSync(OUT_DIR, { recursive: true });

const PAGES = [
  '/', '/admin', '/identity', '/notes', '/recipes', '/family', '/calendar',
  '/weather', '/media', '/wander', '/fitness', '/garden', '/guardian',
  '/devices', '/bible', '/remote', '/cameras', '/rooms', '/energy', '/history',
  '/lists', '/climate', '/automations', '/schedules', '/settings',
  '/knowledge', '/workspaces', '/artifacts', '/docs', '/lab', '/profile',
];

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

test('design gallery', async ({ page }, info) => {
  test.setTimeout(600_000);
  await seedAuth(page);
  await mockApi(page);
  for (const p of PAGES) {
    await page.goto(p, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1800);
    const name = `${info.project.name}${p.replace(/\//g, '_') || '_home'}.png`;
    await page.screenshot({ path: path.join(OUT_DIR, name), fullPage: true });
    console.log(`[gallery] ${name}`);
  }
});