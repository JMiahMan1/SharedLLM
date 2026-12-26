import { test, expect, type Page } from '@playwright/test';
import { isServerCall } from '../fixtures/serverCalls';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const ACCOUNT = { linked: true, address: 'casey@mail.invalid', provider: 'mailcow', account_id: 'primary' };
const ACCOUNTS = [{ id: 'primary', label: 'MailCow', provider: 'mailcow', from_address: 'casey@mail.invalid' }];
const FOLDERS = [{ name: 'INBOX', flags: [], special_use: '' }, { name: 'Sent', flags: [], special_use: 'sent' }];
const MESSAGES = {
  folder: 'INBOX', page: 1, page_size: 25, total: 1,
  messages: [{ uid: 1, subject: 'Hello', sender: 'Robin <robin@mail.invalid>', date: '2026-12-20T10:00:00Z', seen: false, flagged: false, snippet: 'Hi there', size: 100 }],
};
const MESSAGE = { ...MESSAGES.messages[0], text_body: 'Hi there', html_body: '<p>Hi there</p>', attachments: [] };

async function openMail(page: Page): Promise<void> {
  await page.addInitScript(() => {
    localStorage.setItem('jarvis_api_key', 'test-token');
    localStorage.setItem('jarvis_user', JSON.stringify({ id: 1, username: 'casey', family_role: 'mother', is_admin: false }));
  });
  await page.route(isServerCall, async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    if (p === '/api/mail/accounts') return route.fulfill({ json: { accounts: ACCOUNTS } });
    if (p === '/api/mail/account') return route.fulfill({ json: ACCOUNT });
    if (p === '/api/mail/folders') return route.fulfill({ json: { folders: FOLDERS } });
    if (p === '/api/mail/messages' && !/\/messages\//.test(p)) return route.fulfill({ json: MESSAGES });
    if (/\/api\/mail\/messages\/\d+$/.test(p)) return route.fulfill({ json: MESSAGE });
    if (p === '/api/mail/connection/test') return route.fulfill({ json: { imap: { ok: true, error: null }, smtp: { configured: true, ok: true, error: null } } });
    if (p === '/api/writing/voice' && route.request().method() === 'GET') {
      return route.fulfill({ json: { enabled: false, description: '' } });
    }
    if (p === '/api/writing/voice' && route.request().method() === 'PUT') {
      return route.fulfill({ json: route.request().postDataJSON() });
    }
    if (p === '/api/writing/voice' && route.request().method() === 'DELETE') {
      return route.fulfill({ json: { ok: true } });
    }
    if (p === '/api/writing/voice/learn') {
      return route.fulfill({ json: { ok: true, draft: 'You usually keep messages short and friendly.', samples_used: 8 } });
    }
    return route.fulfill({ json: {} });
  });
  await page.goto('/mail');
  await expect(page.getByRole('button', { name: /New message/i })).toBeVisible();
  await page.getByRole('button', { name: /New message/i }).click();
  await expect(page.getByRole('button', { name: /My way of writing/i })).toBeVisible();
}

for (const width of [320, 360]) {
  test(`writing voice dialog fits at ${width}px (100% and 130% text)`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 800 });
    await openMail(page);

    await page.getByRole('button', { name: /My way of writing/i }).click();
    const dialog = page.getByRole('dialog', { name: /My way of writing/i });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('switch', { name: /Use my way of writing/i })).toBeVisible();
    await expect(dialog.getByLabel(/Your description/i)).toBeVisible();
    await expect(dialog.getByRole('button', { name: /Learn from my sent mail/i })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Save' })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Delete' })).toBeVisible();

    await expectNoHorizontalOverflow(page);
    expect((await page.evaluate(findCutText))).toEqual([]);
    await expectTapTargets(dialog);

    await enlargeText(page);
    await expectNoHorizontalOverflow(page);
    expect((await page.evaluate(findCutText))).toEqual([]);
    await expectTapTargets(dialog);

    await snap(page, info, `writing-voice-${width}`);
  });
}
