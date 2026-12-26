import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/** Wander's own area: the app shell around it (header, bottom bar) has its own tests.
 * The desktop root carries data-testid="wander-page"; the phone layout's root
 * does not, so the shell's `main` (which holds only the routed page) stands in. */
const WANDER_AREA = '[data-testid="wander-page"]';
const PHONE_AREA = 'main';

/** The selector of the page's own area, whichever layout is showing. */
async function areaScope(page: Page): Promise<string> {
  return (await page.getByTestId('wander-page').count()) ? WANDER_AREA : PHONE_AREA;
}

/** Wait for Wander to load.
 * On phone the root div has no data-testid; wait for the map layer.
 * On desktop the root div has data-testid="wander-page". */
async function open(page: Page): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page, {});
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto('/wander');
  try {
    await expect(page.getByTestId('wander-map-layer')).toBeVisible();
  } catch {
    await expect(page.getByTestId('wander-page')).toBeVisible();
  }
  await expect(page.getByTestId('trip-card').first()).toBeVisible();
  return { mocks, errors, found: [] };
}

/** Enlarge the text, measure the page (or the open dialog), and photograph it. */
async function look(page: Page, run: Run, where: string, zoom: number, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  run.found.push(...(await page.evaluate(findCutText, await areaScope(page))).map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

/** A sheet rises above the page; audit it on its own, then close it. */
async function sheet(page: Page, run: Run, where: string, zoom: number, info: TestInfo, close: () => Promise<void>): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  run.found.push(...(await page.evaluate(findCutText)).map((f) => `${where}: ${f}`));
  await shot(page, info, where.replace(/\W+/g, '-'));
  await close();
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

/**
 * The page itself plus each thing that opens over it: the trips list with its
 * day/week/month/year choices, the two trip sheets, the Places form and a
 * person's card.
 */
async function everyPart(page: Page, run: Run, label: string, zoom: number, info: TestInfo): Promise<void> {
  await look(page, run, `${label} page`, zoom, info);

  const area = page.locator(await areaScope(page));
  await expectTapTargets(area.locator('button:visible, a[href]:visible, input:visible, select:visible'));

  // The trips list, grouped four ways.
  const all = page.getByTestId('see-all-trips');
  if (await all.isVisible()) {
    await all.click();
    await expect(page.getByTestId('all-trips')).toBeVisible();
    await look(page, run, `${label} trips all`, zoom, info);
    for (const period of ['Family trips', 'My trips']) {
      await page.getByRole('button', { name: period }).click();
      await look(page, run, `${label} trips ${period}`, zoom, info);
    }
    for (const period of ['Day', 'Week', 'Month', 'Year']) {
      const radio = page.getByRole('radio', { name: period, exact: true });
      if (await radio.isVisible()) {
        await radio.click();
        await look(page, run, `${label} trips by ${period}`, zoom, info);
      }
    }
    await page.getByRole('button', { name: 'Back to Wander' }).click();
    await expect(page.getByTestId('all-trips')).toHaveCount(0);
  }

  // A trip's edit sheet and its share sheet.
  const edit = page.getByRole('button', { name: /Edit Vehicle & Fuel|Edit Activity/ }).first();
  if (await edit.isVisible().catch(() => false)) {
    await edit.click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await sheet(page, run, `${label} trip edit`, zoom, info, async () => {
      await page.getByRole('dialog').getByRole('button', { name: /Cancel|Close/i }).first().click();
      await expect(page.getByRole('dialog')).toHaveCount(0);
    });
  }
  const share = page.getByRole('button', { name: 'Share', exact: true }).first();
  if (await share.isVisible().catch(() => false)) {
    await share.click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await sheet(page, run, `${label} trip share`, zoom, info, async () => {
      await page.getByRole('dialog').getByRole('button', { name: /Cancel|Close/i }).first().click();
      await expect(page.getByRole('dialog')).toHaveCount(0);
    });
  }

  // The Places panel, with its new-place form open.
  const places = page.getByTestId('places-panel');
  if (await places.count()) {
    await places.scrollIntoViewIfNeeded();
    const add = page.getByTestId('add-place');
    if (await add.isVisible()) {
      await add.click();
      await expect(page.getByTestId('place-form')).toBeVisible();
      await look(page, run, `${label} place form`, zoom, info);
      await page.getByTestId('place-form').getByRole('button', { name: 'Close' }).click();
      await expect(page.getByTestId('place-form')).toHaveCount(0);
    }
  }

  // A person's card, raised from the family list.
  const row = page.getByTestId('member-row-sky');
  if (await row.count()) {
    await row.click();
    await expect(page.getByTestId('person-card')).toBeVisible();
    await page.getByTestId('person-card').scrollIntoViewIfNeeded();
    await look(page, run, `${label} person card`, zoom, info);
  }
}

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

test.describe('Wander labels are readable', () => {
  test.describe.configure({ timeout: 240_000 });

  // Narrow phones are the hard case: 360px and 320px, and 130% text like
  // Android's font-size setting.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]]) {
    test(`no text is cut off or tiny on Wander at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      const run = await open(page);
      await everyPart(page, run, `wander ${width} ${zoom * 100}`, zoom, info);
      done(run);
    });
  }

  test('no text is cut off or tiny on Wander on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width } = page.viewportSize()!;
    for (const zoom of [1, 1.3]) {
      const run = await open(page);
      await everyPart(page, run, `wander ${width} ${zoom * 100}`, zoom, info);
      done(run);
    }
  });
});