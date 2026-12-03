import { test, type Page, type Route } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { seedAuth } from '../fixtures/mediaMocks';
import { openAllDetails, screenFindings } from '../fixtures/pageAudit';

/**
 * Objective structural audit of every page: 44px touch targets on phones,
 * hard-clipped text, controls past the screen edge, and sideways page scroll.
 * Findings are written to .tmp/design-review/audit-<project>.json (no asserts).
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

test('structural audit', async ({ page }, info) => {
  test.setTimeout(600_000);
  await seedAuth(page);
  await mockApi(page);
  const report: Record<string, string[]> = {};
  for (const p of PAGES) {
    await page.goto(p, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(1500);
    const scope = page.locator('body');
    await openAllDetails(scope);
    const where = p === '/' ? '_home' : p;
    report[where] = await screenFindings(page, scope, where);
    console.log(`[audit] ${where}: ${report[where].length} findings`);
  }
  fs.writeFileSync(path.join(OUT_DIR, `audit-${info.project.name}.json`), JSON.stringify(report, null, 2));
});