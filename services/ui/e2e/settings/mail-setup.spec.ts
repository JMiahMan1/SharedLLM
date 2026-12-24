/**
 * Setting up a mailbox (Mail > Manage accounts) and connecting MailCow
 * (Admin > Integrations), hermetic: every API call is mocked. Runs on a
 * desktop, phones and tablets, with long names and with enlarged text.
 */
import { expect, test, type Page, type Route, type TestInfo } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const LONG = 'bartholomew.maximilian.featherstonehaugh-worthington@household-mail.example.com';
const step = (name: string, ok: boolean, message: string, hint = '') => ({ step: name, ok, message, hint });
const GOOD = [
  { protocol: 'imap', name: 'Incoming mail (IMAP)', ok: true, steps: [step('reach', true, 'mail.example.com answers on port 993'), step('read', true, '14 folders, 3 unread in the inbox')] },
  { protocol: 'smtp', name: 'Outgoing mail (SMTP)', ok: true, steps: [step('reach', true, 'mail.example.com answers on port 465'), step('sender', true, `The server lets you send as ${LONG}`)] },
];
const WRONG = [
  GOOD[0],
  { ...GOOD[1], ok: false, steps: [GOOD[1].steps[0], step('sign_in', false, 'This mailbox needs an app password', "Two-step sign-in is on. Make an app password in the mailbox's settings and use it here.")] },
];

