import { test, expect } from '@playwright/test';

const UI_URL = process.env.UI_URL || '';
// Live only: never fall back to a real server. Without UI_URL every test here skips.
test.skip(!UI_URL, 'Live spec: set UI_URL to the server under test (for example http://192.0.2.205:8080).');
const TEST_USER = process.env.TEST_USER;
const TEST_PASS = process.env.TEST_PASS;

async function loginAsAdmin(page: import('@playwright/test').Page) {
  if (!TEST_USER || !TEST_PASS) {
    throw new Error('E2E tests require TEST_USER and TEST_PASS environment variables');
  }

  await page.goto(`${UI_URL}/login`, { waitUntil: 'networkidle', timeout: 30000 });

  await page.getByPlaceholder('Enter username').waitFor({ state: 'visible', timeout: 10000 });
  await page.getByPlaceholder('Enter username').fill(TEST_USER);
  await page.getByPlaceholder('Enter password').fill(TEST_PASS);
  await page.getByRole('button', { name: /sign in/i }).click();

  await page.waitForURL('**/dashboard', { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(2000);
}

test.describe('@live Mail actions - select, archive, undo', () => {
  test.beforeEach(async ({ page }) => {
    await loginAsAdmin(page);
    await page.goto(`${UI_URL}/mail`, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForTimeout(2000);
  });

  test('select messages, archive, and undo', async ({ page }) => {
    const messages = page.locator('[data-testid^="mail-select-"]');
    const count = await messages.count();
    test.skip(count === 0, 'No messages available to select');

    // Select the first message
    await messages.first().check();

    // Click archive on the selection bar
    await page.getByRole('button', { name: /archive/i }).click();

    // Undo bar should appear
    const undoBar = page.locator('[data-testid="mail-undo-bar"]');
    await expect(undoBar).toBeVisible({ timeout: 5000 });

    // Click Undo
    await undoBar.getByRole('button', { name: /undo/i }).click();

    // Undo bar should disappear
    await expect(undoBar).toBeHidden({ timeout: 5000 });
  });
});
