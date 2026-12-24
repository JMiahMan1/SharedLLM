import { test, expect as baseExpect, type TestInfo } from '@playwright/test';
import { mockGarden, defaultStarts } from '../fixtures/gardenMocks';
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

/**
 * Delete asks first (cancel keeps the batch), then removes it for real. Delete
 * every batch and the page ends on its designed empty state: one drawing, one
 * friendly sentence, one button.
 */
test('seedlings: delete batches and reach the empty page @layout', async ({ page }, testInfo: TestInfo) => {
  // Six deletes, each behind the More menu, on the slowest viewports.
  test.setTimeout(90_000);
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();

  // Delete lives behind the card's More menu, like the jars in Herbal.
  const deleteFirstBatch = async () => {
    await page.getByRole('button', { name: 'More options' }).first().click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
  };

  // Cancel keeps the batch.
  await deleteFirstBatch();
  const alert = page.getByRole('alertdialog', { name: 'Delete Seed Batch?' });
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Cancel' }).click();
  await expect(alert).not.toBeVisible();
  expect(state.starts.length).toBe(5);

  // Confirm removes it.
  const countBefore = state.starts.length;
  await deleteFirstBatch();
  await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
  await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
  await settle(page);
  expect(state.starts.length).toBeLessThan(countBefore);
  await shot(page, testInfo, 'seedlings-after-delete');

  // Delete the rest, one at a time, until the page is empty.
  for (let guard = 0; guard < 10 && state.starts.length > 0; guard += 1) {
    await deleteFirstBatch();
    await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
    await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
    await settle(page);
  }
  expect(state.starts.length).toBe(0);

  // The empty page: a drawing, one friendly sentence, one button.
  await expect(page.getByText('No seed batches yet')).toBeVisible();
  // The header and the empty state each carry an Add Batch button; either is fine.
  await expect(page.getByRole('button', { name: /Add Batch/i }).first()).toBeVisible();
  await page.evaluate(() => {
    const el = document.scrollingElement || document.documentElement;
    const { scrollWidth, clientWidth } = el;
    if (scrollWidth > clientWidth + 2) {
      throw new Error(`Page scrolls sideways by ${scrollWidth - clientWidth}px`);
    }
  });
  await shot(page, testInfo, 'seedlings-empty-page');

  // The save button of the add dialog is reachable on a small screen.
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await page.getByRole('dialog', { name: 'Add Seed Batch' }).waitFor({ state: 'visible', timeout: 5000 });
  const saveBox = await page.getByRole('button', { name: 'Add Batch' }).last().boundingBox();
  const vp = page.viewportSize();
  expect(saveBox).not.toBeNull();
  if (saveBox && vp) {
    expect(saveBox.y + saveBox.height).toBeLessThanOrEqual(vp.height + 2);
  }
  await shot(page, testInfo, 'seedlings-add-dialog-from-empty');
});