import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

test('seedlings: sow a new batch @hermetic-desktop', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // Open add batch dialog
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#seed-start-seeds').fill('8');
  await page.getByRole('button', { name: 'Add Batch' }).last().click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await settle(page);
  await shot(page, testInfo, 'seedlings-sow-desktop');
});

test('seedlings: sow a new batch @hermetic-mobile', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#seed-start-seeds').fill('8');
  await page.getByRole('button', { name: 'Add Batch' }).last().click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await settle(page);
  await shot(page, testInfo, 'seedlings-sow-mobile');
});

test('seedlings: sow a new batch @hermetic-small-phone', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#seed-start-seeds').fill('8');
  await page.getByRole('button', { name: 'Add Batch' }).last().click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await settle(page);
  await shot(page, testInfo, 'seedlings-sow-small-phone');
});