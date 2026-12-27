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
  test(`writing voice dialog ${name} (${width}x${height}) opens and shows controls`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockApis(page);
    await seedAuth(page);
    await page.goto('/notes');

    const takeNote = page.getByRole('button', { name: 'Take a note...' });
    await expect(takeNote).toBeVisible();
    await takeNote.click();

    const btn = page.getByRole('button', { name: 'My way of writing' });
    await expect(btn).toBeVisible();
    await btn.click();

    const dialog = page.getByRole('dialog', { name: 'My way of writing' });
    await expect(dialog).toBeVisible();

    const switchEl = page.getByRole('switch', { name: 'Use my way of writing' });
    await expect(switchEl).toBeVisible();

    const learnMailButton = page.getByRole('button', { name: 'Learn from my sent mail' });
    await expect(learnMailButton).toBeVisible();

    await learnMailButton.click();
    await expect(page.getByText(/Draft ready and switched on/)).toBeVisible();

    await page.screenshot({ path: `.tmp/writing-voice-dialog-${name}.png`, fullPage: true });
  });
}
