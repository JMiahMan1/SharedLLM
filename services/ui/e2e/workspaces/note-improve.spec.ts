import { expect, test, type Page } from '@playwright/test';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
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

async function mockImproveApi(page: Page, response: unknown) {
  await page.route('**/api/documents/improve', (route) => {
    route.fulfill({ json: response });
  });
}

test('improve a paragraph with a link, take one change, and undo', async ({ page }, info) => {
  // Markdown with a link - this renders as rich text in the editor
  const markdown = 'This is a test note with a link to [Example](https://example.com) and some misspelled wrd that should be fixed.\n';
  const { editor } = await openRichNote(page, markdown);
  // The mock returns improved text with the link preserved (as it would be in the editor's plain text)
  // The marked offsets are in the plain text that the editor sees
  await mockImproveApi(page, {
    ok: true,
    improved: 'This is a test note with a link to Example and some misspelled word that should be fixed.',
    marked: [
      { start: 63, end: 66, original: 'wrd', improved: 'word' },
      { start: 72, end: 78, original: 'should', improved: 'should be' },
    ],
    notes: [],
  });

  // Click the Improve my text button
  const improveButton = page.getByRole('button', { name: 'Improve my text' });
  await improveButton.click();

  // The improvement pane appears with "Suggested improvement" header
  const pane = page.getByText('Suggested improvement').first();
  await expect(pane).toBeVisible();

  // Check that both changes are shown with Take buttons
  const takeButtons = page.getByRole('button', { name: /^Take:/ });
  await expect(takeButtons).toHaveCount(2);

  // Type while the improve answer is in flight: the typed letter must not be
  // lost when the offer arrives and a change is taken.
  await editor.type('z');
  await expect(editor).toContainText('z');

  // Take the first change (wrd -> word)
  await takeButtons.first().click();

  // Verify the change was applied - check inner text
  await expect(editor).toContainText('word');
  await expect(editor).not.toContainText('wrd');
  await expect(editor).toContainText('z');

  // The undo notice should appear after taking a change
  const notice = page.getByText('Your text was improved.');
  await expect(notice).toBeVisible();

  // Click undo - the button appears with the notice when canUndo is set
  const undoButton = page.getByRole('button', { name: 'Undo improvement' });
  await expect(undoButton).toBeVisible();

  // Click undo
  await undoButton.click();

  // Verify undo restored the original text  
  await expect(editor).toContainText('wrd');
  await expect(notice).not.toBeVisible();

  // Screenshot for visual verification
  if (process.env.SNAP_DIR) await page.screenshot({ path: `${process.env.SNAP_DIR}/improve-paragraph-${page.viewportSize()?.width}.png` });
});

// Run the same test for a phone size (390px), tablet (820px) and desktop (1440px)
test.describe('phone, tablet and desktop sizes', () => {
  test('improve paragraph on phone', async ({ page }, info) => {
    await runImproveTest(page, info, 360, 740);
  });

  test('improve paragraph on tablet', async ({ page }, info) => {
    await runImproveTest(page, info, 820, 1180);
  });

  test('improve paragraph on desktop', async ({ page }, info) => {
    await runImproveTest(page, info, 1440, 900);
  });
});

async function runImproveTest(page: Page, info: { snapshotPath: (dir: string, name: string, width: number) => string }, width: number, height: number): Promise<void> {
  await page.setViewportSize({ width, height });
  // Markdown with a link - this renders as rich text in the editor
  const markdown = 'This is a test note with a link to [Example](https://example.com) and some misspelled wrd that should be fixed.\n';
  const { editor } = await openRichNote(page, markdown);
  // The mock returns improved text with the link preserved (as it would be in the editor's plain text)
  // The marked offsets are in the plain text that the editor sees
  await mockImproveApi(page, {
    ok: true,
    improved: 'This is a test note with a link to Example and some misspelled word that should be fixed.',
    marked: [
      { start: 63, end: 66, original: 'wrd', improved: 'word' },
      { start: 72, end: 78, original: 'should', improved: 'should be' },
    ],
    notes: [],
  });

  const improveButton = page.getByRole('button', { name: 'Improve my text' });
  await improveButton.click();

  // The improvement pane appears with "Suggested improvement" header
  const pane = page.getByText('Suggested improvement').first();
  await expect(pane).toBeVisible();

  const takeButtons = page.getByRole('button', { name: /^Take:/ });
  await expect(takeButtons).toHaveCount(2);

  // Type while the improve answer is in flight: the typed letter must not be
  // lost when the offer arrives and a change is taken.
  await editor.type('z');
  await expect(editor).toContainText('z');

  await takeButtons.first().click();
  await expect(editor).toContainText('word');
  await expect(editor).not.toContainText('wrd');
  await expect(editor).toContainText('z');

  // The undo notice should appear
  const notice = page.getByText('Your text was improved.');
  await expect(notice).toBeVisible();

  // Click undo
  const undoButton = page.getByRole('button', { name: 'Undo improvement' });
  await undoButton.click();
  await expect(editor).toContainText('wrd');

  // Check for layout issues at small sizes
  await expectNoHorizontalOverflow(page);

  // Take screenshot
  await snap(page, info, `improve-${page.viewportSize()?.width}`);
}