import { test, expect } from '@playwright/test';
import { mockHome } from './fixtures/homeMocks';

test('debug preservation canning request', async ({ page }) => {
  const logs: string[] = [];
  page.on('console', (m) => logs.push(`CONSOLE ${m.type()}: ${m.text().slice(0, 200)}`));
  page.on('requestfailed', (r) => logs.push(`REQFAIL ${r.url()} ${r.failure()?.errorText}`));
  page.on('response', (r) => {
    if (r.url().includes('preservation')) logs.push(`RESP ${r.status()} ${r.url()}`);
  });
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await page.getByRole('button', { name: 'Preservation' }).click();
  await expect(page.getByText('What are you preserving today?')).toBeVisible({ timeout: 20000 });
  await page.getByRole('option', { name: /Can/ }).click();
  await expect(page.getByRole('heading', { name: 'Canning', exact: true })).toBeVisible({ timeout: 15000 });
  await page.getByRole('option', { name: /Tomato, crushed/ }).click();
  await page.waitForTimeout(4000);
  const body = await page.locator('main').innerText();
  logs.push(`MAIN_TEXT: ${body.replace(/\n+/g, ' | ').slice(0, 600)}`);
  console.log('DEBUG_LOGS_START\n' + logs.join('\n') + '\nDEBUG_LOGS_END');
});
