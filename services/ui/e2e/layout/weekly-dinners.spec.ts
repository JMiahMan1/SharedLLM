import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;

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

async function assertDaysTopmost(page: Page, container: Locator) {
  for (const day of DAYS) {
    const item = container.getByRole('menuitem', { name: new RegExp(`^${day}\\b`) });
    await expect(item).toBeVisible();
    const box = await item.boundingBox();
    expect(box, `${day} has no box`).not.toBeNull();
    const cx = box!.x + box!.width / 2;
    const cy = box!.y + box!.height / 2;
    const isTop = await page.evaluate(({ x, y, label }) => {
      const el = document.elementFromPoint(x, y);
      if (!el) return { ok: false, got: 'null' };
      // The day row itself or any descendant (e.g. the title span) is acceptable.
      const item = el.closest('[role="menuitem"]');
      const text = (item?.textContent ?? el.textContent ?? '').trim();
      return { ok: text.startsWith(label), got: text.slice(0, 40) };
    }, { x: cx, y: cy, label: day });
    expect(isTop.ok, `${day} not topmost at its centre (got "${isTop.got}")`).toBe(true);
  }
}

async function finish(run: Awaited<ReturnType<typeof openRecipes>>, findings: string[]) {
  expect(findings).toEqual([]);
  expect(run.home.unmocked).toEqual([]);
  expect(run.errors).toEqual([]);
}

test.describe('Weekly dinners panel on every form factor', () => {
  test.describe.configure({ timeout: 120_000 });

  test('the panel, the day choice menu/sheet, loading, empty, and error states', async ({ page }, info) => {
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
    if (isPhone) {
      const sheet = page.getByRole('dialog', { name: 'Which day?' });
      await expect(sheet).toBeVisible();
      // Point 2: every day in the list is the topmost element at its own centre.
      await assertDaysTopmost(page, sheet);
      await check(page, info, sheet, 'weekly-dinners-day-sheet', findings);
      await page.keyboard.press('Escape');
      await expect(sheet).toHaveCount(0);
    } else {
      const menu = page.getByRole('menu', { name: 'Choose a day' });
      await expect(menu).toBeVisible();
      // Point 2: every day in the list is the topmost element at its own centre.
      await assertDaysTopmost(page, menu);
      await check(page, info, menu, 'weekly-dinners-day-menu', findings);
      // Close by tapping outside (point 2).
      await page.locator('body').click({ position: { x: 5, y: 5 } });
      await expect(menu).toHaveCount(0);
    }

    // Close the panel
    await panel.getByRole('button', { name: 'Close' }).click();
    await expect(panel).toHaveCount(0);
    await settle(page);

    // --- Loading state (route override) ---
    let releaseLoading!: () => void;
    const loadingGate = new Promise<void>((r) => { releaseLoading = r; });
    await page.route('**/api/recipes/cookbook/week-suggestions', async (route) => {
      await loadingGate;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ status: 'SUCCESS', detail: { suggestions: [], all_planned: false } }),
      });
    });
    await page.goto('/recipes');
    await expect(page.getByTestId(`recipe-tile-Recipes/Grandmother's slow-cooked chicken and vegetable stew with herb dumplings.md`)).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: 'View weekly dinners' }).click();
    const loadingPanel = page.getByTestId('recipe-weekly-suggestions');
    await expect(loadingPanel).toBeVisible();
    await expect(loadingPanel.getByTestId('recipe-weekly-loading')).toBeVisible();
    await shot(page, info, 'weekly-dinners-loading');
    releaseLoading();
    await settle(page);

    // --- Empty state (route override) ---
    await page.unroute('**/api/recipes/cookbook/week-suggestions');
    await page.route('**/api/recipes/cookbook/week-suggestions', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ status: 'SUCCESS', detail: { suggestions: [], all_planned: false } }),
      });
    });
    await page.goto('/recipes');
    await expect(page.getByTestId(`recipe-tile-Recipes/Grandmother's slow-cooked chicken and vegetable stew with herb dumplings.md`)).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: 'View weekly dinners' }).click();
    const emptyPanel = page.getByTestId('recipe-weekly-suggestions');
    await expect(emptyPanel.getByTestId('recipe-weekly-empty')).toBeVisible();
    await expect(emptyPanel.getByTestId('recipe-weekly-empty')).toContainText('No recipe states its nutrition yet.');
    await shot(page, info, 'weekly-dinners-empty');

    // --- Error state (route override) ---
    await page.unroute('**/api/recipes/cookbook/week-suggestions');
    await page.route('**/api/recipes/cookbook/week-suggestions', async (route) => {
      await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'boom' }) });
    });
    await page.goto('/recipes');
    await expect(page.getByTestId(`recipe-tile-Recipes/Grandmother's slow-cooked chicken and vegetable stew with herb dumplings.md`)).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: 'View weekly dinners' }).click();
    const errorPanel = page.getByTestId('recipe-weekly-suggestions');
    await expect(errorPanel.getByTestId('recipe-weekly-error')).toBeVisible();
    await expect(errorPanel.getByTestId('recipe-weekly-error')).toContainText("Could not load the week's dishes.");
    await shot(page, info, 'weekly-dinners-error');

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
      const menu = page.getByRole('menu', { name: 'Choose a day' });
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
});
