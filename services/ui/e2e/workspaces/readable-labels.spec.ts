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

function isCutWord(line: string): boolean {
  return line.startsWith('cut at the side')
    || line.startsWith('cut at the bottom')
    || line.startsWith('off the screen');
}

async function assertReadable(page: Page, label: string) {
  // Hide app-shell chrome outside the page main area so the check measures
  // Workspaces content (not the global sidebar/header). The workspace IDE's own
  // title bar and status bar remain visible and are checked.
  await page.evaluate(() => {
    const hidden: { el: HTMLElement; prev: string | null; display: string }[] = [];
    (window as any).__wsHidden = hidden;
    const main = document.querySelector('main');
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('aside, nav, header'))) {
      if (main && main.contains(el)) continue;
      hidden.push({ el, prev: el.getAttribute('aria-hidden'), display: el.style.display });
      el.setAttribute('aria-hidden', 'true');
      el.style.display = 'none';
    }
    // If a full-screen overlay is open (workspace IDE), hide the page behind it.
    const overlays = Array.from(document.querySelectorAll<HTMLElement>('div.fixed.inset-0'));
    const top = overlays.at(-1);
    if (top && top.parentElement) {
      for (const el of Array.from(top.parentElement.children) as HTMLElement[]) {
        if (el === top || el.contains(top)) continue;
        hidden.push({ el, prev: el.getAttribute('aria-hidden'), display: el.style.display });
        el.setAttribute('aria-hidden', 'true');
        el.style.display = 'none';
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
  const cutWords = cut.filter(isCutWord);
  const covered = cut.filter((l) => {
    if (!l.startsWith('covered by ')) return false;
    // On tablet portrait the explorer opens as a drawer over the welcome pane.
    // The covered welcome text remains reachable when the drawer closes.
    if (label.startsWith('explorer') && (page.viewportSize()?.width ?? 0) === 820 && l.startsWith('covered by <div>')) return false;
    return true;
  });
  const fieldIssues = cut.filter((l) => l.startsWith('field under 16px') || l.startsWith('hint too long for its field'));
  expect(tiny, `${label}: text smaller than 12px`).toEqual([]);
  expect(cutWords, `${label}: cut words`).toEqual([]);
  expect(covered, `${label}: text covered by another element`).toEqual([]);
  expect(fieldIssues, `${label}: field text cut or too small`).toEqual([]);
  await expectNoHorizontalOverflow(page);
}

async function runReadableCheck(page: Page, info: import('@playwright/test').TestInfo, label: string) {
  for (const zoom of [1, 1.3] as const) {
    const tag = `${label}-${zoom === 1 ? '100' : '130'}`;

    // --- Workspaces list page (long workspace name) ---
    await page.goto('/workspaces');
    await expect(page.getByText(LONG_NAME).first()).toBeVisible({ timeout: 15_000 });
    await page.getByText(LONG_NAME).first().click();
    await expect(page.getByText('Workspace ID').first()).toBeVisible({ timeout: 10_000 });
    if (zoom !== 1) await enlargeText(page, zoom);
    await assertReadable(page, `workspaces list ${tag} text`);
    await snap(page, info, `workspaces-list-${tag}`);

    // --- Workspace IDE (long file names, panels) ---
    await page.goto('/workspaces?select=alpha-long');
    await expect(page.locator('[data-testid="workspace-ide"]')).toBeVisible({ timeout: 15_000 });
    // Title/status chrome stays visible so assertReadable measures it too.
    await expect(page.locator('[data-testid="workspace-ide"]').getByText(LONG_NAME).first()).toBeVisible({ timeout: 15_000 });
    if (zoom !== 1) await enlargeText(page, zoom);

    // Explorer / files panel with long file names.
    await showFilesPanel(page);
    await expect(page.getByText(LONG_FILE).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(LONG_FILE_2).first()).toBeVisible({ timeout: 15_000 });
    await assertReadable(page, `explorer ${tag} text`);
    await snap(page, info, `workspace-explorer-${tag}`);
    // Close tablet drawer so it does not cover the main pane during later checks.
    if ((page.viewportSize()?.width ?? 0) === 820) {
      await page.keyboard.press('Escape');
      await expect(page.getByRole('button', { name: /Browse Files/i })).toBeVisible({ timeout: 10_000 }).catch(() => {});
    }

    // Source Control panel
    await openNamedPanel(page, 'Source Control', 'Git');
    await expect(page.getByText(/Changes|Source Control|No changes/i).first()).toBeVisible({ timeout: 10_000 });
    await assertReadable(page, `source-control ${tag} text`);

    // Tools panel
    await openNamedPanel(page, 'Tools', 'Tools');
    await expect(page.getByText(/Lint|Sync to Nextcloud|Tools/i).first()).toBeVisible({ timeout: 10_000 });
    await assertReadable(page, `tools ${tag} text`);

    // Chat panel
    await openNamedPanel(page, 'Raven Chat', 'Chat');
    await expect(page.getByText(/Raven Chat|Describe a task|Chat/i).first()).toBeVisible({ timeout: 10_000 });
    await assertReadable(page, `chat ${tag} text`);
  }
}

test('workspace labels stay readable at normal and 130% text', async ({ page }, info) => {
  await mockWorkspace(page);
  await runReadableCheck(page, info, `${page.viewportSize()?.width ?? 'default'}px`);
});

// Hermetic config covers 360/390/820/1180/1440; 320px is not a project, so check it explicitly.
test('workspace labels stay readable at 320px width and 130% text', async ({ page }, info) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await mockWorkspace(page);
  await runReadableCheck(page, info, '320px');
});
