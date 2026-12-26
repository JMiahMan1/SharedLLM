import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { findCutText } from '../fixtures/cutText';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

// "When I click on preview for PDFs nothing shows." Every kind of file must show something, or say why not.
const SPACE = {
  id: 'notes', display_name: 'Notes', local_path: 'notes', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/notes', available: true,
};
const made = (name: string) => readFileSync(`e2e/fixtures/documents/previews/${name}`);
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');
const LONG = 'a-very-long-name-for-the-plan-of-the-whole-vegetable-garden-behind-the-house-2026.pdf';

const DISK: Record<string, Buffer> = {
  [LONG]: made('letter.pdf'),
  'locked.pdf': made('locked.pdf'),
  'broken.pdf': Buffer.from('not a pdf at all'),
  'budget.csv': made('budget.csv'),
  'budget.xlsx': made('budget.xlsx'),
  'budget.ods': made('budget.ods'),
  'slides.pptx': made('slides.pptx'),
  'slides.odp': made('slides.odp'),
  'photos.zip': made('photos.zip'),
  'mystery.bin': made('mystery.bin'),
  'old-notes.txt': made('old-notes.txt'),
  'letter.docx': readFileSync('e2e/fixtures/documents/garden.docx'),
  'letter.odt': readFileSync('e2e/fixtures/documents/garden.odt'),
  'leaf.png': PNG,
  'broken.png': Buffer.from('no picture'),
  'clip.webm': readFileSync('e2e/fixtures/clip.webm'),
  'broken.mp3': Buffer.from('no sound'),
  'readme.md': Buffer.from('# Watering\n\nTwice a **week**.'),
  'timer.ts': Buffer.from('export const minutes = 5;\n'),
  'empty.txt': Buffer.from(''),
  'report.doc': Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0, 0, 0, 1, 2, 3]),
};

test.setTimeout(90_000);

async function start(page: Page, fail: { next: boolean } = { next: false }) {
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: Object.entries(DISK).map(([name, data]) => ({ name, path: name, type: 'file', size: data.length, mtime: 1_766_000_000 })) },
  }));
  await page.route('**/api/workspaces/files/read', (route) => {
    const { relative_path: name } = route.request().postDataJSON() as { relative_path: string };
    return route.fulfill({ json: { status: 'SUCCESS', content: DISK[name].toString('utf8'), size: DISK[name].length } });
  });
  await page.route('**/api/workspaces/files/raw**', (route) => {
    if (fail.next) { return route.fulfill({ status: 503, json: { detail: 'The workspace is waking up.' } }); }
    const asked = decodeURIComponent(`${route.request().url()} ${route.request().postData() ?? ''}`);
    const name = Object.keys(DISK).find((one) => asked.includes(one))!;
    return route.fulfill({ contentType: 'application/octet-stream', body: DISK[name] });
  });
  await page.route('**/api/workspaces/notes/integrations', (route) => route.fulfill({ json: { workspace_id: 'notes', alpaca: {}, curator: {}, services: [] } }));
  await page.goto('/workspaces?select=notes');
}

async function artifacts(page: Page) {
  // A bar at the side on a computer, at the bottom on a phone.
  const tab = page.getByRole('button', { name: /^Artifacts$/ }).or(page.getByRole('tab', { name: /^Artifacts$/ })).locator('visible=true').first();
  await tab.click({ timeout: 20_000 });
  await expect(page.getByRole('heading', { name: 'Artifacts' })).toBeVisible();
}

async function preview(page: Page, name: string) {
  await page.getByLabel('Search artifacts').fill(name);
  await page.getByRole('button', { name: 'Preview' }).first().click();
  const window = page.getByRole('dialog', { name });
  await expect(window).toBeVisible();
  return window;
}

/** How many different shades are really on the paper: a blank page has one. */
const inked = (page: Page, number: number) => page.locator(`[data-pdf-page="${number}"] canvas`).evaluate((el) => {
  const canvas = el as HTMLCanvasElement;
  const data = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
  let dark = 0;
  for (let i = 0; i < data.length; i += 4) if (data[i] < 100 && data[i + 3] > 200) dark += 1;
  return dark;
});

test('a PDF shows its pages, zooms, and the phone\'s back button closes it', async ({ page }) => {
  await start(page);
  await artifacts(page);
  const window = await preview(page, LONG);
  await expect(window.getByText('3 pages')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('[data-pdf-page="1"] canvas')).toBeVisible({ timeout: 20_000 });
  expect(await inked(page, 1)).toBeGreaterThan(200);
  await expectNoHorizontalOverflow(page);
  expect(await page.evaluate(findCutText)).toEqual([]);
  await snap(page, test.info(), 'preview-pdf');

  const wide = (await page.locator('[data-pdf-page="1"]').boundingBox())!.width;
  await window.getByRole('button', { name: 'Larger' }).click();
  await expect.poll(async () => (await page.locator('[data-pdf-page="1"]').boundingBox())!.width).toBeGreaterThan(wide * 1.2);
  await window.getByRole('button', { name: 'Fit to the screen' }).click();
  await page.locator('[data-pdf-page="3"]').scrollIntoViewIfNeeded();
  await expect(page.locator('[data-pdf-page="3"] canvas')).toBeVisible();
  await expect.poll(() => inked(page, 3)).toBeGreaterThan(50);

  await page.goBack();
  await expect(window).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Artifacts' })).toBeVisible();
});

