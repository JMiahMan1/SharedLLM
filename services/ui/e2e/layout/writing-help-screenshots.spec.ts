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

// Word/OpenDocument editor screen
for (const { name, width, height } of [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
]) {
  test(`office editor ${name} screenshots: ${width}x${height}`, async ({ page }, info) => {
    test.skip((info.project.use.viewport?.width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockWorkspaceApis(page);
    await seedAuth(page);
    await page.goto('/documents/ws1/Notes/sample.docx');
    await page.waitForTimeout(1000);
    await page.screenshot({ path: `.tmp/office-editor-${name}.png`, fullPage: true });
  });

  test(`markdown editor ${name} screenshots: ${width}x${height}`, async ({ page }, info) => {
    test.skip((info.project.use.viewport?.width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockWorkspaceApis(page);
    await seedAuth(page);
    await page.goto('/documents/ws1/Notes/sample.md');
    await page.waitForTimeout(1000);
    await page.screenshot({ path: `.tmp/markdown-editor-${name}.png`, fullPage: true });
  });
}

for (const { name, width, height } of [
  { name: 'phone', width: 390, height: 844 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'desktop', width: 1440, height: 900 },
]) {
  test(`rich note editor ${name} screenshots: ${width}x${height}`, async ({ page }, info) => {
    test.skip((info.project.use.viewport?.width ?? 1000) < 500 && name === 'desktop', 'desktop only');
    await mockWorkspaceApis(page);
    await seedAuth(page);
    await page.goto('/notes');
    await page.waitForTimeout(1000);
    await page.screenshot({ path: `.tmp/rich-note-editor-${name}.png`, fullPage: true });
  });
}
