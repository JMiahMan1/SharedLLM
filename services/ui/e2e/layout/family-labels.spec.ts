import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCutText, enlargeText, findCollisions } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/** The Family page's own area: the app shell around it (bottom nav, header) is audited by its own tests. */
const FAMILY_AREA = '[data-testid="family-page"]';

/**
 * The Family hub's tabs whose text comes from components/family/ (calls,
 * announce, games, create) with long made-up names at 100% and 130% text:
 * every word a person reads is at least 12px, nothing is cut off, and the
 * page never scrolls sideways. The chat tab's own list still cuts previews --
 * tracked separately in docs/PENDING_TASKS.md. Hermetic:
 * fixtures/familyPagesMocks.ts answers these pages and mockHome's catch-all
 * stays empty.
 */

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

async function open(page: Page, tab: string): Promise<Run> {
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
  await page.goto(`/family?tab=${tab}`);
  await expect(page.getByTestId('family-page')).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [] };
}

/** Enlarge, audit the whole page, then screenshot at a taller viewport so the tab's content is not lost to the fold. */
async function look(page: Page, run: Run, where: string, zoom: number, tall: boolean, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  run.found.push(...([...await page.evaluate(findCutText, FAMILY_AREA), ...await page.evaluate(findCollisions, FAMILY_AREA)]).map((f) => `${where}: ${f}`));
  // The tiles' heading, value and detail stand on lines of their own, not run together ("0/1 doneFeed the hens").
  const runTogether = await page.evaluate((area) => [...document.querySelectorAll<HTMLElement>(`${area} span`)]
    .filter((el) => el.checkVisibility() && getComputedStyle(el).display === 'inline' && el.previousElementSibling?.tagName === 'SPAN' && /\w$/.test(el.previousElementSibling.textContent ?? '') && el.previousSibling === el.previousElementSibling && /^\w/.test(el.textContent ?? '') && /^(block|inline)$/.test(getComputedStyle(el.parentElement!).display) && getComputedStyle(el.previousElementSibling).display === 'inline')
    .map((el) => `run together: "${el.previousElementSibling!.textContent} | ${el.textContent}"`), FAMILY_AREA);
  run.found.push(...runTogether.map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  if (tall) {
    const { width, height: originalHeight } = page.viewportSize()!;
    await page.setViewportSize({ width, height: 2400 });
    await page.waitForTimeout(150);
    await shot(page, info, where.replace(/\W+/g, '-'));
    await page.setViewportSize({ width, height: originalHeight });
  } else {
    await shot(page, info, where.replace(/\W+/g, '-'));
  }
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

const TABS = ['calls', 'announce', 'games', 'create'];

test.describe('Family tab labels are readable', () => {
  test.describe.configure({ timeout: 180_000 });

  // Narrow phones are the hard case: 360px and 320px, and 130% text like
  // Android's font-size setting.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]]) {
    test(`no text is cut off or tiny on the Family tabs at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      for (const tab of TABS) {
        const run = await open(page, tab);
        await look(page, run, `family ${tab} ${width} ${zoom * 100}`, zoom, true, info);
        done(run);
      }
    });
  }

  test('no text is cut off or tiny on the Family tabs on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width, height } = page.viewportSize()!;
    for (const tab of TABS) {
      for (const zoom of [1, 1.3]) {
        const run = await open(page, tab);
        await look(page, run, `family ${tab} ${width} ${zoom * 100}`, zoom, height < 1000, info);
        done(run);
      }
    }
  });
});