async function mock(page: Page) {
  await seedAuth(page);
  const accounts: Record<string, unknown>[] = [
    { id: 'primary', label: 'Household mail', provider: 'mailcow', from_address: 'home@example.com' },
    {
      id: '7', label: '', provider: 'generic_imap', from_address: LONG, imap_host: 'mail.example.com', imap_port: 993, imap_tls: true,
      imap_user: LONG, smtp_host: 'mail.example.com', smtp_port: 587, smtp_tls: true, smtp_user: '', dav_url: '',
    },
  ];
  const connection = { configured: false, url: '', auth: 'key', admin_user: '', own_certificate: false, has_secret: false };
  const sent: { path: string; body: Record<string, unknown> }[] = [];
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/') || u.pathname === '/health', async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body = req.method() === 'GET' || req.method() === 'DELETE' ? {} : ((req.postDataJSON() ?? {}) as Record<string, unknown>);
    if (path === '/api/users/me') return route.fallback();
    if (path.startsWith('/api/mail/') && req.method() !== 'GET') sent.push({ path, body });
    if (path === '/api/mail/accounts') {
      if (req.method() === 'POST') accounts.push({ id: '8', provider: 'generic_imap', ...body });
      return route.fulfill({ json: req.method() === 'POST' ? { id: '8' } : { accounts } });
    }
    if (path === '/api/mail/account') return route.fulfill({ json: { linked: true, address: 'home@example.com', provider: 'mailcow' } });
    if (path === '/api/mail/folders') return route.fulfill({ json: { folders: [{ name: 'INBOX', flags: [], special_use: '' }] } });
    if (path === '/api/mail/messages') return route.fulfill({ json: { folder: 'INBOX', page: 1, page_size: 25, total: 0, messages: [] } });
    if (path === '/api/mail/accounts/discover') {
      return route.fulfill({ json: { found: true, source: 'dns', settings: { imap_host: 'mail.example.com', imap_port: 993, imap_tls: true, smtp_host: 'mail.example.com', smtp_port: 465, smtp_tls: true } } });
    }
    if (path === '/api/mail/accounts/test') {
      const good = body.imap_pass === 'right' || (!body.imap_pass && Boolean(body.account_id));
      return route.fulfill({ json: { ok: good, results: good ? GOOD : WRONG } });
    }
    if (path === '/api/mail/mailcow/mailboxes') {
      return route.fulfill({ json: { configured: true, suggested: LONG, mailboxes: [{ address: LONG, name: 'Bartholomew-Maximilian Featherstonehaugh-Worthington' }, { address: 'robin@example.com', name: 'Robin' }] } });
    }
    if (path === '/api/mail/mailcow/link') return route.fulfill({ json: { ok: body.password === 'right', results: body.password === 'right' ? GOOD : WRONG } });
    if (path === '/api/mail/mailcow/connection/test') {
      return route.fulfill({ json: body.secret === 'right' ? { ok: true, url: 'https://mail.example.com', version: '2026-11', mailboxes: 6 }
        : { ok: false, message: 'MailCow does not accept keys from this address', hint: "In MailCow, add this server's address to the allowed addresses of the API key." } });
    }
    if (path === '/api/mail/mailcow/connection') {
      if (req.method() === 'PUT') Object.assign(connection, { configured: true, url: 'https://mail.example.com', has_secret: true });
      return route.fulfill({ json: connection });
    }
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS' } });
    if (/\/api\/(health|info)\b/.test(path)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(path)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    if (/\/api\/telemetry\//.test(path)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  return sent;
}

async function look(page: Page, info: TestInfo, testId: string, name: string) {
  const panel = page.getByTestId(testId);
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(panel);
  await panel.screenshot({ path: info.outputPath(`${name}.png`) });
  // Only this panel's own words: the rest of the page has its own tests. The
  // fixed bars lie over a panel that is longer than the screen until it is scrolled.
  const own = await panel.evaluate((el) => {
    const words = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const texts = [...el.querySelectorAll('input')].map((field) => field.placeholder);
    while (words.nextNode()) texts.push((words.currentNode.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 60));
    return texts;
  });
  const cut = (await page.evaluate(findCutText)).filter((fault) => !fault.startsWith('covered by') && own.includes(/"([^"]*)"$/.exec(fault)?.[1] ?? ''));
  expect(cut).toEqual([]);
}

test('a person finds, tests and adds their own address', async ({ page }, info) => {
  const sent = await mock(page);
  await page.goto('/mail');
  await page.getByTestId('mail-manage-accounts').click();
  await expect(page.getByText('Set up by an admin')).toBeVisible();
  await look(page, info, 'mail-account-manager', '1-list');
  await page.getByTestId('mail-account-add').click();
  await expect(page.getByTestId('mail-choice-mailcow')).toBeVisible();
  await look(page, info, 'mail-account-manager', '2-choices');
  await page.getByTestId('mail-choice-address').click();
  await page.getByLabel('Mail address').fill(LONG);
  await page.getByLabel('Password', { exact: true }).fill('wrong');
  await look(page, info, 'mail-account-manager', '3-address');
  await page.getByRole('button', { name: 'Find my settings' }).click();
  await expect(page.getByLabel('Incoming server')).toHaveValue('mail.example.com');
  await page.getByRole('button', { name: 'Test and save' }).click();
  await expect(page.getByText('This mailbox needs an app password').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save anyway' })).toBeVisible();
  await look(page, info, 'mail-account-manager', '4-failed');
  expect(sent.some((call) => call.path === '/api/mail/accounts')).toBe(false);
  await page.getByLabel('Password', { exact: true }).fill('right');
  await page.getByRole('button', { name: 'Test and save' }).click();
  await expect(page.getByText('The account is added.')).toBeVisible();
  expect(sent.at(-1)?.body).toMatchObject({ imap_host: 'mail.example.com', imap_user: LONG, smtp_port: 465, smtp_tls: true });
});

test('a person links their MailCow mailbox with enlarged text', async ({ page }, info) => {
  await mock(page);
  await page.goto('/mail');
  await page.getByTestId('mail-manage-accounts').click();
  await enlargeText(page, 1.3);
  await page.getByTestId('mail-account-add').click();
  await page.getByTestId('mail-choice-mailcow').click();
  await expect(page.getByRole('radio', { name: LONG })).toBeChecked();
  await page.getByLabel('Password of this mailbox').fill('wrong');
  await page.getByRole('button', { name: 'Link this mailbox' }).click();
  await expect(page.getByText('This mailbox needs an app password').first()).toBeVisible();
  await look(page, info, 'mail-account-manager', '5-mailcow');
  await page.getByLabel('Password of this mailbox').fill('right');
  await page.getByRole('button', { name: 'Link this mailbox' }).click();
  await expect(page.getByText('Your mailbox is linked.')).toBeVisible();
});

test('changing an account keeps its settings and shows what it really uses', async ({ page }, info) => {
  const sent = await mock(page);
  await page.goto('/mail');
  await page.getByTestId('mail-manage-accounts').click();
  await page.getByRole('button', { name: `Edit ${LONG}` }).click();
  await expect(page.getByLabel('Incoming server')).toHaveValue('mail.example.com');
  await expect(page.getByLabel('Encryption').nth(1)).toHaveValue('starttls');
  await page.getByLabel('Encryption').nth(1).selectOption('direct');
  await expect(page.getByLabel('Outgoing port')).toHaveValue('465');
  await page.getByText('More settings').click();
  await look(page, info, 'mail-account-manager', '6-edit');
  await page.getByRole('button', { name: 'Test and save' }).click();
  await expect(page.getByText('The changes are saved.')).toBeVisible();
  expect(sent.at(-1)?.body).not.toHaveProperty('imap_pass');
});

test('an admin connects MailCow', async ({ page }, info) => {
  await mock(page);
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-card');
  await card.scrollIntoViewIfNeeded();
  await card.getByRole('button', { name: 'Connect' }).click();
  await card.getByLabel('MailCow address').fill('mail.example.com');
  await card.getByLabel('API key', { exact: true }).fill('wrong');
  await card.getByRole('button', { name: 'Test and save' }).click();
  await expect(card.getByText('MailCow does not accept keys from this address')).toBeVisible();
  await look(page, info, 'mailcow-card', '7-connect');
  await card.getByLabel('API key', { exact: true }).fill('right');
  await card.getByRole('button', { name: 'Test and save' }).click();
  await expect(card.getByText('MailCow is connected, with 6 mailboxes.')).toBeVisible();
  await expect(card.getByText('Connected to https://mail.example.com')).toBeVisible();
  await look(page, info, 'mailcow-card', '8-connected');
});
