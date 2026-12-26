import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockDashboard, LONG_PERSON, LONG_WORD } from '../fixtures/dashboardMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Dashboard ("/") with every widget turned on and filled in: weather, chores,
 * timers, events, devices, notes, media, energy, climate, presence, health,
 * bible, recommendations, workspaces, assistant, a note and a picture. Names are
 * made up and some are long on purpose (LONG_PERSON, LONG_WORD). Every text is
 * 12 px or larger, no name is cut and nothing scrolls sideways, also with
 * Android's 130% text.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

/** Every widget the mock turns on. */
const ALL_WIDGETS = [
  'weather', 'chores_progress', 'ambient_timer', 'upcoming_events', 'device_control',
  'quick_notes', 'active_media', 'energy_insights', 'climate', 'presence',
  'health_activity', 'health_today', 'bible_daily', 'recommendations',
  'workspaces', 'quick_assistant', 'note', 'picture',
];

async function open(page: Page): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockDashboard(page);
  await page.goto('/');
  // Wait for the widget grid to mount before any measuring: the store loads
  // asynchronously, so an immediate count reads 0. The board ships one extra
  // default widget beyond the 18 the mock configures (19 in total).
  await expect(page.locator('[data-widget]')).toHaveCount(19);
  return errors;
}

async function look(page: Page, scope: string, where: string, zoom: number, info: TestInfo) {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)];
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3600 });
  await page.waitForTimeout(200);
  await shot(page, info, where);
  await page.setViewportSize(size);
  expect(found, found.join('\n')).toEqual([]);
}

test.describe('Widgets readable labels', () => {
  test.describe.configure({ timeout: 120_000 });

  test('Dashboard shows every widget', async ({ page }) => {
    const errors = await open(page);
    for (const key of ALL_WIDGETS) {
      await expect(page.locator(`[data-widget="${key}"]`)).toBeVisible();
    }
    // The long made-up names the mocks plant must be on the board whole.
    await expect(page.getByText('Unload the dishwasher')).toBeVisible();
    await expect(page.getByText(LONG_PERSON, { exact: true }).first()).toBeVisible();
    await expect(page.getByText(`Slow reply from ${LONG_WORD}`)).toBeVisible();
    expect(errors).toEqual([]);
  });

  for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]] as const) {
    test(`Dashboard at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      const errors = await open(page);
      await look(page, 'body', `dashboard-${width}-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }
  for (const zoom of [1, 1.3]) {
    test(`Dashboard on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
      const errors = await open(page);
      await look(page, 'body', `dashboard-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }

  for (const [width, zoom] of [[390, 1], [360, 1.3]] as const) {
    test(`Climate devices dialog at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      const errors = await open(page);
      await page.locator('[data-widget="climate"]').getByRole('button', { name: 'Devices' }).click();
      await expect(page.getByRole('dialog', { name: 'Climate widget devices' })).toBeVisible();
      await expect(page.getByRole('dialog').getByText('Upstairs bonus room over the garage')).toBeVisible();
      await look(page, 'body', `climate-dialog-${width}-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }
  for (const zoom of [1, 1.3]) {
    test(`Climate devices dialog on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
      const errors = await open(page);
      await page.locator('[data-widget="climate"]').getByRole('button', { name: 'Devices' }).click();
      await expect(page.getByRole('dialog', { name: 'Climate widget devices' })).toBeVisible();
      await expect(page.getByRole('dialog').getByText('Upstairs bonus room over the garage')).toBeVisible();
      await look(page, 'body', `climate-dialog-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }

  for (const [width, zoom] of [[390, 1], [360, 1.3]] as const) {
    test(`Device details dialog at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      const errors = await open(page);
      await page.locator('[data-widget="device_control"]').getByText('Garage door').first().click();
      await expect(page.getByRole('dialog', { name: 'Device details' })).toBeVisible();
      await expect(page.getByText('Domain:', { exact: false }).first()).toBeVisible();
      await look(page, 'body', `device-dialog-${width}-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }
  for (const zoom of [1, 1.3]) {
    test(`Device details dialog on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
      const errors = await open(page);
      await page.locator('[data-widget="device_control"]').getByText('Garage door').first().click();
      await expect(page.getByRole('dialog', { name: 'Device details' })).toBeVisible();
      await expect(page.getByText('Domain:', { exact: false }).first()).toBeVisible();
      await look(page, 'body', `device-dialog-${zoom * 100}`.toLowerCase(), zoom, info);
      expect(errors).toEqual([]);
    });
  }
});
