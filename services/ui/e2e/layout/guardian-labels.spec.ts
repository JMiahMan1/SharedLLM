import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/** The guardian page's own area. */
const GUARDIAN_AREA = '[data-testid="guardian-page"]';

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

async function open(page: Page, child: string | null, tab?: string): Promise<Run> {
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
  if (child) {
    await page.goto(`/guardian?child=${child}`);
  } else {
    await page.goto('/guardian');
  }
  await expect(page.getByTestId('guardian-page')).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [] };
}

async function look(page: Page, run: Run, where: string, zoom: number, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  run.found.push(...(await page.evaluate(findCutText, GUARDIAN_AREA)).map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

const TABS = ['overview', 'heart', 'time', 'safety'];

test.describe('Guardian tab labels are readable', () => {
  test.describe.configure({ timeout: 180_000 });

  // Narrow phones are the hard case: 360px and 320px, and 130% text like
  // Android's font-size setting.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]]) {
    test(`no text is cut off or tiny on Guardian tabs at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      for (const tab of TABS) {
        const run = await open(page, null, tab);
        await look(page, run, `guardian ${tab} ${width} ${zoom * 100}`, zoom, info);
        done(run);
      }
    });
  }

  test('no text is cut off or tiny on Guardian tabs on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width, height } = page.viewportSize()!;
    for (const tab of TABS) {
      for (const zoom of [1, 1.3]) {
        const run = await open(page, null, tab);
        await look(page, run, `guardian ${tab} ${width} ${zoom * 100}`, zoom, height < 1000);
        done(run);
      }
    }
  });
});
