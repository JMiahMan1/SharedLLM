import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { controlsOffScreen, expectClearOfBottomBar, expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { audit, isPhone } from '../fixtures/screenAudit';

/**
 * The tap-through detail pages on every form factor: each metric card opens its
 * own route, the range selector works, Back and browser back return to the
 * dashboard, and no page scrolls sideways or hides a thumb-sized control.
 */

const expect = baseExpect.configure({ timeout: 15_000 });

const CARD_ROUTES = [
  { route: 'rings', testId: 'rings-detail', part: 'rings-detail-rings', card: 'Open activity rings' },
  { route: 'steps', testId: 'steps-detail', part: 'steps-detail-history', card: 'Open step history' },
  { route: 'active_minutes', testId: 'active-minutes-detail', part: 'active-minutes-detail-days', card: 'Open activity and workouts' },
  { route: 'sleep', testId: 'sleep-detail', part: 'sleep-detail-value', card: 'Open sleep' },
  { route: 'nutrition', testId: 'nutrition-detail', part: 'nutrition-detail-macros', card: 'Open nutrition and meal logging' },
  { route: 'water', testId: 'water-detail', part: 'water-detail-add', card: 'Open food and water' },
  { route: 'family_challenge', testId: 'family-challenge-detail', part: 'family-challenge-detail-week', card: 'Open family challenge' },
];

const DIRECT_ROUTES = [
  ...CARD_ROUTES,
  { route: 'fasting', testId: 'fasting-detail', part: 'fasting-detail-controls' },
  { route: 'cycle', testId: 'cycle-detail', part: 'cycle-detail-not-applicable' },
  { route: 'screen_time', testId: 'screen-time-detail', part: 'screen-time-detail-controls' },
];

function isoDay(offset: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function enabledCycle() {
  const lastStart = isoDay(-9);
  const nextStart = isoDay(19);
  return {
    applicable: true, enabled: true, is_minor: false, age_band: 'adult', age_known: true,
    average_cycle_length: 28, average_period_length: 5, guardian_username: null, show_fertile_window: true,
    summary: {
      has_data: true, phase: 'follicular', phase_label: 'Follicular', cycle_day: 10,
      cycle_length_used: 28, cycle_length_source: 'observed', period_length_used: 5,
      last_period_start: lastStart, next_period_start: nextStart, days_until_next_period: 19,
      estimated_ovulation_day: 14, irregular: false, variation_days: 2, confidence: 'medium',
      detail: 'Cycle day 10 of an estimated 28-day cycle.',
      disclaimer: 'Estimates only, based on logged dates.',
    },
    guidance: {
      phase: 'follicular', title: 'Follicular', teen: false, age_band: 'adult',
      disclaimer: 'General health information, not a diagnosis.',
      sections: [
        { key: 'energy', label: 'Energy and exercise', items: [{ text: 'Steady energy is common in this phase.', confidence: 'may_help' }] },
        { key: 'food', label: 'Food suggestions', items: [{ text: 'Build meals around vegetables and protein.', confidence: 'well_supported', links: [{ label: 'Nutrition logging', href: '/fitness/nutrition' }] }] },
      ],
    },
    periods: [
      { id: 2, start_day: lastStart, end_day: isoDay(-5), flow: 'medium', note: '', source: 'manual', external_id: null, created_at: `${lastStart}T00:00:00Z` },
      { id: 1, start_day: isoDay(-37), end_day: isoDay(-33), flow: 'medium', note: '', source: 'manual', external_id: null, created_at: `${isoDay(-37)}T00:00:00Z` },
    ],
    logs: [
      { id: 1, day: isoDay(-1), symptoms: ['cramps', 'fatigue'], mood: 3, energy: 4, bbt_c: null, ovulation_test: null, note: '', updated_at: `${isoDay(-1)}T09:00:00Z` },
      { id: 2, day: isoDay(-2), symptoms: ['cramps'], mood: 4, energy: 3, bbt_c: null, ovulation_test: null, note: '', updated_at: `${isoDay(-2)}T09:00:00Z` },
    ],
  };
}

async function open(page: Page) {
  const home = await mockHome(page, 'admin');
  const unknownHealth = await mockHealth(page);
  const unknownBible = await mockBible(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && /React UI error|Uncaught/.test(m.text())) errors.push(m.text().slice(0, 300)); });
  await page.goto('/fitness');
  await expect(page.getByTestId('dashboard-grid')).toBeVisible();
  return { home, unknownHealth, unknownBible, errors };
}

