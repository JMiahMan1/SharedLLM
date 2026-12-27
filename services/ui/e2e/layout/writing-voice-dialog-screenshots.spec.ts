import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';

const WORKSPACE = {
  id: 'ws1',
  display_name: 'SharedLLM',
  local_path: 'ws1',
  scope: 'user',
  sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'],
  resolved_path: '/workspaces/ws1',
  available: true,
};

async function mockApis(page: Page) {
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [WORKSPACE] } }));
  await page.route('**/api/workspaces/sessions', (route) => route.fulfill({ json: { sessions: {} } }));
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/ai/capabilities', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/workspaces/ws1/integrations', (route) => route.fulfill({ json: {
    workspace_id: 'ws1',
    alpaca: { status: 'online', proxy_url: '', loaded_models: [], models: [] },
    curator: { status: 'online', configured: false, privacy: 'private', enabled_for_workspace: false, auth_broker_ready: false, jobs: [], workspace_jobs: [] },
    services: [],
  } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: {
    status: 'SUCCESS',
    relative_path: '.',
    resolved_path: '/workspaces/ws1',
    truncated: false,
    entries: [
      { path: 'sample.md', name: 'sample.md', is_dir: false, size: 28, mtime: 1 },
    ],
  } }));
  await page.route('**/api/workspaces/files/read', (route) => route.fulfill({ json: {
    content: '# Sample note\n\nHello world.\n',
    relative_path: 'sample.md',
    size: 28,
    sha256: 'abc123',
    truncated: false,
  } }));
  await page.route('**/api/writing/voice**', (route) => {
    const method = route.request().method();
    if (method === 'GET') return route.fulfill({ json: { enabled: false, description: '' } });
    if (method === 'PUT') return route.fulfill({ json: { enabled: true, description: '' } });
    if (method === 'DELETE') return route.fulfill({ json: {} });
    if (method === 'POST') return route.fulfill({ json: { ok: true, draft: 'You keep sentences short and warm.', samples_used: 3 } });
    return route.fulfill({ json: {} });
  });
}

const sizes = [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
] as const;

for (const { name, width, height } of sizes) {
  test(`writing voice dialog ${name} (${width}x${height}) opens and shows controls`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockApis(page);
    await page.goto('/workspaces?select=ws1');

    // Open the workspace IDE (deep-link may race the list load).
    const openWorkspace = page.getByRole('button', { name: /open sharedllm/i }).first();
    const fileEntry = page.getByText('sample.md', { exact: true }).first();
    const browseFiles = page.getByRole('button', { name: /browse files/i }).first();
    await expect
      .poll(async () => (await openWorkspace.isVisible().catch(() => false)) || (await fileEntry.isVisible().catch(() => false)) || (await browseFiles.isVisible().catch(() => false)) || (await page.locator('[data-testid="workspace-ide"]').isVisible().catch(() => false)))
      .toBe(true);
    const ideOpen = await page.locator('[data-testid="workspace-ide"]').isVisible().catch(() => false);
    if (!ideOpen && !await fileEntry.isVisible().catch(() => false) && !await browseFiles.isVisible().catch(() => false)) {
      await openWorkspace.click();
    }
    // If the file tree is not shown yet, open it from the welcome screen.
    if (!await fileEntry.isVisible().catch(() => false)) {
      if (await browseFiles.isVisible().catch(() => false)) {
        await browseFiles.click();
      }
    }

    await expect(fileEntry).toBeVisible();
    await fileEntry.click();

    // Switch to the rich editor view where WritingVoice is shown.
    const richButton = page.getByRole('button', { name: 'Rich', exact: true });
    const fileActions = page.getByRole('button', { name: 'File actions', exact: true });
    await expect(richButton.or(fileActions)).toBeVisible();
    if (await richButton.isVisible()) {
      await richButton.click();
    } else {
      await fileActions.click();
      await page.getByRole('button', { name: 'Switch to rich editor', exact: true }).click();
    }

    const btn = page.getByRole('button', { name: /my way of writing/i }).first();
    await expect(btn).toBeVisible();
    await btn.click();

    const dialog = page.getByRole('dialog', { name: 'My way of writing' });
    await expect(dialog).toBeVisible();

    const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
    await expect(switchEl).toBeVisible();

    const learnMailButton = page.getByRole('button', { name: 'Learn from my sent mail' });
    await expect(learnMailButton).toBeVisible();

    // Learn-from-documents controls are present when a workspace id is supplied.
    const docTextarea = page.getByPlaceholder('notes/my-writing.md');
    await expect(docTextarea).toBeVisible();
    await docTextarea.fill('notes/my-writing.md');
    const learnDocsButton = page.getByRole('button', { name: 'Learn from my documents' });
    await expect(learnDocsButton).toBeVisible();

    const learnDocsRequest = page.waitForRequest((req) => {
      return req.url().includes('/api/writing/voice/learn-documents') && req.method() === 'POST';
    });
    await learnDocsButton.click();
    const req = await learnDocsRequest;
    expect(req.postDataJSON()).toMatchObject({
      workspace_id: 'ws1',
      file_paths: ['notes/my-writing.md'],
    });

    await expect(page.getByText(/Draft ready/)).toBeVisible();
    await expect(
      page.getByPlaceholder('For example: I keep messages short and friendly. I usually start with Hi and end with Thanks.'),
    ).toHaveValue('You keep sentences short and warm.');

    await page.screenshot({ path: `.tmp/writing-voice-dialog-${name}.png`, fullPage: true });
  });
}
