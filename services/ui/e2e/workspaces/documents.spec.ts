import { readFileSync, writeFileSync } from 'node:fs';
import { expect, test, type Locator, type Page } from '@playwright/test';
import JSZip from 'jszip';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

// Made-up documents, written by LibreOffice: a heading with a bookmark, bold, a link, a footnote, a page number,
// lists (one inside the other), a table and a picture.
const SPACE = {
  id: 'notes', display_name: 'Notes', local_path: 'notes', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/notes', available: true,
};
const file = (name: string) => readFileSync(`e2e/fixtures/documents/${name}`);

test.setTimeout(60_000);

async function start(page: Page) {
  const disk = new Map<string, Buffer>([['garden.docx', file('garden.docx')], ['garden.odt', file('garden.odt')]]);
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: [...disk.keys(), 'list.txt'].map((name) => ({ name, path: name, type: 'file', size: 128 })) },
  }));
  await page.route('**/api/workspaces/files/read', (route) => route.fulfill({ json: { status: 'SUCCESS', content: 'milk' } }));
  await page.route('**/api/workspaces/files/raw**', (route) => {
    const asked = `${route.request().url()} ${route.request().postData() ?? ''}`;
    const name = [...disk.keys()].find((one) => asked.includes(one))!;
    return route.fulfill({ contentType: 'application/octet-stream', body: disk.get(name) });
  });
  await page.route('**/api/workspaces/files/write', (route) => {
    const sent = route.request().postDataJSON() as { relative_path: string; content_base64: string };
    disk.set(sent.relative_path, Buffer.from(sent.content_base64, 'base64'));
    return route.fulfill({ json: { status: 'SUCCESS' } });
  });
  await page.route('**/api/workspaces/notes/integrations', (route) => route.fulfill({ json: { workspace_id: 'notes', alpaca: {}, curator: {}, services: [] } }));
  await page.goto('/workspaces?select=notes');
  return disk;
}

/** On a phone the list of files is its own page. */
async function showFiles(page: Page) {
  const width = page.viewportSize()?.width ?? 0;
  if (width < 768) await page.getByRole('button', { name: /Files/ }).locator('visible=true').first().click();
  // A tablet held upright keeps the list tucked away.
  else if (width === 820) await page.getByRole('button', { name: /^(Explorer|Files)$/ }).locator('visible=true').first().click();
}

async function open(page: Page, name: string): Promise<Locator> {
  const text = page.getByRole('textbox', { name });
  // A workspace opens with the files that were open before.
  await expect(page.getByText(name).or(page.getByRole('button', { name: 'Browse Files' })).first()).toBeAttached({ timeout: 20_000 });
  if (await text.isVisible()) return text;
  const entry = page.getByText(name).locator('visible=true').first();
  const browse = page.getByRole('button', { name: 'Browse Files' });
  if (!(await entry.isVisible())) await browse.first().click();
  await entry.click();
  if (!name.endsWith('.txt')) await expect(text).toContainText('There is soup.');
  return text;
}

/** Put the cursor behind some words. */
async function after(text: Locator, words: string) {
  await text.evaluate((root, wanted) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const at = walker.currentNode.textContent!.indexOf(wanted);
      if (at < 0) continue;
      (root as HTMLElement).focus();
      getSelection()!.collapse(walker.currentNode, at + wanted.length);
      return;
    }
    throw new Error(`"${wanted}" is not in the text`);
  }, words);
}

async function mark(text: Locator, words: string) {
  await after(text, words);
  await text.evaluate((_, length) => {
    const { focusNode, focusOffset } = getSelection()!;
    getSelection()!.setBaseAndExtent(focusNode!, focusOffset - length, focusNode!, focusOffset);
  }, words.length);
}

const save = async (page: Page) => {
  await page.getByRole('button', { name: 'Save', exact: true }).locator('visible=true').click();
  await expect(page.getByText(/^Saved garden/).first()).toBeVisible();
};

