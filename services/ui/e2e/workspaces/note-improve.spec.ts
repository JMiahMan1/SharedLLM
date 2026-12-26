import { expect, test, type Page } from '@playwright/test';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { mockHome } from '../fixtures/homeMocks';

// Made-up test data
const SPACE = {
  id: 'notes', display_name: 'Notes', local_path: 'notes', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/notes', available: true,
};

test.setTimeout(60_000);

async function openRichNote(page: Page, content: string) {
  const sent: string[] = [];
  page.on('request', (request) => sent.push(`${request.url()} ${request.postData() ?? ''}`));
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: [{ name: 'note.md', path: 'note.md', type: 'file', size: 128, mime_type: 'text/markdown' }] },
  }));
  await page.route('**/api/workspaces/files/read', (route) => route.fulfill({ json: { status: 'SUCCESS', content } }));
  await page.route('**/api/workspaces/notes/integrations', (route) => route.fulfill({
    json: { workspace_id: 'notes', alpaca: {}, curator: {}, services: [] },
  }));
  await page.goto('/workspaces?select=notes');
  const file = page.getByText('note.md').first();
  const browse = page.getByRole('button', { name: 'Browse Files' });
  await expect(file.or(browse).first()).toBeAttached({ timeout: 20_000 });
  // A tablet held upright keeps the list of files tucked away.
  if ((page.viewportSize()?.width ?? 0) === 820) await browse.click();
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
  // Wait for content to render - editor shows rendered HTML from markdown
  await expect(editor).toContainText('test note');
  // Click in the editor to focus it and place the cursor
  await editor.click();
  return { editor, sent };
}

const NOTE = 'This is a **test note** wich links to [Example](https://example.com) and is short.\n\n- first thing\n- secnd thing\n';

/** Answers like the server: each wrong word and what it becomes. */
async function answerWith(page: Page, words: Record<string, string>, notes: string[] = [], until?: Promise<void>) {
  const asked: string[] = [];
  await page.route('**/api/documents/improve', async (route) => {
    const { text } = route.request().postDataJSON() as { text: string };
    asked.push(text);
    const marked = Object.entries(words).filter(([wrong]) => text.includes(wrong))
      .map(([original, improved]) => ({ start: text.indexOf(original), end: text.indexOf(original) + original.length, original, improved }))
      .sort((a, b) => a.start - b.start);
    await until;
    await route.fulfill({ json: { ok: true, improved: marked.reduce((all, one) => all.replace(one.original, one.improved), text), marked, notes } });
  });
  return asked;
}

const improve = (page: Page) => page.getByRole('button', { name: 'Improve my text' });

test('improves the paragraph with the cursor and keeps bold, link and list', async ({ page }, info) => {
  const { editor } = await openRichNote(page, NOTE);
  const asked = await answerWith(page, { wich: 'which nicely', short: 'very short indeed' });
  await editor.getByText('and is short').click();
  await improve(page).click();
  const pane = page.getByRole('region', { name: 'Suggested improvement' });
  await expect(pane).toBeVisible();
  expect(asked[0]).toBe('This is a test note wich links to Example and is short.');
  await snap(page, info, 'improve-offer');
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(pane);

  await pane.getByRole('button', { name: 'Take: which nicely' }).click();
  await expect(editor.locator('p').first()).toHaveText('This is a test note which nicely links to Example and is short.');
  await pane.getByRole('button', { name: 'Use this' }).click();
  await expect(editor.locator('p').first()).toHaveText('This is a test note which nicely links to Example and is very short indeed.');
  await expect(editor.locator('strong, b')).toHaveText('test note');
  await expect(editor.locator('a')).toHaveText('Example');
  await expect(editor.locator('li')).toHaveText(['first thing', 'secnd thing']);
  await snap(page, info, 'improve-done');

  await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
  await expect(editor.locator('p').first()).toHaveText('This is a test note wich links to Example and is short.');
  await expect(editor.locator('strong, b')).toHaveText('test note');
});

test('never overwrites what was typed while the answer was on its way', async ({ page }) => {
  const { editor } = await openRichNote(page, NOTE);
  let answer = () => {};
  await answerWith(page, { secnd: 'second' }, [], new Promise<void>((done) => { answer = done; }));
  await editor.getByText('secnd thing').click();
  await improve(page).click();
  await expect(page.getByRole('button', { name: 'Improving...' })).toBeDisabled();
  await editor.getByText('secnd thing').click();
  await page.keyboard.press('End');
  await page.keyboard.type(' for me');
  answer();
  await page.getByRole('button', { name: 'Use this' }).click();
  await expect(page.getByRole('alert')).toContainText('The text was changed while improving');
  await page.getByRole('button', { name: 'Keep mine' }).click();
  await expect(editor.locator('li').nth(1)).toHaveText('secnd thing for me');
});

test('improves everything that is marked, and says what it left alone', async ({ page }) => {
  const { editor } = await openRichNote(page, NOTE);
  const kept = '1 paragraph kept its original words because the improvement changed a name, number, date or link.';
  const asked = await answerWith(page, { wich: 'which', secnd: 'second' }, [kept]);
  await editor.click();
  await page.keyboard.press('ControlOrMeta+a');
  await improve(page).click();
  await expect(page.getByText(kept)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use this' })).toBeInViewport({ ratio: 1 });
  expect(asked[0]).toContain('secnd thing');
  await page.getByRole('button', { name: 'Use this' }).click();
  await expect(editor.locator('li')).toHaveText(['first thing', 'second thing']);
  await expect(editor.locator('p').first()).toContainText('test note which links to Example');
});
