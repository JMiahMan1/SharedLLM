import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

const HEALTH_AREA = '[data-testid="health-page"]';

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

async function openPath(page: Page, path: string, readySelector: string): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(path);
  await expect(page.locator(readySelector).first()).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [] };
}

async function look(page: Page, run: Run, where: string, zoom: number, tall: boolean, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  // Wait until the page's own content is there before measuring.
  await page.waitForTimeout(200);
  await settle(page);
  run.found.push(...[...await page.evaluate(findCutText), ...await page.evaluate(findCollisions, 'main')].map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  if (tall) {
    const { width, height: originalHeight } = page.viewportSize()!;
    await page.setViewportSize({ width, height: 2600 });
    await page.waitForTimeout(150);
    await shot(page, info, where.replace(/[^a-z0-9]+/gi, '-').slice(0, 120));
    await page.setViewportSize({ width, height: originalHeight });
  } else {
    await shot(page, info, where.replace(/[^a-z0-9]+/gi, '-').slice(0, 120));
  }
}

/** Every screen is measured before the test fails, so one run shows all there is to repair. */
function done(...runs: Run[]) {
  const all = (pick: (run: Run) => string[]) => [...new Set(runs.flatMap(pick))];
  expect(all((run) => run.found)).toEqual([]);
  expect(all((run) => run.errors)).toEqual([]);
  expect(all((run) => run.mocks.unmocked)).toEqual([]);
}

const TABS = ['today', 'fitness', 'sleep', 'nutrition', 'health'] as const;

const DETAIL_VIEWS: Array<{ path: string; ready: string; name: string }> = [
  { path: '/fitness/steps', ready: '[data-testid="steps-detail-value"]', name: 'steps detail' },
  { path: '/fitness/rings', ready: '[data-testid="rings-detail-rings"], [data-testid="rings-detail-links"]', name: 'rings detail' },
  { path: '/fitness/sleep', ready: '[data-testid="sleep-detail-value"]', name: 'sleep detail' },
  { path: '/fitness/nutrition', ready: '[data-testid="nutrition-detail-value"], [data-testid="nutrition-detail-no-entries"]', name: 'nutrition detail' },
  { path: '/fitness/water', ready: '[data-testid="water-detail-value"]', name: 'water detail' },
  { path: '/fitness/active_minutes', ready: '[data-testid="active-minutes-detail-value"], [data-testid="active-minutes-detail-no-days"]', name: 'active minutes detail' },
  { path: '/fitness/screen_time', ready: '[data-testid="screen-time-detail-value"], [data-testid="screen-time-detail-none"]', name: 'screen time detail' },
  { path: '/fitness/family_challenge', ready: '[data-testid="family-challenge-detail-list"], [data-testid="family-challenge-detail-none"]', name: 'family challenge detail' },
  { path: '/fitness/fasting', ready: '[data-testid="fasting-detail-value"], [data-testid="fasting-detail-not-allowed"]', name: 'fasting detail' },
  { path: '/cycle', ready: '[data-testid="cycle-today-summary"], [data-testid="cycle-detail-not-enabled"], [data-testid="cycle-detail-not-applicable"], [data-testid="cycle-detail-error"]', name: 'cycle detail' },
];

test.describe('Health labels are readable', () => {
  test.describe.configure({ timeout: 300_000 });

  for (const zoom of [1, 1.3]) {
    test(`no text is cut off or tiny on Health tabs at ${zoom * 100}% text`, async ({ page }, info) => {
      const { width, height } = page.viewportSize()!;
      const tall = height < 1200;
      const runs: Run[] = [];
      for (const tab of TABS) {
        const run = await openPath(page, `/fitness?tab=${tab}`, HEALTH_AREA);
        // Wait until the tab's own content is there before measuring.
        await expect(page.locator(HEALTH_AREA)).toBeVisible();
        await look(page, run, `health ${tab} ${width}px ${zoom * 100}%`, zoom, tall, info);
        runs.push(run);
      }
      done(...runs);
    });
  }

  for (const zoom of [1, 1.3]) {
    test(`no text is cut off or tiny on Health detail views at ${zoom * 100}% text`, async ({ page }, info) => {
      const { width, height } = page.viewportSize()!;
      const tall = height < 1200;
      const runs: Run[] = [];
      for (const view of DETAIL_VIEWS) {
        const run = await openPath(page, view.path, view.ready);
        await look(page, run, `health ${view.name} ${width}px ${zoom * 100}%`, zoom, tall, info);
        runs.push(run);
      }
      done(...runs);
    });
  }

  test('no text is cut off or tiny on Health tabs at 320px with 130% text', async ({ page }, info) => {
    await page.setViewportSize({ width: 320, height: 640 });
    const runs: Run[] = [];
    for (const tab of TABS) {
      const run = await openPath(page, `/fitness?tab=${tab}`, HEALTH_AREA);
      await expect(page.locator(HEALTH_AREA)).toBeVisible();
      await look(page, run, `health ${tab} 320px 130%`, 1.3, true, info);
      runs.push(run);
    }
    done(...runs);
  });

  test('no text is cut off or tiny on Health detail views at 320px with 130% text', async ({ page }, info) => {
    await page.setViewportSize({ width: 320, height: 640 });
    const runs: Run[] = [];
    for (const view of DETAIL_VIEWS) {
      const run = await openPath(page, view.path, view.ready);
      await look(page, run, `health ${view.name} 320px 130%`, 1.3, true, info);
      runs.push(run);
    }
    done(...runs);
  });

  for (const zoom of [1, 1.3]) {
    test(`no text is cut off or tiny on family member Apps controls at ${zoom * 100}% text`, async ({ page }, info) => {
      const { width, height } = page.viewportSize()!;
      const tall = height < 1200;
      await quietHotReload(page);
      const mocks = await mockHome(page, 'admin');
      await mockHealth(page);
      await mockBible(page);
      await mockFamilyPages(page);
      // Member-page endpoints not covered by familyPagesMocks.
      await page.route('**/api/guardian/screen-time/status/*', (route) =>
        route.fulfill({
          json: {
            status: 'SUCCESS',
            can_manage: true,
            technical: false,
            comms: true,
            username: 'jordan',
            rules: {
              daily_limit_min: 120,
              bedtime_start: '21:00',
              bedtime_end: '07:00',
              school_start: '08:00',
              school_end: '15:00',
              blocked_apps: [],
              app_limits: { 'com.example.longappnameforwrapping': 30 },
              always_allowed: [],
              install_approval: true,
              permission_gating: [],
              earn: { steps_every: 1000, steps_min: 5 },
            },
            paused: false,
            used_min: 12,
            limit_min: 120,
            remaining_min: 108,
            banked_min: 0,
            earned_min: 0,
            reason: 'ok',
            apps: [],
          },
        }),
      );
      await page.route('**/api/usage/*', (route) =>
        route.fulfill({
          json: {
            status: 'SUCCESS',
            days: [
              {
                day: '2026-12-26',
                apps: [
                  { package: 'com.example.longappnameforwrapping', millis: 1800000 },
                  { package: 'com.example.anotherlongapplicationpackagename', millis: 600000 },
                ],
              },
            ],
          },
        }),
      );
      await page.route('**/api/screen-time/requests*', (route) => route.fulfill({ json: { requests: [] } }));
      await page.route('**/api/guard/requests*', (route) => route.fulfill({ json: { requests: [] } }));

      const errors: string[] = [];
      page.on('pageerror', (e) => errors.push(e.message));
      page.on('console', (m) => {
        if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
      });
      await page.goto('/family/member/jordan?section=apps');
      await expect(page.locator('[data-testid="app-controls"]').first()).toBeVisible().catch((e: Error) => {
        throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
      });
      const run: Run = { mocks, errors, found: [] };
      await look(page, run, `family member apps ${width}px ${zoom * 100}%`, zoom, tall, info);
      done(run);
    });
  }
});
