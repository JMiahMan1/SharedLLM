import { expect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText, findCollisions } from '../fixtures/cutText';

/**
 * Workspaces labels stay readable at every hermetic size: nothing a person
 * reads is smaller than 12 px, long names wrap instead of being cut, and the
 * page never scrolls sideways. Checked at normal and 130% text.
 */

const LONG_NAME = 'Project Alpha Long Workspace Name For Layout Check';
const LONG_FILE = 'planning-notes-for-the-long-workspace-layout-check.txt';
const LONG_FILE_2 = 'reference-material-with-an-even-longer-name-for-wrapping.md';

const SPACE = {
  id: 'alpha-long',
  display_name: LONG_NAME,
  local_path: 'alpha-long-workspace',
  scope: 'user',
  sync_mode: 'local_git_authoritative',
  sync_mode_label: 'Local (Git Authoritative)',
  capabilities: ['read', 'write', 'git', 'sync', 'terminal', 'chat', 'studio'],
  resolved_path: '/workspaces/alpha-long-workspace',
  available: true,
  created_at: '2026-01-02T03:04:05Z',
  updated_at: '2026-01-02T03:04:05Z',
  github_repo: 'example-org/alpha-long-workspace-repository-name',
  git_remote: 'https://example.com/example-org/alpha-long-workspace-repository-name.git',
  git_branch: 'main',
  git_status: { clean: true, ahead: 0, behind: 0, branch: 'main' },
  nc_sync_enabled: true,
  nc_sync_folder: 'Alpha Long Workspace Name For Layout Check',
  auto_pull_enabled: true,
  last_sync_at: '2026-01-02T03:04:05Z',
  last_sync_status: 'ok',
  sync_exclusions: ['.cache', 'node_modules', 'very-long-generated-folder-name'],
  local_path_exists: true,
  storage_quota_mb: 1024,
  storage_used_mb: 12,
  description: 'A sample workspace used to confirm labels stay readable.',
};

/** Name on the desktop rail, name on a phone. */
const PANELS = [
  ['Explorer', 'Files'], ['Artifacts', 'Artifacts'], ['Source Control', 'Git'], ['Tools', 'Tools'],
  ['Alpaca & Hub', 'Alpaca & Hub'], ['Chat', 'Chat'],
] as const;

test.setTimeout(90_000);

async function mockWorkspace(page: Page) {
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/sessions', (route) => route.fulfill({ json: { sessions: {} } }));
  await page.route('**/api/workspaces/alpha-long', (route) => route.fulfill({ json: { status: 'SUCCESS', workspace: SPACE } }));
  await page.route('**/api/workspaces/alpha-long/integrations', (route) => route.fulfill({ json: {
    workspace_id: 'alpha-long',
    alpaca: { status: 'online', proxy_url: '', loaded_models: [], models: [] },
    curator: { status: 'disabled', configured: false, privacy: 'private', enabled_for_workspace: false, auth_broker_ready: false, jobs: [], workspace_jobs: [] },
    services: [],
  } }));
  await page.route('**/api/workspaces/files/list**', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: [
      { name: LONG_FILE, path: LONG_FILE, type: 'file', size: 128 },
      { name: LONG_FILE_2, path: LONG_FILE_2, type: 'file', size: 256 },
      { name: 'notes', path: 'notes', type: 'directory', size: 0 },
    ] },
  }));
  await page.route('**/api/workspaces/files/read**', (route) => route.fulfill({ json: { status: 'SUCCESS', content: 'Sample content for a readable workspace.\n' } }));
  await page.route('**/api/workspaces/files/raw**', (route) => route.fulfill({ contentType: 'text/plain', body: 'Sample content for a readable workspace.\n' }));
  await page.route('**/api/workspaces/git/status**', (route) => route.fulfill({ json: { status: 'SUCCESS', clean: true, branch: 'main', ahead: 0, behind: 0, staged: [], unstaged: [], untracked: [] } }));
  await page.route('**/api/workspaces/git/branches**', (route) => route.fulfill({ json: { status: 'SUCCESS', current: 'main', branches: ['main'] } }));
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/ai/capabilities', (route) => route.fulfill({ json: {} }));
  const chat = { id: 'c1', workspace_id: SPACE.id, title: 'Discussion guide for the whole letter to the Romans', created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z', message_count: 2 };
  await page.route(`**/api/workspaces/${SPACE.id}/chats`, (route) => route.fulfill({ json: route.request().method() === 'POST' ? chat : { chats: [chat] } }));
  await page.route(`**/api/workspaces/${SPACE.id}/chats/c1`, (route) => route.fulfill({ json: { ...chat, messages: [
    { id: 1, role: 'user', parts: [{ type: 'text', text: 'Prepare the discussion guide with three questions for teenagers.' }], meta: { mode: 'single_task' } },
    { id: 2, role: 'assistant', parts: [{ type: 'text', text: 'Here is the guide. It opens with a reading of the whole chapter.' }], meta: { status: 'done' } },
  ] } }));
  await page.route('**/api/chats**', (route) => route.fulfill({ json: { status: 'SUCCESS', chats: [] } }));
  await page.route('**/api/raven/missions**', (route) => route.fulfill({ json: { status: 'SUCCESS', missions: [] } }));
}

