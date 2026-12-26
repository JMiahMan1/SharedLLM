import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockLibraryPages, UNBROKEN } from '../fixtures/libraryPagesMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Garden, Recipes and Bible: labels large enough to read.
 * Every text is 12 px or larger, no name is cut and nothing scrolls sideways,
 * also with Android's 130% text. All names are made up.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

const LONG_NAME = "The youngest one's hand-me-down tablet for homework and audiobooks";
const seen = new Date(Date.now() - 40 * 60_000).toISOString();
const device = (extra: Record<string, unknown>) => ({
  kind: 'phone', manufacturer: 'Examplefone', model: 'Model 7 Extra Large Edition', os_version: '14', os_build: 'UQ1A',
  app_version: '1.9.0', app_build: '42', last_seen_at: seen, first_seen_at: seen, last_ip_address: '192.0.2.9', battery: null,
  capabilities: { guard: { deviceOwner: true, guardEnabled: true, webFilterActive: false, reportedAt: seen } },
  owner_username: 'robin', owner_display_name: 'Robin', ...extra,
});
const DEVICES = {
  devices: [
    device({ device_key: 'example-tablet-0001-with-a-long-key-0123456789abcdef', kind: 'tablet', label: LONG_NAME }),
    device({ device_key: 'watch-0001', kind: 'watch', platform: 'esphome', label: 'Example wrist watch', entity_id: null, capabilities: {} }),
    device({ device_key: 'unclaimed-0001', label: UNBROKEN, owner_username: null, owner_display_name: '', capabilities: {} }),
  ],
  members: [
    { username: 'robin', display_name: 'Robin With A Long Display Name For Small Phones', device_count: 2, readable: true, reason: null },
    { username: 'sam', display_name: 'Sam', device_count: null, readable: false, reason: 'Only a parent or an admin can see the details of this device' },
  ],
  generated_at: seen,
};
const file = (name: string) => ({ name, size: 52_000, sha256: 'x', content_type: 'application/pdf', uploaded_by: 'robin', uploaded_at: seen });
const FOLDERS = {
  folders: [
    { folder: 'school', files: [file('Worksheet for the third week of the spring term, corrected version.pdf'), file(`${UNBROKEN}.pdf`)], pushed_to: ['robin'] },
    { folder: 'library', files: [], pushed_to: [] },
  ],
};
const BOOKS = { configured: true, root: '/Books', count: 1, truncated: true,
  books: [{ name: 'A long book title about a journey through the mountains - An Author With A Long Name.epub', path: '/Books/a.epub', format: 'epub', size: 2048 }] };
const AUDIT = { events: [{ at: seen, action: 'file_upload', actor: 'robin', target: `school/${UNBROKEN}.pdf`, detail: { size: 10 } }] };
const entity = (domain: string, object_id: string, name: string, extra: Record<string, unknown> = {}) => ({ domain, object_id, name, key: object_id, ...extra });
const WATCH = {
  status: 'SUCCESS', message: 'ok', service: 'esphome', detail: {
    device: { friendly_name: 'Example wrist watch', model: 'Example board', esphome_version: '2026.12.0' },
    services: ['find_watch', 'set_time', 'set_glance', 'notify', 'show_page', 'set_rotation', 'show_dlg'].map((name) => ({ name })),
    entities: [
      entity('sensor', 'battery_level', 'Battery level of the wrist watch', { state: 82, unit_of_measurement: '%' }),
      entity('text_sensor', 'long_state', 'Last message', { state: UNBROKEN }),
      entity('light', 'screen', 'Screen brightness', { state: 'ON' }),
      entity('select', 'face', 'Watch face', { options: ['Plain', 'A watch face with a very long name'], state: 'Plain' }),
      entity('number', 'timeout', 'Seconds until the screen turns off', { state: 15 }),
      entity('text', 'greeting', 'Greeting', { state: 'Hello' }),
      entity('media_player', 'speaker', 'Speaker', { state: 'idle' }),
    ],
  },
};
const RESULTS = { files: [
  { name: `${UNBROKEN}.md`, path: `/Notes/Projects/${UNBROKEN}.md`, snippet: 'A made-up line of placeholder text that runs on for a while. '.repeat(6), collection: 'nextcloud_files', score: 0.9 },
], entities: [], missions: [] };

interface Run { errors: string[]; findings: string[] }

async function openGarden(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  const answers: Record<string, unknown> = {
    '/api/mdm/devices': DEVICES, '/api/mdm/files': FOLDERS, '/api/mdm/library/books': BOOKS, '/api/mdm/audit': AUDIT,
    '/api/admin/devices/duplicates': { pairs: [] }, '/execute/esphome': WATCH, '/api/search': RESULTS,
    '/api/garden/today': { plants: [], due_count: 0 },
    '/api/garden/profile': { profile: {} },
    '/api/garden/plants': [],
    '/api/garden/locations': [],
    '/api/garden/streaks': { current_streak: 0 },
    '/api/garden/harvest-ready': { due_items: [] },
  };
  await page.route((url) => url.pathname in answers, (route) => route.fulfill({ json: answers[new URL(route.request().url()).pathname] }));
  await page.goto('/garden');
  return {};
}

