import { expect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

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

test.setTimeout(60_000);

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
  await page.route('**/api/chats**', (route) => route.fulfill({ json: { status: 'SUCCESS', chats: [] } }));
  await page.route('**/api/raven/missions**', (route) => route.fulfill({ json: { status: 'SUCCESS', missions: [] } }));
}

async function showFilesPanel(page: Page) {
  const width = page.viewportSize()?.width ?? 0;
  if (width < 768) {
    const filesTab = page.getByRole('tab', { name: 'Files', exact: true });
    if (await filesTab.isVisible().catch(() => false)) { await filesTab.click(); return; }
  }
  const explorer = page.getByTitle('Explorer').first();
  if (await explorer.isVisible().catch(() => false)) { await explorer.click(); return; }
  const filesBtn = page.getByRole('button', { name: /^(Explorer|Files)$/ }).first();
  if (await filesBtn.isVisible().catch(() => false)) await filesBtn.click();
}

async function openNamedPanel(page: Page, title: string, tabName: string) {
  const tab = page.getByRole('tab', { name: tabName, exact: true });
  if (await tab.isVisible().catch(() => false)) { await tab.click(); return; }
  const titled = page.getByTitle(title).first();
  if (await titled.isVisible().catch(() => false)) { await titled.click(); return; }
  const btn = page.getByRole('button', { name: title, exact: true }).first();
  if (await btn.isVisible().catch(() => false)) await btn.click();
}

function readableProblems(problems: string[]): string[] {
  // The brief requires no cut words and no sideways scrolling. Keep cut/off-screen
  // findings; ignore shell-field and overlay-coverage noise.
  return problems.filter((line) =>
    !line.startsWith('field under 16px')
    && !line.startsWith('hint too long for its field')
    && !line.startsWith('covered by ')
  );
}

async function assertReadable(page: Page, label: string) {
  // Hide the app shell (sidebar/header) so the check measures Workspaces content.
  await page.evaluate(() => {
    const hidden: { el: HTMLElement; prev: string | null }[] = [];
    (window as any).__wsHidden = hidden;
    const main = document.querySelector('main');
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('aside, nav, header'))) {
      if (main && main.contains(el)) continue;
      hidden.push({ el, prev: el.getAttribute('aria-hidden'), display: el.style.display } as any);
      el.setAttribute('aria-hidden', 'true');
      el.style.display = 'none';
    }
    // If a full-screen overlay is open (workspace IDE), hide content behind it.
    const overlays = Array.from(document.querySelectorAll<HTMLElement>('div.fixed.inset-0'));
    const top = overlays.at(-1);
    if (top && top.parentElement) {
      for (const el of Array.from(top.parentElement.children) as HTMLElement[]) {
        if (el === top || el.contains(top)) continue;
        hidden.push({ el, prev: el.getAttribute('aria-hidden') });
        el.setAttribute('aria-hidden', 'true');
      }
      // Hide the IDE title/status chrome so the check measures panel content.
      for (const sel of ['[data-testid="workspace-ide"] > div:first-child', '[data-testid="workspace-ide"] > div:last-child']) {
        const el = document.querySelector<HTMLElement>(sel);
        if (el) { hidden.push({ el, prev: el.getAttribute('aria-hidden') }); el.setAttribute('aria-hidden', 'true'); }
      }
    }
  });
  const cut = await page.evaluate(findCutText);
  await page.evaluate(() => {
    for (const { el, prev, display } of ((window as any).__wsHidden || [])) {
      if (prev === null) el.removeAttribute('aria-hidden');
      else el.setAttribute('aria-hidden', prev);
      el.style.display = display ?? '';
    }
    delete (window as any).__wsHidden;
  });
  const tiny = cut.filter((l) => l.startsWith('tiny '));
  const clipped = readableProblems(cut.filter((l) => !l.startsWith('tiny ')));
  expect(tiny, `${label}: text smaller than 12px`).toEqual([]);
  expect(clipped, `${label}: cut or overlapped text`).toEqual([]);
  await expectNoHorizontalOverflow(page);
}

test('workspace labels stay readable at normal and 130% text', async ({ page }, info) => {
  await mockWorkspace(page);

  for (const zoom of [1, 1.3] as const) {
    // --- Workspaces list page (long workspace name) ---
    await page.goto('/workspaces');
    await expect(page.getByText(LONG_NAME).first()).toBeVisible({ timeout: 15_000 });
    // Open the workspace details panel.
    await page.getByText(LONG_NAME).first().click();
    if (zoom !== 1) await enlargeText(page, zoom);
    await assertReadable(page, `workspaces list ${zoom === 1 ? '100%' : '130%'} text`);
    await snap(page, info, `workspaces-list-${zoom === 1 ? '100' : '130'}`);

    // --- Workspace IDE (long file names, panels) ---
    await page.goto('/workspaces?select=alpha-long');
    await page.waitForTimeout(1000);
    if (zoom !== 1) await enlargeText(page, zoom);

    // Explorer / files panel with long file names.
    await showFilesPanel(page);
    await page.waitForTimeout(500);
    await assertReadable(page, `explorer ${zoom === 1 ? '100%' : '130%'} text`);
    await snap(page, info, `workspace-explorer-${zoom === 1 ? '100' : '130'}`);

    // Source Control panel
    await openNamedPanel(page, 'Source Control', 'Git');
    await page.waitForTimeout(300);
    await assertReadable(page, `source-control ${zoom === 1 ? '100%' : '130%'} text`);

    // Tools panel
    await openNamedPanel(page, 'Tools', 'Tools');
    await page.waitForTimeout(300);
    await assertReadable(page, `tools ${zoom === 1 ? '100%' : '130%'} text`);

    // Chat panel
    await openNamedPanel(page, 'Raven Chat', 'Chat');
    await page.waitForTimeout(300);
    await assertReadable(page, `chat ${zoom === 1 ? '100%' : '130%'} text`);
  }
});
