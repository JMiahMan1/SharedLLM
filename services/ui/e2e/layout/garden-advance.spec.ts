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

test('seedlings: mark as sprouted asks how many, then the batch moves on @layout', async ({ page }, testInfo: TestInfo) => {
  // The sown card is the one whose main button asks to mark sprouts.
  const sownCard = page.getByTestId('seedling-card').filter({ has: page.getByRole('button', { name: 'Mark as sprouted' }) });
  await sownCard.getByRole('button', { name: 'Mark as sprouted' }).click();
  // Clicking the trigger swaps the button row for the picker, so scope to the
  // picker itself (only one card can have it open).
  const picker = page.getByRole('group', { name: 'How many sprouted' });
  const confirm = picker.getByRole('button', { name: /Mark \d+ sprouted/ });
  await expect(confirm).toBeVisible();
  await expect(picker.getByLabel('Number sprouted')).toHaveValue('6');
  await confirm.click();
  await settle(page);
  // The service moved the batch one stage along the path.
  const advanced = state.starts.find((s) => s.id === 's-sown');
  expect(advanced).toBeDefined();
  expect(advanced!.stage).toBe('sprouted');
  // The step offers Undo for ten seconds, because the service allows it.
  await expect(page.getByRole('alert').filter({ hasText: 'Stage advanced' })).toBeVisible();
  await shot(page, testInfo, 'seedlings-advance');
});

test('seedlings: no card overlaps another @layout', async ({ page }, testInfo: TestInfo) => {
  await page.waitForTimeout(2000);
  await page.evaluate(() => {
    const cards = Array.from(document.querySelectorAll('.grid > div, .grid > section')).filter((el) => el instanceof HTMLElement && el.offsetParent !== null);
    for (let i = 0; i < cards.length; i++) {
      for (let j = i + 1; j < cards.length; j++) {
        const a = cards[i].getBoundingClientRect();
        const b = cards[j].getBoundingClientRect();
        const overlap = a.left < b.right - 2 && a.right > b.left + 2 && a.top < b.bottom - 2 && a.bottom > b.top + 2;
        if (overlap) {
          throw new Error(`Cards overlap: [${a.left},${a.top},${a.right},${a.bottom}] vs [${b.left},${b.top},${b.right},${b.bottom}]`);
        }
      }
    }
  });
  await shot(page, testInfo, 'seedlings-no-overlap');
});