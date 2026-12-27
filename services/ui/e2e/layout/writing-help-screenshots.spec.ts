import { test, expect, type Page } from '@playwright/test';

async function seedAuth(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'default', id: 1, role: 'admin' }));
    localStorage.setItem('jarvis_api_key', 'test-api-key');
  });
}

async function mockApis(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = route.request().url();
    const method = route.request().method();
    if (url.includes('/api/users/me')) {
      return route.fulfill({ json: { username: 'default', id: 1, role: 'admin', is_admin: true } });
    }
    if (url.includes('/api/workspaces')) {
      return route.fulfill({ json: { status: 'SUCCESS', workspaces: [{ id: 'ws1', display_name: 'SharedLLM' }] } });
    }
    if (url.includes('/api/writing/voice')) {
      if (method === 'GET') return route.fulfill({ json: { enabled: false, description: '' } });
      if (method === 'PUT') return route.fulfill({ json: { enabled: true, description: '' } });
      if (method === 'DELETE') return route.fulfill({ json: {} });
      if (method === 'POST') return route.fulfill({ json: { ok: true, draft: 'You keep sentences short and warm.', samples_used: 3 } });
      return route.fulfill({ json: {} });
    }
    if (url.includes('/api/notes')) {
      return route.fulfill({ json: { notes: [], folders: [] } });
    }
    return route.fulfill({ json: {} });
  });
}

const sizes = [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
] as const;

for (const { name, width, height } of sizes) {
  test(`rich note editor ${name} (${width}x${height}): WritingVoice + Correct-while-I-type switch`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockApis(page);
    await seedAuth(page);
    await page.goto('/notes');

    const voiceButton = page.getByRole('button', { name: 'My way of writing' });
    await expect(voiceButton).toBeVisible();

    await voiceButton.click();

    const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
    await expect(switchEl).toBeVisible();
    await expect(switchEl).toHaveAttribute('aria-checked', 'false');
    await switchEl.click();
    await expect(switchEl).toHaveAttribute('aria-checked', 'true');

    await page.screenshot({ path: `.tmp/rich-note-editor-${name}.png`, fullPage: true });
  });
}

test.describe('WritingVoice dialog functional (hermetic-mobile, hermetic-small-phone, hermetic-desktop)', () => {
  test('learn-from-documents textarea and mail learn send requests', async ({ page }) => {
    await mockApis(page);
    await seedAuth(page);
    await page.goto('/notes');

    const voiceButton = page.getByRole('button', { name: 'My way of writing' });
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
    await docTextarea.fill('notes/sample.md');

    const learnDocsButton = page.getByRole('button', { name: 'Learn from my documents' });
    await expect(learnDocsButton).toBeVisible();
    await expect(learnDocsButton).toBeEnabled();

    const [docsRequest] = await Promise.all([
      page.waitForRequest((req) => req.url().includes('/api/writing/voice/learn-documents') && req.method() === 'POST'),
      learnDocsButton.click(),
    ]);
    const docsBody = docsRequest.postDataJSON() as { workspace_id?: string; file_paths?: string[] };
    expect(docsBody.file_paths).toContain('notes/sample.md');
    await expect(page.getByText(/Draft ready from your documents/)).toBeVisible();

    const learnMailButton = page.getByRole('button', { name: 'Learn from my sent mail' });
    await expect(learnMailButton).toBeVisible();
    const [mailRequest] = await Promise.all([
      page.waitForRequest((req) => req.url().includes('/api/writing/voice/learn') && !req.url().includes('learn-documents') && req.method() === 'POST'),
      learnMailButton.click(),
    ]);
    expect(mailRequest.method()).toBe('POST');
    await expect(page.getByText(/Draft ready and switched on/)).toBeVisible();

    await page.screenshot({ path: '.tmp/writing-voice-dialog-functional.png', fullPage: true });
  });
});
