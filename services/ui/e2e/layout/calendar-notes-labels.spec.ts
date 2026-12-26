import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockCalendarPages } from '../fixtures/calendarPagesMocks';
import { mockNotesPages } from '../fixtures/notesPagesMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The Calendar pages whose text comes from components/calendar/ with long made-up
 * names at 100 % and 130 % text: every word a person reads is at least 12 px,
 * nothing is cut off, and the page never scrolls sideways. Hermetic:
 * fixtures/calendarPagesMocks.ts answers this page and mockHome's catch-all stays
 * empty.
 */

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

async function openCalendar(page: Page): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockCalendarPages(page, {});
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(`/calendar`);
  await page.waitForLoadState('networkidle');
  return { mocks, errors, found: [] };
}

async function openNotes(page: Page): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockNotesPages(page, {});
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(`/notes`);
  await page.waitForLoadState('networkidle');
  return { mocks, errors, found: [] };
}

/** Enlarge, audit the page with findCutText on body, then screenshot. */
async function look(page: Page, run: Run, where: string, zoom: number, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  run.found.push(...(await page.evaluate(findCutText, 'body')).map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

const CALENDAR_TABS = ['day', 'week', 'agenda', 'month'];
const NOTES_SECTIONS = ['all', 'trash', 'arranging'];

test.describe('Calendar and Notes labels are readable', () => {
  test.describe.configure({ timeout: 180_000 });

  // Narrow phones are the hard case: 360px and 320px, and 130% text like
  // Android's font-size setting.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3]]) {
    test(`no text is cut off or tiny on Calendar at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      for (const tab of CALENDAR_TABS) {
        const run = await openCalendar(page);
        await look(page, run, `calendar ${tab} ${width} ${zoom * 100}`, zoom, info);
        done(run);
      }
    });
    test(`no text is cut off or tiny on Notes at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      for (const section of NOTES_SECTIONS) {
        const run = await openNotes(page);
        run.found.push(...(await page.evaluate(findCutText, 'body')).map((f) => `${section} ${width} ${zoom * 100}: ${f}`));
        await expectNoHorizontalOverflow(page);
        await shot(page, info, `notes-${section}-${width}-${zoom*100}`);
        done(run);
      }
    });
  }

  test('no text is cut off or tiny on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width, height } = page.viewportSize()!;
    for (const tab of CALENDAR_TABS) {
      for (const zoom of [1, 1.3]) {
        const run = await openCalendar(page);
        await look(page, run, `calendar ${tab} ${width} ${zoom * 100}`, zoom, info);
        done(run);
      }
    }
    for (const section of NOTES_SECTIONS) {
      for (const zoom of [1, 1.3]) {
        const run = await openNotes(page);
        run.found.push(...(await page.evaluate(findCutText, 'body')).map((f) => `notes-${section}-${width}-${zoom*100}: ${f}`));
        await expectNoHorizontalOverflow(page);
        await shot(page, info, `notes-${section}-${width}-${zoom*100}`);
        done(run);
      }
    }
  });
});
