import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { LONG_NAME, mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Every area of the Guardian page and every section of a child's own page, with
 * what folds out opened and a long made-up name: text is 12 px or larger,
 * nothing is cut off and nothing scrolls sideways, also with 130% text.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

async function start(page: Page): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page, {});
  return errors;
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
  const found = (await page.evaluate(findCutText, scope)).map((f) => `${where}: ${f}`);
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3200 });
  await page.waitForTimeout(150);
  await shot(page, info, where);
  await page.setViewportSize(size);
  return found;
}

async function guardian(page: Page, zoom: number, info: TestInfo) {
  const errors = await start(page);
  const found: string[] = [];
  for (const area of ['overview', 'heart', 'time', 'safety']) {
    await page.goto('/guardian');
    await page.getByRole('button', { name: LONG_NAME }).first().click();
    const tab = page.getByTestId(`guardian-area-${area}`);
    await tab.click();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('guardian-child-status')).toBeVisible();
    found.push(...await look(page, '[data-testid="guardian-page"]', `guardian-${area}-${zoom * 100}`, zoom, info));
  }
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
}

async function child(page: Page, zoom: number, info: TestInfo) {
  const errors = await start(page);
  const found: string[] = [];
  for (const id of ['overview', 'comms', 'time', 'apps', 'activity', 'location', 'health', 'faith', 'devices']) {
    await page.goto(`/family/member/sky?section=${id}`);
    await expect(page.getByTestId(`member-panel-${id}`)).toBeVisible();
    found.push(...await look(page, '[data-testid="family-member-page"]', `child-${id}-${zoom * 100}`, zoom, info));
  }
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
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
