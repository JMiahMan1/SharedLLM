import { test, type Page } from '@playwright/test';

async function seedAuth(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'default', id: 1 }));
  });
}

async function mockApis(page: Page) {
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route) => {
    const url = route.request().url();
    if (url.includes('/api/workspaces')) {
      return route.fulfill({ json: { status: 'SUCCESS', workspaces: [{ id: 'ws1', display_name: 'SharedLLM' }] } });
    }
    if (url.includes('/api/writing/voice')) {
      const method = route.request().method();
      if (method === 'GET') return route.fulfill({ json: { enabled: false, description: '' } });
      return route.fulfill({ json: { ok: true, draft: 'You keep sentences short and warm.', samples_used: 3 } });
    }
    return route.fulfill({ json: {} });
  });
}

for (const { name, width, height } of [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
]) {
  test(`writing voice dialog ${name} ${width}x${height}`, async ({ page }, info) => {
    test.skip((info.project.use.viewport?.width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockApis(page);
    await seedAuth(page);
    await page.goto('/documents/ws1/Notes/sample.md');
    await page.waitForTimeout(1200);
    const btn = page.getByRole('button', { name: /my way of writing/i }).first();
    if (await btn.isVisible().catch(() => false)) {
      await btn.click();
      await page.waitForTimeout(500);
    }
    await page.screenshot({ path: `.tmp/writing-voice-dialog-${name}.png`, fullPage: true });
  });
}