async function openRecipes(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  const answers: Record<string, unknown> = {
    '/api/mdm/devices': DEVICES, '/api/mdm/files': FOLDERS, '/api/mdm/library/books': BOOKS, '/api/mdm/audit': AUDIT,
    '/api/admin/devices/duplicates': { pairs: [] }, '/execute/esphome': WATCH, '/api/search': RESULTS,
    '/api/recipes/catalog': { recipes: [{
      title: 'Grandmother\'s slow-cooked chicken and vegetable stew with herb dumplings',
      path: 'Recipes/test.md', modified: iso(-120), tags: ['dinner'], meal: 'main', proteins: ['chicken'],
      total_minutes: 45, servings: 4, calories: 520, ingredients: 9, level: 2, owner: 'parent', owner_label: 'Parent',
      can_change: true, source: 'https://recipes.example.test/a-very-long-recipe-address-for-small-screens', image: null,
      staples: ['rice'], rating: 4.5, ratings: 3, my_rating: 5, made: 6, made_by_me: 2, last_made: iso(-60 * 24 * 3),
    }, {
      title: 'Pancakes', path: 'Recipes/test2.md', modified: iso(-120), tags: ['breakfast'], meal: 'breakfast', proteins: ['vegetarian'],
      total_minutes: 20, rating: 5, ratings: 4, made: 14 },
    ], me: 'parent', is_admin: true },
    '/api/recipes/cookbook/suggestions': { suggestions: [] },
    '/api/recipes/cookbook/personal': { titles: ['Old family soup'] },
  };
  await page.route((url) => url.pathname in answers, (route) => route.fulfill({ json: answers[new URL(route.request().url()).pathname] }));
  await page.goto('/recipes');
  return {};
}

async function openBible(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  await mockBible(page);
  const answers: Record<string, unknown> = {
    '/api/mdm/devices': DEVICES, '/api/mdm/files': FOLDERS, '/api/mdm/library/books': BOOKS, '/api/mdm/audit': AUDIT,
    '/api/admin/devices/duplicates': { pairs: [] }, '/execute/esphome': WATCH, '/api/search': RESULTS,
    '/api/bible/versions': { versions: [{ code: 'tst', name: 'Test Translation', language: 'en', license_class: 'public_domain',
      rights_holder: '', installed: true, verse_count: 40, imported_at: null, editions: 0, primary: true }] },
    '/api/bible/books': { version: 'tst', books: [{ osis: 'Gen', name: 'Genesis', order: 1, chapters: 2 },
      { osis: '1Thess', name: '1 Thessalonians', order: 52, chapters: 5 }] },
    '/api/bible/passages': { version: 'tst', requested: 'Genesis 1', reference: 'Genesis 1',
      spans: [{ book: 'Gen', book_name: 'Genesis', chapter_start: 1, chapter_end: 1, verse_start: 1, verse_end: null, whole_book: false, display: 'Genesis 1' }],
      verses: Array.from({ length: 40 }, (_, i) => ({
        version: 'tst', osis: 'Gen', book_name: 'Genesis', chapter: 1, verse: i + 1, reference: `Genesis 1:${i + 1}`,
        text: `Made-up verse ${i + 1}: a long line of placeholder words so the chapter is taller than any screen it is read on, and the reader has to scroll to reach the end of it.`,
      })),
    },
    '/api/bible/state': { username: 'parent', position: { book: 'Gen', chapter: 1, verse: 1, version: 'tst' }, preferences: { reminder_time: '07:30' } },
    '/api/bible/daily': { day: new Date().toISOString().slice(0, 10), verse_of_day: { day: new Date().toISOString().slice(0, 10), day_of_year: 1, version: 'tst', scope: 'all', osis: 'Gen', book: 'Gen', chapter: 1, verse: 3, reference: 'Genesis 1:3', text: 'Made-up verse 3: a long line of placeholder words so the chapter is taller than any screen it is read on, and the reader has to scroll to reach the end of it.', context: null }, devotional: { day: new Date().toISOString().slice(0, 10), day_of_year: 1, source: 'test', skipped: [], stored: false, entry: { source: 'test', work: 'A morning reading', day_of_year: 1, kind: 'text', reference: 'Genesis 1:3', text: 'Placeholder devotional text for the day, a few sentences long so it wraps on a phone.', url: '' } }, sources: [], streaks: { read_streak_current: 3, read_streak_longest: 9, open_streak_current: 4, days_read: 20, chapters_read: 41 }, position: { book: 'Gen', chapter: 1, verse: 1, version: 'tst', reference: 'Genesis 1' }, plans: [], memory_due: 2 },
  };
  await page.route((url) => url.pathname in answers, (route) => route.fulfill({ json: answers[new URL(route.request().url()).pathname] }));
  await page.goto('/bible');
  return {};
}

const iso = (offsetMin = 0) => new Date(Date.now() + offsetMin * 60_000).toISOString();

