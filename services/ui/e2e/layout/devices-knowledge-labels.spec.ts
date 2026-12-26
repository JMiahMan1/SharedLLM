import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockLibraryPages, UNBROKEN } from '../fixtures/libraryPagesMocks';
import { findCutText, enlargeText, findCollisions } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Devices (the Family tab, with a phone, a computer and an ESPHome watch that
 * answered) and Knowledge (search results, files, an open lesson): every text
 * is 12 px or larger, no name is cut and nothing scrolls sideways, also with
 * Android's 130% text. All names are made up.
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

async function open(page: Page, path: string): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  const answers: Record<string, unknown> = {
    '/api/mdm/devices': DEVICES, '/api/mdm/files': FOLDERS, '/api/mdm/library/books': BOOKS, '/api/mdm/audit': AUDIT,
    '/api/admin/devices/duplicates': { pairs: [] }, '/execute/esphome': WATCH, '/api/search': RESULTS,
  };
  await page.route((url) => url.pathname in answers, (route) => route.fulfill({ json: answers[new URL(route.request().url()).pathname] }));
  await page.goto(path);
  return errors;
}

async function look(page: Page, scope: string, where: string, zoom: number, info: TestInfo) {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3600 });
  await page.waitForTimeout(200);
  // Measured with the whole page on the screen: the bottom bar always covers a line of a page that scrolls.
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)];
  await shot(page, info, where);
  await page.setViewportSize(size);
  expect(found, found.join('\n')).toEqual([]);
}

async function devices(page: Page, zoom: number, where: string, info: TestInfo) {
  const errors = await open(page, '/devices#devices-family');
  await expect(page.getByText(LONG_NAME, { exact: true })).toBeVisible();
  await page.getByTestId('mdm-esphome-probe-watch-0001').click();
  await expect(page.getByTestId('mdm-esphome-telemetry-watch-0001')).toBeVisible();
  await expect(page.getByTestId('mdm-esphome-entities-watch-0001')).toBeVisible();
  await expect(page.getByText(`${UNBROKEN}.pdf`, { exact: true })).toBeVisible();
  await look(page, '#devices-tab-family', where, zoom, info);
  expect(errors).toEqual([]);
}

async function knowledge(page: Page, zoom: number, where: string, info: TestInfo) {
  const errors = await open(page, '/knowledge');
  await expect(page.getByText('RAG Status')).toBeVisible();
  await page.getByPlaceholder(/search/i).and(page.locator('main form input')).first().fill('text');
  await page.keyboard.press('Enter');
  await expect(page.getByText(`${UNBROKEN}.md`, { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: /\d+ lessons?/ }).first().click();
  await look(page, 'main', where, zoom, info);
  // The table hides what is wider than its column: each file's button must end inside its cell.
  const over = await page.locator('table td button').evaluateAll((all) => all.filter((b) => {
    const cell = b.closest('td')!.getBoundingClientRect();
    return b.getBoundingClientRect().right > cell.right + 1;
  }).map((b) => b.textContent));
  expect(over, 'buttons that leave their cell').toEqual([]);
  expect(errors).toEqual([]);
}

test.describe('Devices and Knowledge readable labels', () => {
  test.describe.configure({ timeout: 120_000 });
  for (const [name, visit] of [['Devices', devices], ['Knowledge', knowledge]] as const) {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`${name} at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
        await page.setViewportSize({ width, height: 740 });
        await visit(page, zoom, `${name}-${width}-${zoom * 100}`.toLowerCase(), info);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`${name} on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
        await visit(page, zoom, `${name}-${zoom * 100}`.toLowerCase(), info);
      });
    }
  }
});
