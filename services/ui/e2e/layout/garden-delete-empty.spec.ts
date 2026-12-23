import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

test('seedlings: delete and empty filter @hermetic-desktop', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // Delete with cancel then confirm
  const deleteButtons = page.getByRole('button', { name: 'Delete' });
  await deleteButtons.first().click();
  const alert = page.getByRole('alertdialog', { name: 'Delete Seed Batch?' });
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Cancel' }).click();
  await expect(alert).not.toBeVisible();

  const countBefore = 5; // known from setup
  await deleteButtons.first().click();
  await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
  await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
  await settle(page);
  // starts.length should be less than countBefore after delete
  expect(page.locator('[data-testid="seedling-card"]').count()).toBeLessThan(countBefore);

  // Empty filter - click Hardening Off
  await page.getByRole('button', { name: /Hardening Off/i }).click();
  await expect(page.getByText('No batches in this stage')).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-empty-filter-desktop');

  // Dialog fits on small screens (open add dialog again)
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  const saveBox = await page.getByRole('button', { name: 'Add Batch' }).last().boundingBox();
  const vp = page.viewportSize();
  if (saveBox && vp) {
    expect(saveBox.y + saveBox.height).toBeLessThanOrEqual(vp.height + 2);
  }
  await shot(page, testInfo, 'seedlings-add-dialog-desktop');

  // no console errors that are real page crashes (allow some noise)
  const consoleErrors: string[] = [];
  page.on('pageerror', (err) => consoleErrors.push(String(err)));
  const severe = consoleErrors.filter((e) => !/ResizeObserver|favicon/i.test(e));
  expect(severe, `console errors: ${severe.join('\n')}`).toEqual([]);
});

test('seedlings: delete and empty filter @hermetic-mobile', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const deleteButtons = page.getByRole('button', { name: 'Delete' });
  await deleteButtons.first().click();
  const alert = page.getByRole('alertdialog', { name: 'Delete Seed Batch?' });
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Cancel' }).click();
  await expect(alert).not.toBeVisible();

  await deleteButtons.first().click();
  await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
  await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
  await settle(page);
  expect(page.locator('[data-testid="seedling-card"]').count()).toBeLessThan(5);

  await page.getByRole('button', { name: /Hardening Off/i }).click();
  await expect(page.getByText('No batches in this stage')).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-empty-filter-mobile');
});

test('seedlings: delete and empty filter @hermetic-small-phone', async ({ page }) => {
  await mockHome(page, 'admin');
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  const deleteButtons = page.getByRole('button', { name: 'Delete' });
  await deleteButtons.first().click();
  const alert = page.getByRole('alertdialog', { name: 'Delete Seed Batch?' });
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Cancel' }).click();
  await expect(alert).not.toBeVisible();

  await deleteButtons.first().click();
  await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
  await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
  await settle(page);
  expect(page.locator('[data-testid="seedling-card"]').count()).toBeLessThan(5);

  await page.getByRole('button', { name: /Hardening Off/i }).click();
  await expect(page.getByText('No batches in this stage')).toBeVisible();
  const el = document.scrollingElement || document.documentElement;
  const { scrollWidth, clientWidth } = el;
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 2);
  await shot(page, testInfo, 'seedlings-empty-filter-small-phone');
});