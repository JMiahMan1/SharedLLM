import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

test('seedlings: promote with and without packet @hermetic-desktop', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // Promote with a packet (transplanted batch with packet)
  const transplantCard = page.getByRole('button', { name: 'Promote' }).first();
  await transplantCard.click();
  await settle(page);
  // Promote without a packet -> opens form
  const homeSavedCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Home-saved' }) }).first();
  await homeSavedCard.getByRole('button', { name: 'Promote' }).click();
  await page.getByRole('dialog', { name: 'Promote to Plant' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#promote-species-search').fill('tom');
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByText('Tomato').first().click();
  await page.getByRole('button', { name: 'Promote' }).last().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-promote-desktop');
});

test('seedlings: promote with and without packet @hermetic-mobile', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const transplantCard = page.getByRole('button', { name: 'Promote' }).first();
  await transplantCard.click();
  await settle(page);
  const homeSavedCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Home-saved' }) }).first();
  await homeSavedCard.getByRole('button', { name: 'Promote' }).click();
  await page.getByRole('dialog', { name: 'Promote to Plant' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#promote-species-search').fill('tom');
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByText('Tomato').first().click();
  await page.getByRole('button', { name: 'Promote' }).last().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-promote-mobile');
});

test('seedlings: promote with and without packet @hermetic-small-phone', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const transplantCard = page.getByRole('button', { name: 'Promote' }).first();
  await transplantCard.click();
  await settle(page);
  const homeSavedCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Home-saved' }) }).first();
  await homeSavedCard.getByRole('button', { name: 'Promote' }).click();
  await page.getByRole('dialog', { name: 'Promote to Plant' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#promote-species-search').fill('tom');
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByText('Tomato').first().click();
  await page.getByRole('button', { name: 'Promote' }).last().click();
  await settle(page);
  await shot(page, testInfo, 'seedlings-promote-small-phone');
});