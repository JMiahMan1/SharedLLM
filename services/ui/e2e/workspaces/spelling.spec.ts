import { expect, test, type Page } from '@playwright/test';
import { enlargeText, findCutText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { mockHome } from '../fixtures/homeMocks';

// The real dictionary and the real checking: only the server is pretended.
const SPACE = {
  id: 'notes', display_name: 'Notes', local_path: 'notes', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/notes', available: true,
};

test.setTimeout(60_000);

async function openNote(page: Page, content: string) {
  const sent: string[] = [];
  page.on('request', (request) => sent.push(`${request.url()} ${request.postData() ?? ''}`));
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: [{ name: 'letter.md', path: 'letter.md', type: 'file', size: 128, mime_type: 'text/markdown' }] },
  }));
  await page.route('**/api/workspaces/files/read', (route) => route.fulfill({ json: { status: 'SUCCESS', content } }));
  await page.route('**/api/workspaces/notes/integrations', (route) => route.fulfill({
    json: { workspace_id: 'notes', alpaca: {}, curator: {}, services: [] },
  }));
  await page.goto('/workspaces?select=notes');
  const file = page.getByText('letter.md').first();
  const browse = page.getByRole('button', { name: 'Browse Files' });
  await expect(file.or(browse).first()).toBeAttached({ timeout: 20_000 });
  // A tablet held upright keeps the list of files tucked away.
  if ((page.viewportSize()?.width ?? 0) === 820) await browse.click();
  if (process.env.SNAP_DIR) await page.screenshot({ path: `${process.env.SNAP_DIR}/files-${page.viewportSize()?.width}.png` });
  await file.click();
  const actions = page.getByRole('button', { name: 'File actions' });
  const rich = page.getByRole('button', { name: 'Rich', exact: true });
  await expect(actions.or(rich).first()).toBeVisible();
  if (await actions.isVisible()) {
    await actions.click();
    await page.getByText('Switch to rich editor').click();
  } else await rich.click();
  const editor = page.locator('[contenteditable="true"]');
  await expect(editor).toBeVisible();
  return { editor, sent };
}

const marked = (page: Page, what = 'spelling') => page.evaluate((name) => [...(CSS.highlights.get(name) ?? [])].map((range) => String(range)), what);

async function tapWord(page: Page, word: string) {
  const at = await page.evaluate((wanted) => {
    const range = [...(CSS.highlights.get('spelling') ?? []), ...(CSS.highlights.get('grammar') ?? [])].find((one) => String(one) === wanted) as Range | undefined;
    range?.startContainer.parentElement?.scrollIntoView({ block: 'center' });
    const box = range?.getBoundingClientRect();
    return box && { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  }, word);
  expect(at, `${word} is underlined`).toBeTruthy();
  if (at) await page.mouse.click(at.x, at.y);
}

test('marks mistakes, puts the right word in, and undo brings the old one back', async ({ page }, info) => {
  const { editor, sent } = await openNote(page, '# A letter\n\nWe **recieve** teh parcel tomorrow.\n\nMelchizedek and `hepl` are fine.\n');
  await expect.poll(() => marked(page), { timeout: 15_000 }).toEqual(['recieve', 'teh']);
  const before = await editor.innerHTML();
  await snap(page, info, 'marked');

  await tapWord(page, 'recieve');
  const card = page.getByTestId('spelling-card');
  await expect(card.getByRole('button', { name: 'receive', exact: true })).toBeVisible();
  await expectTapTargets(card);
  await expect(card).toBeInViewport({ ratio: 1 });
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'card');
  expect(await editor.innerHTML(), 'marking and asking change nothing').toBe(before);

  await card.getByRole('button', { name: 'receive', exact: true }).click();
  await expect(card).toBeHidden();
  await expect(editor).toContainText('We receive teh parcel');
  await expect.poll(() => marked(page)).toEqual(['teh']);
  await page.keyboard.press('ControlOrMeta+z');
  await expect(editor).toContainText('We recieve teh parcel');

  expect(sent.filter((one) => /recieve/.test(one)), 'the text stays on the device').toEqual([]);
});

