import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

test('seedlings: advance stage on a sown card @hermetic-desktop', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // Next stage on a sown card
  const sownCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Brandywine Tomato' }) }).first();
  await sownCard.getByRole('button', { name: 'Next Stage' }).first().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-advance-desktop');
});

test('seedlings: advance stage on a sown card @hermetic-mobile', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const sownCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Brandywine Tomato' }) }).first();
  await sownCard.getByRole('button', { name: 'Next Stage' }).first().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-advance-mobile');
});

test('seedlings: advance stage on a sown card @hermetic-small-phone', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const sownCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Brandywine Tomato' }) }).first();
  await sownCard.getByRole('button', { name: 'Next Stage' }).first().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-advance-small-phone');
});