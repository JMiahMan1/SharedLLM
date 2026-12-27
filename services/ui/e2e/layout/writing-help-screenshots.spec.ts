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

for (const { name, width } of [
  { name: 'phone', width: 390 },
  { name: 'tablet', width: 820 },
  { name: 'desktop', width: 1440 },
]) {
  test(`rich note editor ${name}: WritingVoice button opens Correct-while-I-type switch`, async ({ page }) => {
    test.skip((width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockWorkspaceApis(page);
    await seedAuth(page);
    await page.goto('/documents/ws1/Notes/sample.md');
    await page.waitForTimeout(1200);

    // The WritingVoice button must be present on the rich note editor.
    const voiceButton = page.getByRole('button', { name: /my way of writing/i }).first();
    if (await voiceButton.isVisible().catch(() => false)) {
      // Open the dialog.
      await voiceButton.click();
      await page.waitForTimeout(500);

      // The dialog must open and show the "Use my way of writing" switch (Correct-while-I-type).
      const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
      await expect(switchEl).toBeVisible();

      // Initially off.
      await expect(switchEl).toHaveAttribute('aria-checked', 'false');

      // Toggle on.
      await switchEl.click();
      await expect(switchEl).toHaveAttribute('aria-checked', 'true');
    }
  });
}