for (const [name, part] of [['garden.docx', 'word/document.xml'], ['garden.odt', 'content.xml']]) {
  test(`${name}: what was not touched stays exactly as it was`, async ({ page }, info) => {
    const disk = await start(page);
    const before = await JSZip.loadAsync(disk.get(name)!);
    const text = await open(page, name);

    // Everything is there to see.
    await expect(text.locator('h1')).toHaveText('Garden day');
    await expect(text.locator('td')).toHaveText(['Who', 'Brings', 'Ann', 'Cake']);
    await expect(text.locator('ul > li')).toHaveCount(3);
    await expect(text.locator('ol > li')).toHaveText(['Dig', 'Plant']);
    await expect(text.locator('a')).toHaveAttribute('href', 'https://example.com/garden');
    await expect.poll(() => text.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(60);
    await expect(text.getByText('really', { exact: true })).toHaveCSS('font-weight', '700');
    await expect(text.locator('[data-label="Footnote"]')).toBeVisible();
    await expectNoHorizontalOverflow(page);
    await snap(page, info, `document-${name.split('.')[1]}`);

    // One word more in one line.
    await after(text, 'There is');
    await page.keyboard.type(' hot');
    await save(page);
    const saved = await JSZip.loadAsync(disk.get(name)!);
    expect(Object.keys(saved.files).sort()).toEqual(Object.keys(before.files).filter((one) => !before.files[one].dir).sort());
    for (const other of Object.keys(saved.files).filter((one) => one !== part)) {
      expect(await saved.file(other)!.async('base64'), other).toBe(await before.file(other)!.async('base64'));
    }
    const plain = (xml: string) => xml.replace(/&apos;/g, "'").replace(/^<\?xml[^>]*>\s*/, '').replace(/ xmlns:\w+="[^"]*"/g, '').replace(/<([\w:]+)([^<>]*)><\/\1>/g, '<$1$2/>').replace(/\s*\/>/g, '/>');
    const now = plain(await saved.file(part)!.async('string'));
    expect(now).toContain('There is hot soup.');
    expect(now.replace(' hot', '')).toBe(plain(await before.file(part)!.async('string')));
  });

  test(`${name}: lines, points, headings, bold and cells are written the way the file wants it`, async ({ page }) => {
    const disk = await start(page);
    const text = await open(page, name);
    await after(text, 'Gloves');
    await page.keyboard.press('Enter');
    await page.keyboard.type('Water');
    await after(text, 'Cake');
    await page.keyboard.type(' and tea');
    await mark(text, 'evrybody');
    await page.keyboard.type('everybody');
    await mark(text, 'first');
    await page.locator('button[title^="Bold"]:visible').click();
    await after(text, 'There is soup.');
    await page.keyboard.press('Enter');
    await page.keyboard.type('Songs');
    await page.locator('select[title="Paragraph style"]:visible').selectOption('3');
    await save(page);

    writeFileSync(test.info().outputPath(`saved-${name}`), disk.get(name)!);
    const xml = await (await JSZip.loadAsync(disk.get(name)!)).file(part)!.async('string');
    const document = await page.evaluate(({ source, word }) => {
      const doc = new DOMParser().parseFromString(source, 'text/xml');
      const paragraphs = [...doc.getElementsByTagName('*')].filter((el) => el.localName === 'p' || el.localName === 'h');
      const having = (words: string) => paragraphs.find((el) => el.textContent!.includes(words))!;
      const bold = (el: Element) => [...el.getElementsByTagName('*')].filter((one) => one.localName === (word ? 'r' : 'span')
        && (word ? one.getElementsByTagName('w:b').length : one.getAttribute('text:style-name'))).map((one) => one.textContent);
      return {
        error: doc.getElementsByTagName('parsererror').length,
        water: word ? having('Water').getElementsByTagName('w:numId')[0]?.getAttribute('w:val') === having('Rake').getElementsByTagName('w:numId')[0]?.getAttribute('w:val')
          : having('Water').parentElement!.localName === 'list-item' && having('Water').parentElement!.parentElement === having('Rake').parentElement!.parentElement,
        cell: having('Cake').parentElement!.localName + having('Cake').textContent,
        line: having('everybody').textContent,
        bold: bold(having('everybody')),
        songs: word ? having('Songs').getElementsByTagName('w:pStyle')[0]?.getAttribute('w:val') : `${having('Songs').localName}${having('Songs').getAttribute('text:outline-level')}`,
        soup: having('There is soup').textContent,
      };
    }, { source: xml, word: name.endsWith('.docx') });
    expect(document).toMatchObject({
      error: 0, water: true, cell: name.endsWith('.docx') ? 'tcCake and tea' : 'table-cellCake and tea', songs: name.endsWith('.docx') ? 'Heading3' : 'h3', soup: 'There is soup.',
    });
    expect(document.line).toContain('hope that everybody comes to the garden page first.');
    expect(document.bold).toEqual(expect.arrayContaining(['really', 'first']));

    // Opened again it looks the same.
    await page.goto('/workspaces?select=notes');
    // The workspace opens it by itself, as it was open before.
    const again = page.getByRole('textbox', { name });
    await expect(again).toBeVisible({ timeout: 20_000 });
    await expect(again.locator('h3')).toHaveText('Songs');
    await expect(again.locator('ul > li').last()).toHaveText('Water');
    await expect(again.getByText('first', { exact: true })).toHaveCSS('font-weight', '700');
    await expect.poll(() => again.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(60);
  });
}

test('unsaved words survive another tab and another page', async ({ page }) => {
  const disk = await start(page);
  const text = await open(page, 'garden.docx');
  await after(text, 'There is soup.');
  await page.keyboard.type(' And bread.');
  await showFiles(page);
  await open(page, 'list.txt');
  await expect(text).toBeHidden();
  await showFiles(page);
  await expect(await open(page, 'garden.docx')).toContainText('There is soup. And bread.');

  // Close the workspace, and open it again.
  await page.getByRole('button', { name: 'Close', exact: true }).locator('visible=true').first().click();
  await expect(page.getByRole('textbox', { name: 'garden.docx' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Open Notes' }).first().click();
  await expect(page.getByText('Your unsaved changes are back.')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('textbox', { name: 'garden.docx' })).toContainText('And bread.');
  await save(page);
  const xml = await (await JSZip.loadAsync(disk.get('garden.docx')!)).file('word/document.xml')!.async('string');
  expect(xml).toContain('There is soup. And bread.');
});

test('the file chosen last is the one in front, also when an earlier one loads slowly', async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 1000, 'needs the list next to the files');
  await start(page);
  let answer = () => {};
  const until = new Promise<void>((done) => { answer = done; });
  await page.route('**/api/workspaces/files/read', async (route) => {
    await until;
    await route.fulfill({ json: { status: 'SUCCESS', content: 'milk' } });
  });
  await page.getByText('list.txt').first().click();
  const text = await open(page, 'garden.odt');
  answer();
  await expect(page.getByText('list.txt', { exact: true })).toHaveCount(2);
  await expect(text).toBeVisible();
});
