import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockSettingsPages } from '../fixtures/settingsPagesMocks';
import { quietHotReload } from '../fixtures/pageAudit';

test('debug admin people crash', async ({ page }) => {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockSettingsPages(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(`CONSOLE: ${m.text().slice(0, 500)}`);
  });
  await page.goto('/admin/people');
  await page.waitForTimeout(4000);
  console.log('ERRORS:', JSON.stringify(errors.slice(0, 10), null, 1));
  console.log('UNMOCKED:', JSON.stringify(mocks.unmocked.slice(0, 30)));
  const body = await page.locator('main').innerText().catch(() => 'NO MAIN');
  console.log('MAIN TEXT:', body.slice(0, 500));
  expect(true).toBe(true);
});
