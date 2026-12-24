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

test('seedlings: list renders and no sideways scroll @layout', async ({ page }, testInfo: TestInfo) => {
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  // No sideways scroll
  await page.evaluate(() => {
    const el = document.scrollingElement || document.documentElement;
    const { scrollWidth, clientWidth } = el;
    if (scrollWidth > clientWidth + 2) {
      throw new Error(`Page scrolls sideways by ${scrollWidth - clientWidth}px`);
    }
  });
  await shot(page, testInfo, 'seedlings-list');
});

test('seedlings: first batch is inside the first screen at phone size @layout', async ({ page }, testInfo: TestInfo) => {
  // Phone size: the first batch must be visible without scrolling
  const viewport = page.viewportSize();
  expect(viewport).not.toBeNull();
  const firstBatch = page.getByText('Brandywine Tomato').first();
  await firstBatch.waitFor({ state: 'visible', timeout: 5000 });
  const box = await firstBatch.boundingBox();
  expect(box).not.toBeNull();
  if (box && viewport) {
    // The first batch card's top edge must be within the first screen
    expect(box.y).toBeLessThan(viewport.height);
  }
  await shot(page, testInfo, 'seedlings-first-batch-visible');
});