import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

test('seedlings: list renders and no sideways scroll @hermetic-desktop', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // No sideways scroll
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-list-desktop');
});

test('seedlings: list renders and no sideways scroll @hermetic-mobile', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-list-mobile');
});

test('seedlings: list renders and no sideways scroll @hermetic-small-phone', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-list-small-phone');
});

test('seedlings: list renders and no sideways scroll @hermetic-tablet-portrait', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-list-tablet-portrait');
});

test('seedlings: list renders and no sideways scroll @hermetic-tablet-landscape', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-list-tablet-landscape');
});