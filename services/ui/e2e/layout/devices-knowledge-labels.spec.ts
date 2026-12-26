import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockLibraryPages } from '../fixtures/libraryPagesMocks';
import { registryMocks } from '../fixtures/registryMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/** The Devices page's own area. */
const DEVICES_AREA = '[data-testid="devices-sections"]';

/** The Knowledge page's own area. */
const KNOWLEDGE_AREA = 'body';

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

async function open(page: Page, path: string, mockHomeFn: typeof mockHome, libraryPagesFn?: typeof mockLibraryPages): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHomeFn(page, 'admin');
  if (libraryPagesFn) await libraryPagesFn(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(path);
  const testid = path === '/devices' ? 'devices-page' : 'knowledge-page';
  await expect(page.getByTestId(testid)).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [] };
}

/** Enlarge, audit the whole page, then screenshot at a taller viewport. */
async function look(page: Page, run: Run, where: string, zoom: number, tall: boolean, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  run.found.push(...(await page.evaluate(findCutText, KNOWLEDGE_AREA)).map((f) => `${where}: ${f}`));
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

const VIEWPORTS = [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]];

test.describe('Devices and Knowledge readable labels', () => {
  test.describe.configure({ timeout: 180_000 });

  // Narrow phones are the hard case: 360px and 320px, and 130% text like
  // Android's font-size setting.
  for (const [width, height, zoom] of VIEWPORTS) {
    test(`no text is cut off or tiny on Devices at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      const run = await open(page, '/devices', mockHome);
      await look(page, run, `devices ${width} ${zoom * 100}`, zoom, true, info);
      done(run);
    });

    test(`no text is cut off or tiny on Knowledge at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      const run = await open(page, '/knowledge', mockHome, mockLibraryPages);
      await look(page, run, `knowledge ${width} ${zoom * 100}`, zoom, true, info);
      done(run);
    });
  }

  test('no text is cut off or tiny on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width, height } = page.viewportSize()!;
    for (const tab of ['/devices', '/knowledge']) {
      for (const zoom of [1, 1.3]) {
        if (tab === '/devices') {
          const run = await open(page, tab, mockHome);
          await look(page, run, `devices ${width} ${zoom * 100}`, zoom, height < 1000, info);
          done(run);
        } else {
          const run = await open(page, tab, mockHome, mockLibraryPages);
          await look(page, run, `knowledge ${width} ${zoom * 100}`, zoom, height < 1000, info);
          done(run);
        }
      }
    }
  });
});
