import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { LONG_NOTE_TITLE, mockLibraryPages } from '../fixtures/libraryPagesMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Every view of the Calendar (with its sources panel and an open event) and
 * every shelf of Notes (with an open note), filled with long made-up names:
 * text is 12 px or larger, nothing is cut off and nothing scrolls sideways,
 * also with 130% text.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

async function start(page: Page, mock: (page: Page) => Promise<unknown>): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mock(page);
  return errors;
}

async function look(page: Page, scope: string, where: string, zoom: number, info: TestInfo): Promise<string[]> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)].map((f) => `${where}: ${f}`);
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 2400 });
  await page.waitForTimeout(150);
  await shot(page, info, where);
  await page.setViewportSize(size);
  return found;
}

async function calendar(page: Page, zoom: number, info: TestInfo) {
  // A Sunday, so that the week on screen holds every event of the coming days, whatever day the test runs.
  const today = new Date(2026, 9, 25, 12, 0, 0);
  await page.clock.setFixedTime(today);
  const errors = await start(page, (p) => mockFamilyPages(p, { today }));
  const found: string[] = [];
  const views = page.getByRole('group', { name: 'Calendar view' });
  for (const view of ['Agenda', 'Day', 'Week', 'Month']) {
    await page.goto('/calendar');
    const button = views.getByRole('button', { name: view, exact: true });
    await button.click();
    await expect(button).toHaveAttribute('aria-pressed', 'true');
    if (view !== 'Month') await expect(page.getByText(/Soccer practice/).filter({ visible: true }).first()).toBeVisible();
    found.push(...await look(page, 'main', `calendar-${view.toLowerCase()}-${zoom * 100}`, zoom, info));
  }
  await page.goto('/calendar');
  await page.getByRole('button', { name: 'Sources' }).click();
  found.push(...await look(page, 'main', `calendar-sources-${zoom * 100}`, zoom, info));
  await page.goto('/calendar');
  await page.getByText(/Soccer practice/).filter({ visible: true }).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  found.push(...await look(page, '[role="dialog"]', `calendar-event-${zoom * 100}`, zoom, info));
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
}

/** Library notes, with one more on the archive shelf and one in the trash. */
async function mockNotes(page: Page) {
  await mockLibraryPages(page);
  await page.route('**/api/communication/notes/list', async (route) => {
    const more = ['Archive', 'Trash'].map((shelf) => ({
      title: `${shelf}: ${LONG_NOTE_TITLE}`, path: `Notes/${shelf}/${LONG_NOTE_TITLE}.md`, size: 90,
      modified: new Date().toISOString(), content: `# ${shelf}\nCategory: Notes\n\nKept for later. #home`,
    }));
    await route.fulfill({ json: { status: 'SUCCESS', message: 'Notes listed', detail: { directories: ['Notes'], notes: [
      { title: LONG_NOTE_TITLE, path: `Notes/${LONG_NOTE_TITLE}.md`, size: 90, modified: new Date().toISOString(),
        content: `# ${LONG_NOTE_TITLE}\nCategory: Notes\n\n- [ ] Milk\n- [x] Apples\n\n#shopping #a-rather-long-label-for-a-note` },
      ...more,
    ] } } });
  });
}

async function notes(page: Page, zoom: number, info: TestInfo) {
  const errors = await start(page, mockNotes);
  const found: string[] = [];
  for (const shelf of ['Notes', 'Archive', 'Trash']) {
    await page.goto('/notes');
    await page.locator('main').getByRole('button', { name: new RegExp(`^${shelf}\\b`) }).first().click();
    await expect(page.getByTestId('note-card')).toHaveCount(1);
    found.push(...await look(page, 'main', `notes-${shelf.toLowerCase()}-${zoom * 100}`, zoom, info));
  }
  await page.goto('/notes');
  await page.getByTestId('note-card').first().getByText(LONG_NOTE_TITLE).first().click();
  await expect(page.getByTestId('note-editor')).toBeVisible();
  found.push(...await look(page, '[data-testid="note-editor"]', `notes-open-${zoom * 100}`, zoom, info));
  for (const panel of ['Share', 'Remind me', 'History']) {
    const button = page.getByTestId('note-editor').locator('button[aria-pressed]', { hasText: panel }).first();
    await button.click();
    found.push(...await look(page, '[data-testid="note-editor"]', `notes-${panel.toLowerCase().replace(' ', '-')}-${zoom * 100}`, 1, info));
    await button.click();
  }
  expect(found, found.join('\n')).toEqual([]);
  expect(errors).toEqual([]);
}

test.describe('Calendar and Notes readable labels', () => {
  test.describe.configure({ timeout: 180_000 });
  for (const [name, visit] of [['Calendar', calendar], ['Notes', notes]] as const) {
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
