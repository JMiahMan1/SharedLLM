import { test, expect } from '@playwright/test';
import { mockBelovedShell } from '../fixtures/belovedMocks';
import { setup, open, Run } from '../fixtures/setup';

const COLLAGE_PICTURE_COUNT = 3;

test.describe('Beloved gallery collage', () => {
  test('creates a collage from selected pictures', async ({ page }, info) => {
    await mockBelovedShell(page, 'token');

    // Navigate to beloved page
    await page.goto('/beloved');
    await expect(page.getByTestId('beloved')).toBeVisible();

    // Open the slideshow start sheet (contains collage tab)
    await page.getByTestId('slideshow-button').click();
    await expect(page.getByTestId('collage-tab')).toBeVisible();

    // Select pictures for collage (3 pictures)
    await page.getByTestId('picture-1').click();
    await page.getByTestId('picture-2').click();
    await page.getByTestId('picture-3').click();

    // Verify 3 pictures are selected
    await expect(page.getByTestId('selected-count')).toContainText('3 selected');

    // Choose a layout
    await page.getByTestId('layout-3-up').click();
    await expect(page.getByTestId('layout-3-up')).toHaveClass('plum');

    // Save the collage
    await page.getByTestId('save-collage').click();

    // Verify collage was saved
    await expect(page.getByText(/Collage saved/)).toBeVisible({ timeout: 5000 });
  });

  test('allows selecting 2-9 pictures and changing layouts', async ({ page }) => {
    await mockBelovedShell(page, 'token');

    await page.goto('/beloved');
    await expect(page.getByTestId('beloved')).toBeVisible();

    // Open collage tab
    await page.getByTestId('slideshow-button').click();
    await page.getByTestId('collage-tab').click();

    // Select 2 pictures
    await page.getByTestId('picture-1').click();
    await page.getByTestId('picture-2').click();
    await expect(page.getByTestId('selected-count')).toContainText('2 selected');

    // Change layout to 2-up
    await page.getByTestId('layout-2-up').click();

    // Select a third picture (now 3 total)
    await page.getByTestId('picture-3').click();
    await expect(page.getByTestId('selected-count')).toContainText('3 selected');

    // Change layout to 3-up
    await page.getByTestId('layout-3-up').click();

    // Cancel and verify reset
    await page.getByTestId('cancel-collage').click();
    await expect(page.getByTestId('selected-count')).not.toBeVisible();
  });
});