/** Check that a specific element's text is readable (no cut text) */
function checkReadable(page: Page, selector: string, info: TestInfo) {
  const found = page.evaluate(findCutText, selector);
  return found;
}

test.describe('Garden, Recipes and Bible readable labels', () => {
  test.describe.configure({ timeout: 120_000 });

  /** Garden tab tests */
  test.describe('Garden', () => {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`Garden at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        await page.setViewportSize({ width, height: 740 });
        await openGarden(page, zoom, info);
        // Check that long names are not cut
        const found = await checkReadable(page, 'main', info);
        expect(found, found.join('\n')).toEqual([]);
        await expectNoHorizontalOverflow(page);
        const size = page.viewportSize()!;
        await page.setViewportSize({ width: size.width, height: 3600 });
        await page.waitForTimeout(200);
        await shot(page, info, `garden-${width}-${zoom * 100}`);
        await page.setViewportSize(size);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`Garden on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        await visit(page, zoom, 'garden-${zoom * 100}'.toLowerCase(), info);
      });
    }
  });

  /** Recipes tab tests */
  test.describe('Recipes', () => {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`Recipes at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        await page.setViewportSize({ width, height: 740 });
        await openRecipes(page, zoom, info);
        // Check that long recipe titles are not cut
        const found = await checkReadable(page, 'main', info);
        expect(found, found.join('\n')).toEqual([]);
        await expectNoHorizontalOverflow(page);
        const size = page.viewportSize()!;
        await page.setViewportSize({ width: size.width, height: 3600 });
        await page.waitForTimeout(200);
        await shot(page, info, `recipes-${width}-${zoom * 100}`);
        await page.setViewportSize(size);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`Recipes on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        await visit(page, zoom, 'recipes-${zoom * 100}'.toLowerCase(), info);
      });
    }
  });

  /** Bible tab tests */
  test.describe('Bible', () => {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`Bible at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        await page.setViewportSize({ width, height: 740 });
        await openBible(page, zoom, info);
        // Check that long book names are not cut
        const found = await checkReadable(page, 'main', info);
        expect(found, found.join('\n')).toEqual([]);
        await expectNoHorizontalOverflow(page);
        const size = page.viewportSize()!;
        await page.setViewportSize({ width: size.width, height: 3600 });
        await page.waitForTimeout(200);
        await shot(page, info, `bible-${width}-${zoom * 100}`);
        await page.setViewportSize(size);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`Bible on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        await visit(page, zoom, 'bible-${zoom * 100}'.toLowerCase(), info);
      });
    }
  });
});

/** Helper to visit a page with zoom */
async function visit(page: Page, zoom: number, suffix: string, info: TestInfo) {
  await page.setViewportSize({ width: 360, height: 740 });
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  await mockBible(page);
  const answers: Record<string, unknown> = {
    '/api/mdm/devices': DEVICES, '/api/mdm/files': FOLDERS, '/api/mdm/library/books': BOOKS, '/api/mdm/audit': AUDIT,
    '/api/admin/devices/duplicates': { pairs: [] }, '/execute/esphome': WATCH, '/api/search': RESULTS,
    '/api/bible/versions': { versions: [{ code: 'tst', name: 'Test Translation', language: 'en', license_class: 'public_domain',
      rights_holder: '', installed: true, verse_count: 40, imported_at: null, editions: 0, primary: true }] },
    '/api/bible/books': { version: 'tst', books: [{ osis: 'Gen', name: 'Genesis', order: 1, chapters: 2 },
      { osis: '1Thess', name: '1 Thessalonians', order: 52, chapters: 5 }] },
    '/api/bible/passages': { version: 'tst', requested: 'Genesis 1', reference: 'Genesis 1',
      spans: [{ book: 'Gen', book_name: 'Genesis', chapter_start: 1, chapter_end: 1, verse_start: 1, verse_end: null, whole_book: false, display: 'Genesis 1' }],
      verses: Array.from({ length: 40 }, (_, i) => ({
        version: 'tst', osis: 'Gen', book_name: 'Genesis', chapter: 1, verse: i + 1, reference: `Genesis 1:${i + 1}`,
        text: `Made-up verse ${i + 1}: a long line of placeholder words so the chapter is taller than any screen it is read on, and the reader has to scroll to reach the end of it.`,
      })),
    },
    '/api/garden/today': { plants: [], due_count: 0 },
    '/api/garden/profile': { profile: {} },
    '/api/garden/plants': [],
    '/api/garden/locations': [],
    '/api/garden/streaks': { current_streak: 0 },
    '/api/garden/harvest-ready': { due_items: [] },
  };
  await page.route((url) => url.pathname in answers, (route) => route.fulfill({ json: answers[new URL(route.request().url()).pathname] }));
  await page.goto('/');
  const suffixLower = suffix.toLowerCase();
  if (suffixLower.includes('garden')) await page.goto('/garden');
  if (suffixLower.includes('recipes')) await page.goto('/recipes');
  if (suffixLower.includes('bible')) await page.goto('/bible');
  await page.waitForTimeout(300);
}