test('a protected PDF asks for its password, a damaged one says so', async ({ page }) => {
  await start(page);
  await artifacts(page);
  let window = await preview(page, 'locked.pdf');
  await window.getByLabel('This PDF is protected with a password.').fill('wrong');
  await window.getByRole('button', { name: 'Open', exact: true }).click();
  await window.getByLabel('That was not the right password. Try again.').fill('garden');
  await window.getByRole('button', { name: 'Open', exact: true }).click();
  await expect(page.locator('[data-pdf-page="1"] canvas')).toBeVisible({ timeout: 20_000 });
  expect(await inked(page, 1)).toBeGreaterThan(200);
  await page.keyboard.press('Escape');
  await expect(window).toHaveCount(0);

  window = await preview(page, 'broken.pdf');
  await expect(window.getByRole('alert')).toContainText('damaged or is not a PDF');
});

const KINDS: Record<string, [string, string | RegExp][]> = {
  'tables, slides and archives': [
    ['budget.csv', 'Fence repair'], ['budget.xlsx', 'Fence repair'], ['budget.ods', 'Fence repair'],
    ['slides.pptx', 'Three days by the lake'], ['slides.odp', 'What to bring'], ['photos.zip', 'summer/list of pictures.txt'],
  ],
  'texts and code': [
    ['old-notes.txt', 'Grüße aus dem Garten, café at noon.'], ['letter.docx', 'There is soup.'], ['letter.odt', 'There is soup.'],
    ['readme.md', 'Twice a week.'], ['timer.ts', 'export const minutes = 5;'],
  ],
  'files that can not be shown': [
    ['mystery.bin', 'no words or pictures to show'], ['empty.txt', 'This file is empty.'], ['report.doc', 'old Office file'],
    ['broken.png', 'damaged or empty'], ['broken.mp3', 'can not be played here'],
  ],
};

for (const [kind, files] of Object.entries(KINDS)) {
  test(`shows what is in it or says why it can not: ${kind}`, async ({ page }) => {
    await start(page);
    await artifacts(page);
    for (const [name, wanted] of files) {
      const window = await preview(page, name);
      await expect(window.getByText(wanted).first(), name).toBeVisible({ timeout: 20_000 });
      await expect(window.getByRole('button', { name: 'Download' })).toBeEnabled();
      await expectNoHorizontalOverflow(page);
      await snap(page, test.info(), `preview-${name.replace('.', '-')}`);
      await window.getByRole('button', { name: 'Close dialog' }).click();
      await expect(window).toHaveCount(0);
      await expect.poll(() => page.evaluate(() => Boolean((history.state as { backCloses?: boolean } | null)?.backCloses))).toBe(false);
    }
  });
}

test('pictures and films are shown', async ({ page }) => {
  await start(page);
  await artifacts(page);
  let window = await preview(page, 'leaf.png');
  await expect.poll(() => window.getByRole('img', { name: 'leaf.png' }).evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBe(1);
  await page.keyboard.press('Escape');
  await expect(window).toHaveCount(0);
  window = await preview(page, 'clip.webm');
  await expect(window.locator('video')).toBeVisible();
});

test('a file that could not be fetched can be tried again', async ({ page }) => {
  const fail = { next: true };
  await start(page, fail);
  await artifacts(page);
  const window = await preview(page, 'budget.csv');
  await expect(window.getByRole('alert')).toContainText('The workspace is waking up.');
  fail.next = false;
  await window.getByRole('button', { name: 'Try again' }).click();
  await expect(window.getByText('Fence repair')).toBeVisible();
});

test('in the editor code opens as words and a file that is no text can not be damaged', async ({ page }) => {
  await start(page);
  await artifacts(page);
  const edit = async (name: string) => {
    await page.getByLabel('Search artifacts').fill(name);
    await page.getByRole('button', { name: 'Open in Editor' }).first().click();
  };
  await edit('mystery.bin');
  await expect(page.getByText('no words or pictures to show').locator('visible=true')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.monaco-editor')).toHaveCount(0);
  await artifacts(page);
  await edit('timer.ts');
  await expect(page.locator('video')).toHaveCount(0);
  await expect(page.getByText(/minutes/).locator('visible=true').first()).toBeVisible({ timeout: 20_000 });
  await artifacts(page);
  await edit(LONG);
  await expect(page.locator('[data-pdf-page="1"] canvas')).toBeVisible({ timeout: 20_000 });
  expect(await inked(page, 1)).toBeGreaterThan(200);
  await expectNoHorizontalOverflow(page);
  // A long file name leaves room for every button of the phone's bar.
  for (const tab of await page.getByRole('tablist', { name: 'Workspace views' }).getByRole('tab').all()) {
    if (!(await tab.isVisible())) continue;
    const box = (await tab.boundingBox())!;
    expect(box.width).toBeGreaterThanOrEqual(44);
    expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
  }
  await snap(page, test.info(), 'editor-pdf');
});
