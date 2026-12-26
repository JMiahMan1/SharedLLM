import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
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
  page.setDefaultTimeout(15_000);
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

async function measure(page: Page, run: Run, where: string, scope: string): Promise<void> {
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)];
  run.found.push(...found.map((f) => `${where}: ${f}`));
}

/** Enlarge the text, measure the page (or the open dialog), and photograph it. */
async function look(page: Page, run: Run, where: string, zoom: number, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await measure(page, run, where, await areaScope(page));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

/** A sheet rises above the page; audit it on its own, then close it. */
async function sheet(page: Page, run: Run, where: string, zoom: number, info: TestInfo, close: () => Promise<void>): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await measure(page, run, where, '[role="dialog"]');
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
  await page.getByTestId('see-all-trips').click();
  await expect(page.getByTestId('all-trips')).toBeVisible();
  await look(page, run, `${label} trips all`, zoom, info);
  for (const whose of ['Family trips', 'My trips']) {
    await page.getByRole('button', { name: whose }).click();
    await look(page, run, `${label} trips ${whose}`, zoom, info);
  }
  for (const period of ['day', 'week', 'month', 'year']) {
    await page.getByRole('radio', { name: period, exact: true }).click();
    await look(page, run, `${label} trips by ${period}`, zoom, info);
  }
  await page.getByRole('button', { name: 'Back to Wander' }).click();
  await expect(page.getByTestId('all-trips')).toHaveCount(0);

  // A trip's edit sheet and its share sheet.
  for (const [what, button] of [['edit', /Edit Vehicle & Fuel|Edit Activity/], ['share', /^Share$/]] as const) {
    await page.getByRole('button', { name: button }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await sheet(page, run, `${label} trip ${what}`, zoom, info, async () => {
      await dialog.getByRole('button', { name: /Cancel|Close/i }).first().click();
      await expect(dialog).toHaveCount(0);
    });
  }

  // The places, with the form for a new one open.
  await page.getByTestId('add-place').click();
  const form = page.getByTestId('place-form');
  await expect(form).toBeVisible();
  await look(page, run, `${label} place form`, zoom, info);
  await form.getByRole('button', { name: 'Close' }).click();
  await expect(form).toHaveCount(0);

  // A person's card, raised from the family list.
  await page.getByTestId(/^member-(row|card)-sky$/).first().click();
  await expect(page.getByTestId('person-card')).toBeVisible();
  await page.getByTestId('person-card').scrollIntoViewIfNeeded();
  await look(page, run, `${label} person card`, zoom, info);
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