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
  await expect(page.getByRole('button', { name: 'Compose' })).toBeVisible();
  await page.getByRole('button', { name: 'Compose' }).click();
  await expect(page.getByRole('button', { name: /My way of writing/i })).toBeVisible();
}

for (const zoom of [1, 1.3]) {
  test(`"My way of writing" learns, saves and is readable at ${zoom * 100} % text`, async ({ page }, info) => {
    const saved: unknown[] = [];
    page.on('request', (request) => { if (request.method() === 'PUT' && request.url().endsWith('/api/writing/voice')) saved.push(request.postDataJSON()); });
    await openMail(page);
    await page.getByRole('button', { name: 'My way of writing' }).click();
    const dialog = page.getByRole('dialog', { name: 'My way of writing' });
    const useSwitch = dialog.getByRole('switch', { name: 'Use my way of writing' });
    await expect(useSwitch).toHaveAttribute('aria-checked', 'false');

    await dialog.getByRole('button', { name: 'Learn from my sent mail' }).click();
    await expect(dialog.getByLabel(/Your description/)).toHaveValue('You usually keep messages short and friendly.');
    await expect(dialog.getByText('Draft ready. Read it, change it if you like, then press Save.')).toBeVisible();
    // Learning fills a draft only - it must not switch on or save by itself.
    await expect(useSwitch).toHaveAttribute('aria-checked', 'false');
    expect(saved, 'a draft is not saved by itself').toEqual([]);

    if (zoom !== 1) await enlargeText(page, zoom);
    expect(await page.evaluate(findCutText)).toEqual([]);
    await expectNoHorizontalOverflow(page);
    if (page.viewportSize()!.width < 1024) await expectTapTargets(dialog); // A mouse needs no finger-sized buttons.
    await snap(page, info, `writing-voice-${zoom * 100}`);

    // The person turns it on and saves explicitly.
    await useSwitch.click();
    await expect(useSwitch).toHaveAttribute('aria-checked', 'true');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByText('Saved.')).toBeVisible();
    expect(saved).toEqual([{ enabled: true, description: 'You usually keep messages short and friendly.' }]);
  });
}