/** Opens a panel; one that cannot be opened is a failure, never skipped. */
async function openPanel(page: Page, name: string, phoneName: string) {
  const inIde = page.getByTestId('workspace-ide');
  if (page.viewportSize()!.width < 768) {
    const tab = inIde.getByRole('tab', { name: phoneName, exact: true });
    if (await tab.isVisible()) { await tab.click(); return; }
    await inIde.getByRole('button', { name: 'More in this workspace' }).click();
    await page.getByRole('dialog').getByRole('button', { name: new RegExp(`^${phoneName}`) }).click();
    return;
  }
  const button = inIde.getByRole('button', { name, exact: true }).first();
  if (await button.getAttribute('aria-pressed') !== 'true') await button.click();
}

/** Every text on the screen, with nothing hidden from the check. */
async function assertReadable(page: Page, label: string) {
  await page.waitForTimeout(400);
  const small = await page.evaluate(() => {
    const found = new Set<string>();
    const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
      const el = walk.currentNode.parentElement!;
      const text = walk.currentNode.textContent!.trim();
      if (!text || !el.checkVisibility({ visibilityProperty: true }) || el.closest('.sr-only, script, style, .xterm, .cm-editor')) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < 12) found.add(`${size}px "${text.slice(0, 40)}"`);
    }
    return [...found];
  });
  expect.soft(small, `${label}: text smaller than 12 px`).toEqual([]);
  const width = page.viewportSize()!.width;
  const cut = ([...await page.evaluate(findCutText, '[data-testid="workspace-ide"]'), ...await page.evaluate(findCollisions, '[data-testid="workspace-ide"]')]).filter((line) =>
    // A mouse does not zoom into small fields; a drawer on an upright tablet lies over the welcome text until it is closed.
    !(width >= 1024 && line.startsWith('field under 16px')) && !(width >= 768 && width < 1024 && line.startsWith('covered by')));
  expect.soft(cut, `${label}: cut or covered text`).toEqual([]);
  await expectNoHorizontalOverflow(page);
}

for (const zoom of [1, 1.3] as const) {
  const size = zoom === 1 ? '100' : '130';
  test(`every label in Workspaces is large enough to read, at ${size} % text`, async ({ page }, info) => {
    await mockWorkspace(page);
    await page.goto('/workspaces');
    await expect(page.getByText(LONG_NAME).first()).toBeVisible({ timeout: 20_000 });
    if (zoom !== 1) await enlargeText(page, zoom);
    // The app's own menu around the page is not part of Workspaces.
    await page.addStyleTag({ content: 'aside, nav, body header { visibility: hidden !important; } main header { visibility: visible !important; }' });
    await assertReadable(page, 'list');
    await snap(page, info, `workspaces-list-${size}`);

    await page.goto('/workspaces?select=alpha-long');
    await expect(page.getByTestId('workspace-ide')).toBeVisible({ timeout: 20_000 });
    // Only the page behind the open workspace is taken away; everything of the workspace itself is measured.
    await page.getByTestId('workspace-ide').evaluate((ide) => {
      for (let el = ide; el.parentElement && el !== document.body; el = el.parentElement) {
        for (const other of el.parentElement.children) if (other !== el && other instanceof HTMLElement && !other.contains(ide)) other.style.visibility = 'hidden';
      }
    });
    if (zoom !== 1) await enlargeText(page, zoom);
    for (const [name, phoneName] of PANELS) {
      await openPanel(page, name, phoneName);
      if (name === 'Chat') {
        if (page.viewportSize()!.width < 768) {
          await assertReadable(page, 'the list of chats');
          await page.getByTestId('workspace-ide').getByText('Discussion guide for the whole letter to the Romans').first().click();
        }
      }
      if (name === 'Chat') await expect(page.getByText('It opens with a reading of the whole chapter.')).toBeVisible();
      // Again for each panel: what opens later comes in its normal size.
      await page.waitForTimeout(300);
      if (zoom !== 1) await enlargeText(page, zoom);
      await assertReadable(page, name);
      await snap(page, info, `workspace-${phoneName.toLowerCase()}-${size}`);
    }
  });
}
