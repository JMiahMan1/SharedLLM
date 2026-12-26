import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { LONG_NAME, mockFamilyPages } from '../fixtures/familyPagesMocks';
import { entityProtections, guardianCollectorHealth, guardianInsights, guardianLocks } from '../fixtures/guardianMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Every area of the Guardian page and every section of a child's own page, with
 * what folds out opened and a long made-up name: text is 12 px or larger,
 * nothing is cut off and nothing scrolls sideways, also with 130% text.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

/** Two locks, a blocked app and a parent's unlock, so the Locks card has something to show. */
function lockHistory() {
  const at = (hoursAgo: number) => new Date(Date.now() - hoursAgo * 3_600_000).toISOString();
  const session = { source: 'device', device_key: null, open: false };
  const app = 'com.example.averylongapplicationnamewithoutabreak';
  const empty = guardianLocks('sky');
  return {
    ...empty,
    sessions: [
      { ...session, id: 'L1', start: at(3), end: at(2), reason: 'bedtime', duration_s: 3600, duration_minutes: 60, how: 'time_granted', unlocked_by: 'Parent', unlocked_kind: 'bonus' },
      { ...session, id: 'L2', start: at(28), end: at(26), reason: 'limit', duration_s: 7200, duration_minutes: 120, how: 'expired', unlocked_by: null, unlocked_kind: null },
    ],
    app_blocks: [{ id: 'B1', package: app, why: 'limit', start: at(3), end: at(2), duration_minutes: 60, open: false }],
    unlocks: [{ at: at(2.5), parent: 'Parent', kind: 'bonus', minutes: 30 }],
    summary: {
      ...empty.summary, locks: 2, locked_minutes: 180, parent_unlocks: 1, average_unlock_minutes: 30,
      by_reason: { bedtime: 1, limit: 1 }, reason_minutes: { bedtime: 60, limit: 120 }, by_unlock_kind: { bonus: 1 },
      by_parent: { Parent: 1 }, top_reason: 'limit', blocked_apps: [{ package: app, blocks: 2, why: 'limit' }], top_blocked_app: app,
    },
  };
}

async function start(page: Page): Promise<{ errors: string[]; unmocked: string[] }> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) { errors.push(m.text().slice(0, 400)); } });
  await quietHotReload(page);
  const { unmocked } = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page, {});
  await page.route('**/api/guardian/insights/*', (route) => route.fulfill({ json: guardianInsights('sky') }));
  await page.route('**/api/guardian/locks/*', (route) => route.fulfill({ json: lockHistory() }));
  await page.route('**/api/guardian/collector-health/*', (route) => route.fulfill({ json: guardianCollectorHealth() }));
  await page.route('**/api/entity-protection', (route) => route.fulfill({ json: entityProtections() }));
  return { errors, unmocked };
}

/** Opens every part of the page that folds out, once each. */
async function unfold(page: Page, scope: string) {
  const closed = page.locator(`${scope} button[aria-expanded="false"]:visible`);
  for (let left = 12; left > 0 && await closed.count(); left -= 1) {
    const before = await closed.count();
    await closed.first().click();
    if (await closed.count() >= before) break;  // only one of a group stays open at a time
  }
}

async function look(page: Page, scope: string, where: string, zoom: number, info: TestInfo): Promise<string[]> {
  await settle(page);
  await unfold(page, scope);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)].map((f) => `${where}: ${f}`);
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3200 });
  await page.waitForTimeout(150);
  await shot(page, info, where);
  await page.setViewportSize(size);
  return found;
}

async function guardian(page: Page, zoom: number, info: TestInfo) {
  const { errors, unmocked } = await start(page);
  const found: string[] = [];
  for (const area of ['overview', 'heart', 'time', 'safety']) {
    await page.goto('/guardian');
    await expect(page.getByTestId('guardian-children')).toContainText(LONG_NAME);
    const tab = page.getByTestId(`guardian-area-${area}`);
    await tab.click();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('guardian-child-status')).toBeVisible();
    found.push(...await look(page, '[data-testid="guardian-page"]', `guardian-${area}-${zoom * 100}`, zoom, info));
  }
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
  expect(unmocked).toEqual([]);
}

async function child(page: Page, zoom: number, info: TestInfo) {
  const { errors, unmocked } = await start(page);
  const found: string[] = [];
  for (const id of ['overview', 'comms', 'time', 'apps', 'activity', 'location', 'health', 'faith', 'devices']) {
    await page.goto(`/family/member/sky?section=${id}`);
    await expect(page.getByTestId(`member-panel-${id}`)).toBeVisible();
    found.push(...await look(page, '[data-testid="family-member-page"]', `child-${id}-${zoom * 100}`, zoom, info));
  }
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
  expect(unmocked).toEqual([]);
}

test.describe('Guardian readable labels', () => {
  test.describe.configure({ timeout: 180_000 });
  for (const [name, visit] of [['Guardian', guardian], ["A child's page", child]] as const) {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`${name} at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
        await page.setViewportSize({ width, height: 740 });
        await visit(page, zoom, info);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`${name} on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
        await visit(page, zoom, info);
      });
    }
  }
});
