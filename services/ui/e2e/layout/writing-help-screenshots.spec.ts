import { test, expect, type Page } from '@playwright/test';

async function seedAuth(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'default', id: 1 }));
  });
}

async function mockWorkspaceApis(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = route.request().url();
    if (url.includes('/api/workspaces')) {
      return route.fulfill({ json: { status: 'SUCCESS', workspaces: [{ id: 'ws1', display_name: 'SharedLLM' }] } });
    }
    if (url.includes('/api/writing/voice')) {
      const method = route.request().method();
      if (method === 'GET') return route.fulfill({ json: { enabled: false, description: '' } });
      if (method === 'PUT') return route.fulfill({ json: { enabled: true, description: '' } });
      if (method === 'DELETE') return route.fulfill({ json: {} });
      if (method === 'POST') return route.fulfill({ json: { ok: true, draft: 'You keep sentences short and warm.', samples_used: 3 } });
      return route.fulfill({ json: {} });
    }
    return route.fulfill({ json: {} });
  });
}

for (const { name, width, height } of [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
]) {
  test(`rich note editor ${name}: WritingVoice button, Correct-while-I-type switch, learn-from-documents`, async ({ page }, info) => {
    test.skip((info.project.use.viewport?.width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockWorkspaceApis(page);
    await seedAuth(page);
    await page.goto('/notes');

    // The WritingVoice button must be present on the rich note editor.
    const voiceButton = page.getByRole('button', { name: 'My way of writing' });
    await expect(voiceButton).toBeVisible();

    // Open the dialog.
    await voiceButton.click();

    // The dialog must open and show the "Use my way of writing" switch (Correct-while-I-type).
    const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
    await expect(switchEl).toBeVisible();

    // Initially off.
    await expect(switchEl).toHaveAttribute('aria-checked', 'false');

    // Toggle on.
    await switchEl.click();
    await expect(switchEl).toHaveAttribute('aria-checked', 'true');

    // The learn-from-documents textarea must be present when a workspace id is available.
    const docTextarea = page.getByPlaceholder('notes/my-writing.md');
    await expect(docTextarea).toBeVisible();

    // Type a document path into the textarea.
    await docTextarea.fill('notes/my-writing.md');

    // The learn button for documents must become enabled.
    const learnDocsButton = page.getByRole('button', { name: 'Learn from my documents' });
    await expect(learnDocsButton).toBeVisible();
    await expect(learnDocsButton).toBeEnabled();
  });
}
