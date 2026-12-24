import { test, expect as baseExpect, type TestInfo } from '@playwright/test';
import { mockGarden, defaultStarts, type Start } from '../fixtures/gardenMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

const state = { starts: defaultStarts(), promoteBodies: [] as Array<Record<string, unknown>>, nextId: 100 };

test.beforeEach(async ({ page }) => {
  state.starts = defaultStarts();
  state.promoteBodies = [];
  state.nextId = 100;
  await mockGarden(page, state);
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
});

test('seedlings: sow a new batch @layout', async ({ page }, testInfo: TestInfo) => {
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#seed-start-seeds').fill('8');
  await page.getByRole('button', { name: 'Add Batch' }).last().click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await settle(page);
  await shot(page, testInfo, 'seedlings-sow');
});

test('seedlings: sow form shows no raw ISO date @layout', async ({ page }, testInfo: TestInfo) => {
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  // The form must not show a raw ISO date like 2026-03-01
  const rawDate = page.getByText('2026-03-01');
  const count = await rawDate.count();
  expect(count).toBe(0);
  await shot(page, testInfo, 'seedlings-sow-form');
});