async function expectDetailSound(page: Page, testId: string, where: string) {
  const root = page.getByTestId(testId);
  await expect(root).toBeVisible();
  const findings = await audit(root, isPhone(page));
  expect(findings.small, `${where}: controls shorter than 44px`).toEqual([]);
  expect(findings.clipped, `${where}: text cut off`).toEqual([]);
  expect(await controlsOffScreen(page), `${where}: controls past the edge`).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await expectClearOfBottomBar(page);
}

test.describe('health detail pages on every form factor', () => {
  test.describe.configure({ timeout: 180_000 });

  test('every dashboard card opens its own page, and Back returns', async ({ page }) => {
    const run = await open(page);
    for (const { route, testId, part, card } of CARD_ROUTES) {
      await page.goto('/fitness');
      await expect(page.getByTestId('dashboard-grid')).toBeVisible();
      const button = page.getByRole('button', { name: card, exact: true }).first();
      await button.scrollIntoViewIfNeeded();
      await button.click();
      await expect(page).toHaveURL(new RegExp(`/fitness/${route}$`));
      await expect(page.getByTestId(testId)).toBeVisible();
      await expect(page.getByTestId(part)).toBeVisible();
      await page.getByTestId('detail-back').click();
      await expect(page.getByTestId('health-tab-today')).toBeVisible();
    }
    expect(run.errors).toEqual([]);
    expect(run.unknownHealth).toEqual([]);
    expect(run.home.unmocked).toEqual([]);
  });

  test('all ten routes fit and switch range without sideways scroll', async ({ page }) => {
    const run = await open(page);
    for (const { route, testId, part } of DIRECT_ROUTES) {
      await page.goto(`/fitness/${route}`);
      await expect(page.getByTestId(testId)).toBeVisible();
      await expect(page.getByTestId('detail-header')).toBeVisible();
      await expect(page.getByTestId('detail-back')).toBeVisible();
      await expect(page.getByTestId(part)).toBeVisible();

      if (await page.getByTestId('range-M').count()) {
        await page.getByTestId('range-M').click();
        await expect(page.getByTestId('range-M')).toHaveAttribute('aria-pressed', 'true');
      }

      await expectDetailSound(page, testId, `the ${route} detail page`);
    }
    expect(run.errors).toEqual([]);
    expect(run.unknownHealth).toEqual([]);
    expect(run.home.unmocked).toEqual([]);
  });

  test('the cycle calendar has its own page with a full month', async ({ page }) => {
    const run = await open(page);
    await page.route('**/api/health/cycle*', (route) => route.fulfill({ json: enabledCycle() }));
    await page.goto('/cycle');
    await expect(page.getByTestId('cycle-detail')).toBeVisible();
    await expect(page.getByTestId('cycle-today-summary')).toBeVisible();
    await expect(page.getByTestId('cycle-phase-ring')).toBeVisible();
    await expect(page.getByTestId('cycle-calendar')).toBeVisible();
    await expect(page.getByTestId(`cycle-day-${isoDay(0)}`)).toBeVisible();
    await expect(page.getByTestId('cycle-log-panel')).toBeVisible();
    await expect(page.getByTestId('cycle-predictions')).toBeVisible();
    await expect(page.getByTestId('cycle-body-signals')).toBeVisible();
    await expect(page.getByText('Predicted', { exact: true })).toBeVisible();
    await expect(page.getByText('Fertile', { exact: true })).toBeVisible();

    await expectDetailSound(page, 'cycle-detail', 'the cycle calendar page');
    expect(run.errors).toEqual([]);
  });

  test('browser back returns to the dashboard', async ({ page }) => {
    await open(page);
    const button = page.getByRole('button', { name: 'Open step history', exact: true }).first();
    await button.scrollIntoViewIfNeeded();
    await button.click();
    await expect(page.getByTestId('steps-detail')).toBeVisible();
    await page.goBack();
    await expect(page.getByTestId('dashboard-grid')).toBeVisible();
  });
});