test('waits for the word being written, keeps my words, and can be switched off', async ({ page }) => {
  const { editor } = await openNote(page, 'Hello there.\n');
  await editor.click();
  await page.keyboard.press('ControlOrMeta+End');
  await page.keyboard.type(' we wait for grandmaw');
  await page.waitForTimeout(1500);
  expect(await marked(page), 'still being written').toEqual([]);
  await page.keyboard.type(' and tomorow it rains');
  await expect.poll(() => marked(page), { timeout: 15_000 }).toEqual(['grandmaw', 'tomorow']);

  await tapWord(page, 'grandmaw');
  await page.getByRole('button', { name: 'Add to my words' }).click();
  await expect.poll(() => marked(page)).toEqual(['tomorow']);

  const spelling = page.getByRole('switch', { name: 'Spelling help' });
  await spelling.click();
  await expect(spelling).toHaveAttribute('aria-checked', 'false');
  expect(await marked(page)).toEqual([]);
  await spelling.click();
  await expect.poll(() => marked(page)).toEqual(['tomorow']);
});

test('fits with enlarged text', async ({ page }, info) => {
  const { editor } = await openNote(page, 'The goverment is definately right.\n');
  await enlargeText(page, 1.3);
  await expect.poll(() => marked(page), { timeout: 15_000 }).toEqual(['goverment', 'definately']);
  await tapWord(page, 'definately');
  await expect(page.getByRole('button', { name: 'definitely' })).toBeVisible();
  await expect(page.getByTestId('spelling-card')).toBeInViewport({ ratio: 1 });
  await expect(editor).toBeVisible();
  // What lies under the open document and the card is meant to be covered.
  const cut = (await page.evaluate(findCutText)).filter((one) => !one.startsWith('covered by'));
  expect(cut.filter((one) => /spelling|definite|my words|this time/i.test(one))).toEqual([]);
  await snap(page, info, 'enlarged');
});

test('marks grammar too, says why, and leaves the tone and quoted words alone', async ({ page }, info) => {
  const { editor, sent } = await openNote(page, 'I could of danced \u{1F600} all night. We are gonna sing.\n\nHe have two sisters. She said "he have".\n');
  await expect.poll(() => marked(page, 'grammar'), { timeout: 30_000 }).toEqual(['could of', 'have']);
  await tapWord(page, 'could of');
  const card = page.getByTestId('spelling-card');
  await expect(card).toContainText('Use "have"');
  await expect(card.getByRole('button', { name: 'Add to my words' })).toHaveCount(0);
  await expectTapTargets(card);
  await expect(card).toBeInViewport({ ratio: 1 });
  await snap(page, info, 'grammar');
  await card.getByRole('button', { name: 'could have', exact: true }).click();
  await expect(editor).toContainText('I could have danced');
  await expect.poll(() => marked(page, 'grammar')).toEqual(['have']);
  await page.keyboard.press('ControlOrMeta+z');
  await expect(editor).toContainText('I could of danced');

  await expect.poll(() => marked(page, 'grammar')).toContain('have');
  await tapWord(page, 'have');
  await card.getByRole('button', { name: 'Leave it this time' }).click();
  await expect.poll(() => marked(page, 'grammar')).toEqual(['could of']);
  expect(sent.filter((one) => /could of/.test(one)), 'the text stays on the device').toEqual([]);
});

test('spelling goes on when the grammar file is not there', async ({ page }) => {
  await page.route('**/grammar/**', (route) => route.fulfill({ status: 404, body: '' }));
  await openNote(page, 'I could of helpd.\n');
  await expect.poll(() => marked(page), { timeout: 15_000 }).toEqual(['helpd']);
  await page.waitForTimeout(1500);
  expect(await marked(page, 'grammar')).toEqual([]);
});

test('one Save button on a phone, and it saves the last letter at once', async ({ page }) => {
  const { editor } = await openNote(page, 'Hello there.\n');
  const written: string[] = [];
  await page.route('**/api/workspaces/files/write', (route) => {
    written.push((route.request().postDataJSON() as { content: string }).content);
    return route.fulfill({ json: { status: 'SUCCESS', sha256: 'new' } });
  });
  const save = page.getByRole('button', { name: 'Save', exact: true }).filter({ visible: true });
  if ((page.viewportSize()?.width ?? 0) < 768) await expect(save).toHaveCount(1);
  await editor.click();
  await page.keyboard.press('ControlOrMeta+End');
  await page.keyboard.type(' Good.', { delay: 80 });
  await page.keyboard.type('!');
  await save.first().click();
  await expect.poll(() => written.length).toBe(1);
  expect(written[0]).toContain('Hello there. Good.!');
});
