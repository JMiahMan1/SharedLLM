import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/** Deliberate designs the audit would otherwise report (each says why). */
const ALLOWED: Allowed[] = [
  // The macros bar in a card is dense by design; the three numbers are the focus, not tap targets.
  { where: /weekly-dinners-panel/, finding: /under 44px: (Protein|Carbs|Fat)/, why: 'Macro labels are read-only secondary numbers, not interactive controls' },
];

async function openRecipes(page: Page) {
  const home = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockFamilyPages(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught/.test(m.text())) errors.push(m.text().slice(0, 300));
  });
  await page.goto('/recipes');
  await expect(page.getByTestId(`recipe-tile-Recipes/Grandmother's slow-cooked chicken and vegetable stew with herb dumplings.md`)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  return { home, errors };
}

async function check(page: Page, info: TestInfo, scope: Locator, where: string, out: string[]) {
  await settle(page);
  await openAllDetails(scope);
  out.push(...await screenFindings(page, scope, where, ALLOWED));
  await shot(page, info, where.replace(/\W+/g, '-'));
}

async function finish(run: Awaited<ReturnType<typeof openRecipes>>, findings: string[]) {
  expect(findings).toEqual([]);
  expect(run.home.unmocked).toEqual([]);
  expect(run.errors).toEqual([]);
}

test.describe('Weekly dinners panel on every form factor', () => {
  test.describe.configure({ timeout: 120_000 });

  test('the panel and the day choice', async ({ page }, info) => {
    const run = await openRecipes(page);
    const findings: string[] = [];

    // Open the Weekly Dinners panel
    const toggle = page.getByRole('button', { name: 'View weekly dinners' });
    await expect(toggle).toBeVisible({ timeout: 30_000 });
    await toggle.click();
    const panel = page.getByTestId('recipe-weekly-suggestions');
    await expect(panel).toBeVisible();
    await check(page, info, panel, 'weekly-dinners-panel', findings);

    // Open the day choice for the first dish (phone -> BottomSheet, tablet/desktop -> menu)
    await panel.getByTestId('recipe-weekly-plan-0').click();
    await settle(page);

    // On phones, the day choice is a BottomSheet (role="dialog"); on larger screens it's a menu.
    const isPhone = await page.evaluate(() => window.matchMedia('(max-width: 767px)').matches);
    // Every day must be inside the screen and tappable, not under a bar or the page.
    await expect.poll(() => page.evaluate(() => [...document.querySelectorAll('[role="menuitem"]')].filter((el) => {
      const r = el.getBoundingClientRect();
      return !el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }).length)).toBe(0);
    expect(await page.getByRole('menuitem').count()).toBe(7);
    if (isPhone) {
      const sheet = page.getByRole('dialog', { name: 'Which day?' });
      await expect(sheet).toBeVisible();
      await check(page, info, sheet, 'weekly-dinners-day-sheet', findings);
      await page.keyboard.press('Escape');
      await expect(sheet).toHaveCount(0);
    } else {
      const menu = page.getByRole('menu');
      await expect(menu).toBeVisible();
      await check(page, info, menu, 'weekly-dinners-day-menu', findings);
      await page.keyboard.press('Escape');
      await expect(menu).toHaveCount(0);
    }

    // Close the panel
    await panel.getByRole('button', { name: 'Close' }).click();
    await expect(panel).toHaveCount(0);
    await settle(page);

    await finish(run, findings);
  });

  test('day choice keyboard navigation (arrows, Home, End, Escape)', async ({ page }) => {
    const run = await openRecipes(page);
    const findings: string[] = [];

    await page.getByTestId('recipe-weekly-suggestions-toggle').click();
    const panel = page.getByTestId('recipe-weekly-suggestions');
    await expect(panel).toBeVisible();

    await panel.getByTestId('recipe-weekly-plan-0').click();
    await settle(page);

    const isPhone = await page.evaluate(() => window.matchMedia('(max-width: 767px)').matches);
    if (!isPhone) {
      const menu = page.getByRole('menu');
      await expect(menu).toBeVisible();

      // Wait for the first menuitem to be focused (the useEffect in DayList focuses it)
      const firstItem = menu.locator('[role="menuitem"]').first();
      await expect(firstItem).toBeFocused();

      // ArrowDown should move to the second day
      await page.keyboard.press('ArrowDown');
      await expect(menu.locator('[role="menuitem"]').nth(1)).toBeFocused();

      // ArrowDown again should move to the third day
      await page.keyboard.press('ArrowDown');
      await expect(menu.locator('[role="menuitem"]').nth(2)).toBeFocused();

      // End should go to the last day
      await page.keyboard.press('End');
      await expect(menu.locator('[role="menuitem"]').last()).toBeFocused();

      // Home should go to the first day
      await page.keyboard.press('Home');
      await expect(firstItem).toBeFocused();

      // Escape should close and return focus to the trigger button
      const trigger = panel.getByTestId('recipe-weekly-plan-0');
      await page.keyboard.press('Escape');
      await expect(menu).toHaveCount(0);
      await expect(trigger).toBeFocused();
    } else {
      // On phone, the sheet handles its own focus trap; just verify Escape closes it
      const sheet = page.getByRole('dialog', { name: 'Which day?' });
      await expect(sheet).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(sheet).toHaveCount(0);
    }

    await finish(run, findings);
  });

  for (const state of ['loading', 'empty', 'error'] as const) {
    test(`the ${state} state`, async ({ page }, info) => {
      const run = await openRecipes(page);
      let release = () => {};
      const held = new Promise<void>((resolve) => { release = resolve; });
      await page.route('**/api/recipes/cookbook/week-suggestions**', async (route) => {
        if (state === 'loading') await held;
        if (state === 'error') return route.fulfill({ status: 400, json: { detail: 'no' } });
        return route.fulfill({ json: { status: 'SUCCESS', detail: { suggestions: [] } } });
      });
      const findings: string[] = [];
      await page.getByTestId('recipe-weekly-suggestions-toggle').click();
      await expect(page.getByTestId(`recipe-weekly-${state}`)).toBeVisible({ timeout: 20_000 });
      await check(page, info, page.getByTestId('recipe-weekly-suggestions'), `weekly-dinners-${state}`, findings);
      release();
      if (state === 'loading') await expect(page.getByTestId('recipe-weekly-empty')).toBeVisible();
      expect(findings).toEqual([]);
      expect(run.home.unmocked).toEqual([]);
    });
  }
});
