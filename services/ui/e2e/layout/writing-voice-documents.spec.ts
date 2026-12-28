import { expect, test, type Page } from '@playwright/test';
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

async function mockWorkspaceApis(page: Page) {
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
  await page.route('**/api/writing/voice**', async (route) => {
    const method = route.request().method();
    if (method === 'GET') return route.fulfill({ json: { enabled: false, description: '' } });
    if (method === 'PUT') return route.fulfill({ json: { enabled: true, description: '' } });
    if (method === 'DELETE') return route.fulfill({ json: {} });
    if (method === 'POST') {
      // Echo the requested path list so the test proves the gateway receives
      // the supported extension, and return a draft that reflects it.
      const body = route.request().postDataJSON() || {};
      const paths = Array.isArray(body.file_paths) ? body.file_paths : [];
      const draft = paths.length ? `Learned from ${paths.join(', ')}.` : 'You keep sentences short and warm.';
      return route.fulfill({ json: { ok: true, draft, samples_used: paths.length, file_paths: paths } });
    }
    return route.fulfill({ json: {} });
  });
}

// Runs on the hermetic projects (hermetic-mobile, hermetic-small-phone, hermetic-desktop).
test('workspace document: My way of writing opens, learns from documents, and shows the draft', async ({ page }) => {
  await mockWorkspaceApis(page);
  await page.goto('/workspaces?select=ws1');
  await page.waitForLoadState('networkidle');

  const fileEntry = page.getByText('sample.md', { exact: true }).filter({ visible: true }).first();

  // Reveal sample.md: the deep-link may show the workspace list (sample.md visible
  // directly) or open the IDE panel with an empty-launchpad overlay (sample.md hidden
  // behind it). When the IDE panel is open, click "Browse Files" inside the overlay to
  // switch to the file tree where sample.md appears. Poll so an async view switch does
  // not race the visibility assertion.
  await expect
    .poll(async () => {
      if (await fileEntry.isVisible().catch(() => false)) return true;
      if (await page.locator('[data-testid="workspace-ide"]').isVisible().catch(() => false)) {
        const browseFiles = page.getByRole('button', { name: /browse files/i }).first();
        if (await browseFiles.isVisible().catch(() => false)) {
          await browseFiles.click();
        }
      }
      return await fileEntry.isVisible().catch(() => false);
    })
    .toBe(true, { timeout: 15000 });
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

  const voiceButton = page.getByRole('button', { name: /my way of writing/i }).first();
  await expect(voiceButton).toBeVisible();
  await voiceButton.click();

  const dialog = page.getByRole('dialog', { name: 'My way of writing' });
  await expect(dialog).toBeVisible();

  const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
  await expect(switchEl).toBeVisible();
  await expect(switchEl).toHaveAttribute('aria-checked', 'false');
  await switchEl.click();
  await expect(switchEl).toHaveAttribute('aria-checked', 'true');

  const docTextarea = page.getByPlaceholder('notes/my-writing.md');
  await expect(docTextarea).toBeVisible();
  const learnDocsButton = page.getByRole('button', { name: 'Learn from my documents' });
  // Unsupported extension: no learn button and the hint explains what is allowed.
  await docTextarea.fill('notes/my-writing.py');
  await expect(learnDocsButton).toHaveCount(0);
  await expect(dialog.getByText('Add a supported document path to learn from your documents.')).toBeVisible();
  // Supported extension: the learn button appears and sends the exact path.
  await docTextarea.fill('notes/my-writing.md');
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
  ).toHaveValue('Learned from notes/my-writing.md.');
});
