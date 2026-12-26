/**
 * Everyday work in a workspace, against a pretend server that really keeps the
 * files: typing (also with the keyboard of a phone), new files, renaming,
 * tables, and finding everything on a small screen.
 */
import { expect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';

const SPACE = {
  id: 'demo', display_name: 'Coming Home', local_path: 'demo', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write', 'git_status', 'git_diff', 'git_write'], resolved_path: '/workspaces/demo', available: true,
};

async function openWorkspace(page: Page, answers?: () => Promise<void>) {
  const files: Record<string, string> = {
    'README.md': '# Coming Home\n\nNotes about the **song**.\n\n- one\n- two\n',
    'app.py': 'first = 1\n',
    'songs/verse.txt': 'I took my share\n',
    'table.csv': 'name,plays\nVerse,12\n',
  };
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (r) => r.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/demo/chats', (r) => r.fulfill({ json: { chats: [] } }));
  await page.route('**/api/workspaces/demo/raven/missions', (r) => r.fulfill({ json: { missions: [] } }));
  await page.route('**/api/workspaces/demo/integrations', (r) =>
    r.fulfill({ json: { workspace_id: 'demo', alpaca: { status: 'online', loaded_models: [], models: [] }, curator: {}, services: [] } }),
  );
  await page.route('**/api/workspaces/sessions', (r) => r.fulfill({ json: { sessions: {} } }));
  await page.route('**/api/workspaces/files/*', (route) => {
    const what = route.request().url().split('/').pop();
    const body = route.request().postDataJSON() ?? {};
    const path: string = body.relative_path ?? '';
    if (what === 'list') {
      const base = path && path !== '.' ? `${path}/` : '';
      const seen = new Map<string, unknown>();
      for (const file of Object.keys(files)) {
        if (!file.startsWith(base)) continue;
        const [name, ...deeper] = file.slice(base.length).split('/');
        seen.set(name, { name, path: base + name, is_dir: deeper.length > 0, size: deeper.length ? null : files[file].length, mtime: deeper.length ? null : Date.UTC(2026, 11, 24, 18) / 1000 });
      }
      return route.fulfill({ json: { status: 'SUCCESS', entries: [...seen.values()] } });
    }
    if (what === 'read') return route.fulfill({ json: { status: 'SUCCESS', content: files[path], size: files[path].length } });
    if (what === 'raw') return route.fulfill({ body: files[path], contentType: 'text/csv' });
    if (what === 'write') files[path] = body.content;
    if (what === 'move') {
      files[body.new_relative_path] = files[path];
      delete files[path];
    }
    return route.fulfill({ json: { status: 'SUCCESS' } });
  });
  await answers?.();
  await page.goto('/workspaces?select=demo');
  await expect(page.getByTestId('workspace-ide')).toBeVisible({ timeout: 15_000 });
  await toFiles(page);
  await expect(shown(page, 'app.py')).toBeVisible();
  if (isPhone(page)) await expect(page.getByText(/10 B \| Dec 24/).first(), 'the server counts dates in seconds').toBeVisible();
  return files;
}

const shown = (page: Page, text: string) => page.getByTestId('workspace-ide').getByText(text, { exact: true }).filter({ visible: true }).first();
const editor = (page: Page) => page.locator('.cm-content').filter({ visible: true });
const save = (page: Page) => page.getByRole('button', { name: /^Save/ }).filter({ visible: true }).first().click();
const isPhone = (page: Page) => (page.viewportSize()?.width ?? 0) < 768;
const isTablet = (page: Page) => !isPhone(page) && (page.viewportSize()?.width ?? 0) < 1180;
async function toFiles(page: Page) {
  if (isPhone(page)) await page.getByRole('tab', { name: 'Files' }).click();
  else if (isTablet(page)) await page.getByTitle('Explorer', { exact: true }).click();
}

test.describe('everyday work in a workspace', () => {
  test('typed letters stay, also written by a phone keyboard', async ({ page }) => {
    const files = await openWorkspace(page);
    await shown(page, 'app.py').click();
    await editor(page).click();
    await page.keyboard.press('Control+End');
    await page.keyboard.type('second = 2 ');
    const phone = await page.context().newCDPSession(page);
    for (const text of ['#', '# l', '# ls']) {
      await phone.send('Input.imeSetComposition', { text, selectionStart: text.length, selectionEnd: text.length });
    }
    await phone.send('Input.insertText', { text: '# ls ' });
    await page.keyboard.type('done');
    // The old text used to come back about a second later.
    await page.waitForTimeout(1500);
    await expect(editor(page)).toContainText('second = 2 # ls done');
    await save(page);
    await expect.poll(() => files['app.py']).toContain('second = 2 # ls done');
  });

  test('undo in one file never brings back the text of another', async ({ page }) => {
    await openWorkspace(page);
    await shown(page, 'app.py').click();
    await expect(editor(page)).toContainText('first = 1');
    await toFiles(page);
    await shown(page, 'songs').click();
    await shown(page, 'verse.txt').click();
    await expect(editor(page)).toContainText('I took my share');
    await editor(page).click();
    for (let i = 0; i < 3; i += 1) await page.keyboard.press('ControlOrMeta+z');
    await expect(editor(page)).toContainText('I took my share');
  });

  test('a new file is asked for in the app, opens, and can be renamed', async ({ page }) => {
    const files = await openWorkspace(page);
    page.on('dialog', () => { throw new Error('the browser asked, not the app'); });
    if (isPhone(page)) {
      await page.getByRole('button', { name: 'New or upload' }).click();
      await page.getByTestId('ws-folder-actions-sheet').getByText('New file').click();
    } else {
      await page.getByTitle('New file').click();
    }
    const name = page.getByRole('dialog', { name: 'New file' }).getByLabel('Name');
    await expect(name).toBeFocused();
    await name.fill('../out.txt');
    await name.press('Enter');
    await expect(page.getByRole('alert')).toHaveText('This name cannot be used');
    await name.fill('ideas.txt');
    await name.press('Enter');
    await expect(editor(page)).toBeVisible();
    await editor(page).click();
    await page.keyboard.type('a bridge');
    await save(page);
    await expect.poll(() => files['ideas.txt']).toBe('a bridge');
    await toFiles(page);
    if (isPhone(page)) await page.getByRole('button', { name: 'Actions for ideas.txt' }).click();
    else await shown(page, 'ideas.txt').click({ button: 'right' });
    await page.getByText(/^Rename/).filter({ visible: true }).first().click();
    const again = page.getByRole('dialog', { name: 'Rename' }).getByLabel('New name');
    await expect(again).toHaveValue('ideas.txt');
    await expect(again).toBeFocused();
    await page.keyboard.type('bridge');
    await again.press('Enter');
    await expect.poll(() => Object.keys(files)).toContain('bridge.txt');
    expect(files['ideas.txt']).toBeUndefined();
  });

  test('a table looks like one and can be changed as text', async ({ page }) => {
    const files = await openWorkspace(page);
    await shown(page, 'table.csv').click();
    await expect(page.getByRole('cell', { name: 'Verse' })).toBeVisible();
    await expect(page.getByRole('cell', { name: '12' })).toBeVisible();
    if (isPhone(page)) await page.getByRole('button', { name: 'File actions' }).click();
    await page.getByText('Edit as text').filter({ visible: true }).click();
    await editor(page).click();
    await page.keyboard.press('Control+End');
    await page.keyboard.type('Chorus,30');
    await save(page);
    await expect.poll(() => files['table.csv']).toContain('Chorus,30');
  });

  test('written text looks written, and the name of the workspace is readable', async ({ page }) => {
    await openWorkspace(page);
    await shown(page, 'README.md').click();
    const preview = page.getByTestId('ws-markdown-preview');
    const read = page.getByRole('button', { name: 'Read', exact: true });
    await expect(read.or(preview).first()).toBeVisible();  // a phone shows one of the two at a time
    if (await read.isVisible()) await read.click();
    await expect(preview.getByRole('heading', { name: 'Coming Home' })).toBeVisible();
    const looks = await preview.evaluate((el) => ({
      heading: parseFloat(getComputedStyle(el.querySelector('h1')!).fontSize) / parseFloat(getComputedStyle(el).fontSize),
      dots: getComputedStyle(el.querySelector('ul')!).listStyleType,
    }));
    expect(looks.heading).toBeGreaterThan(1.3);
    expect(looks.dots).toBe('disc');
    const title = page.getByTestId('workspace-ide').getByText('Coming Home', { exact: true }).first();
    expect(await title.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    if (isPhone(page)) {
      await page.getByRole('button', { name: 'More in this workspace' }).click();
      const sheet = page.getByTestId('ws-more-sheet');
      await expect(sheet.getByRole('button', { name: /Alpaca & Hub/ })).toBeVisible();
      await sheet.getByRole('button', { name: /Secrets & Environment/ }).click();
      await expect(sheet).toBeHidden();
    }
  });

  test('Git says in words what changed, shows every file, and commits', async ({ page }) => {
    const long = 'songs/a-very-long-file-name-with-the-second-version-of-the-verse.txt';
    let changed = [' M README.md', `?? ${long}`, ' D old-words.txt', 'A  table.csv'];
    let said = '';
    await openWorkspace(page, () => page.route('**/api/workspaces/git/*', (route) => {
      const what = route.request().url().split('/').pop();
      if (what === 'log') return route.fulfill({ json: { status: 'SUCCESS', entries: [{ commit: 'abc1234def', author: 'Anna', message: 'First words' }] } });
      if (what === 'branches') return route.fulfill({ json: { status: 'SUCCESS', local: ['main'], remote: [] } });
      if (what === 'commit') {
        said = route.request().postDataJSON().message;
        changed = [];
      }
      return route.fulfill({ json: { status: 'SUCCESS', is_git_repo: true, branch: 'main', porcelain: changed, dirty: changed.length > 0 } });
    }).then(() => undefined));
    if (isPhone(page)) await page.getByRole('tab', { name: 'Git' }).click();
    else await page.getByTitle('Source Control', { exact: true }).click();
    const panel = page.getByTestId('ws-git-panel').filter({ visible: true });
    const list = panel.getByRole('list', { name: 'Changed files' });
    await expect(list.getByRole('listitem')).toHaveCount(4);
    expect(await list.evaluate((el) => el.scrollHeight - el.clientHeight), 'no file is squashed out of the list').toBeLessThanOrEqual(1);
    await expect(list.getByRole('button', { name: `${long} New` })).toBeEnabled();
    await expect(list.getByRole('button', { name: 'old-words.txt Deleted' })).toBeDisabled();
    const commit = panel.getByRole('button', { name: 'Commit 4 files' });
    await expect(commit).toBeDisabled();
    await panel.getByLabel('Commit message').fill('Second verse');
    await commit.click();
    await expect(panel.getByText('Everything is committed.')).toBeVisible();
    expect(said).toBe('Second verse');
  });
});
