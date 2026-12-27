/**
 * Admin > Integrations > MailCow overview (services/mail/setup_routes.py
 * GET /mailcow/overview over gateway /api/mail/mailcow/overview): the numbers
 * card beside the connection card, hermetic: every API call is mocked. Runs at
 * every hermetic size, with enlarged text, checking no cut words, no sideways
 * scrolling and 44px tap targets.
 */
import { expect, test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const OVERVIEW = {
  configured: true,
  url: 'https://mail.example.com',
  parts: {
    mailboxes: { ok: true, data: { total: 4, active: 3, used_bytes: 51_539_607_552, last_sign_ins: { 'casey@example.com': 1_766_400_000 } } },
    domains: { ok: true, data: { total: 2, active: 1 } },
    queue: { ok: true, data: { waiting: 2 } },
    quarantine: { ok: true, data: { held: 3 } },
    services: { ok: true, data: { 'clamd-mailcow': 'running', 'postfix-mailcow': 'running', 'sogo-mailcow': 'stopped' } },
    disk: { ok: true, data: { disk: '/dev/vda1', used: '512G', total: '2.0T', used_percent: '25%' } },
    version: { ok: true, data: '2026-11' },
  },
};

const HISTORY = {
  status: 'SUCCESS',
  period: '90day',
  points: [
    { at: '2026-05-06T08:00:00Z', mailboxes_used: 50_000_000_000, mailboxes_total: 100, mailboxes_active: 40, queue_waiting: 1, quarantine_held: 0, disk_used_percent: 20, disk_used: 100_000_000_000, disk_total: 500_000_000_000 },
    { at: '2026-05-06T09:00:00Z', mailboxes_used: 60_000_000_000, mailboxes_total: 100, mailboxes_active: 45, queue_waiting: 2, quarantine_held: 1, disk_used_percent: 25, disk_used: 120_000_000_000, disk_total: 500_000_000_000 },
    { at: '2026-05-06T10:00:00Z', mailboxes_used: 70_000_000_000, mailboxes_total: 100, mailboxes_active: 50, queue_waiting: 3, quarantine_held: 2, disk_used_percent: 30, disk_used: 150_000_000_000, disk_total: 500_000_000_000 },
  ],
};

const EMPTY_HISTORY = { status: 'SUCCESS', period: '90day', points: [] };

// Period-specific history for the Day-switch test: day returns 2 points with a
// distinctive mailboxes_used value (111 GiB) that 90-day does not have, so the
// test proves the click triggered a real fetch with period=day.
const DAY_HISTORY = {
  status: 'SUCCESS',
  period: 'day',
  points: [
    { at: '2026-05-06T08:00:00Z', mailboxes_used: 111_000_000_000, mailboxes_total: 100, mailboxes_active: 40, queue_waiting: 1, quarantine_held: 0, disk_used_percent: 20, disk_used: 100_000_000_000, disk_total: 500_000_000_000 },
    { at: '2026-05-06T09:00:00Z', mailboxes_used: 112_000_000_000, mailboxes_total: 100, mailboxes_active: 45, queue_waiting: 2, quarantine_held: 1, disk_used_percent: 25, disk_used: 120_000_000_000, disk_total: 500_000_000_000 },
  ],
};
const historyByPeriod = (period: string) => (period === 'day' ? DAY_HISTORY : HISTORY);

const LOG_LINES = {
  postfix: [
    { time: '2026-12-23T10:11:12Z', level: 'info', text: 'postfix/smtpd: connect from unknown[203.0.113.9]' },
    { time: '2026-12-23T10:11:13Z', level: 'warning', text: 'postfix/cleanup: milter-reject: END-OF-MESSAGE from mail.other.example[203.0.113.8]: 4.7.1 spam; from=<a***@example.org> to=<b***@example.net>' },
    { time: '2026-12-23T10:11:14Z', level: 'error', text: 'postfix/smtp: 4B2C12345: to=<r***@example.net>, relay=mail.example.net[198.51.100.20]:25, delay=0.42, status=deferred (temporary failure while talking to mail.example.net[198.51.100.20]:25: this is a very long real-looking delivery status line that should wrap fully on a small phone without cutting any word)' },
  ],
  dovecot: [
    { time: '2026-12-23T10:12:00Z', level: 'info', text: 'dovecot: imap-login: Login: user=<c***@example.org>, method=PLAIN, rip=203.0.113.7, lip=192.0.2.10' },
  ],
  'rspamd-history': [
    { time: '2026-12-23T10:13:00Z', level: 'warning', text: 'reject; from p***@example.com; to r***@example.org score 12.5' },
  ],
  netfilter: [
    { time: '2026-12-23T10:14:00Z', level: 'error', text: '1.2.3.4 matched rule id 3 (warning: dovecot: 1.2.3.4, user=<h***@example.org>)' },
  ],
};

async function mock(page: Page, overview: unknown, history: unknown = HISTORY, logs: Record<string, unknown> = LOG_LINES): Promise<void> {
  await seedAuth(page);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route: Route) => {
    const req = route.request();
    const p = new URL(req.url()).pathname;
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/mail/mailcow/connection') return route.fulfill({ json: { configured: true, url: 'https://mail.example.com', auth: 'key', admin_user: '', own_certificate: false, has_secret: true } });
    if (p === '/api/mail/mailcow/overview') return route.fulfill({ json: overview });
    if (p === '/api/mail/mailcow/logs') {
      const kind = new URL(req.url()).searchParams.get('kind') || 'postfix';
      const lines = (logs as Record<string, unknown[]>)[kind];
      if (lines === undefined) return route.fulfill({ json: { configured: true, kind, ok: false, message: 'Could not load this log part.', hint: 'Try again.', lines: [] } });
      if (typeof (logs as Record<string, unknown>)._error === 'string' && kind === (logs as Record<string, unknown>)._errorKind) {
        return route.fulfill({ json: { configured: true, kind, ok: false, message: (logs as Record<string, unknown>)._error, hint: 'Check the MailCow connection.', lines: [] } });
      }
      if ((logs as Record<string, unknown>)._configured === false) return route.fulfill({ json: { configured: false, kind, lines: [] } });
      return route.fulfill({ json: { configured: true, kind, ok: true, lines } });
    }
    if (p === '/api/mail/mailcow/history') {
      const period = new URL(req.url()).searchParams.get('period') || '90day';
      const resolved = typeof history === 'function' ? (history as (p: string) => unknown)(period) : history;
      return route.fulfill({ json: resolved });
    }
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS' } });
    if (/\/api\/(health|info)\b/.test(p)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(p)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    if (/\/api\/telemetry\//.test(p)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
}

async function look(page: Page, info: { outputPath: (name: string) => string }, testId: string, name: string): Promise<void> {
  const panel = page.getByTestId(testId);
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(panel);
  await panel.screenshot({ path: info.outputPath(`${name}.png`) });
  const own = await panel.evaluate((el) => {
    const words = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const texts: string[] = [];
    while (words.nextNode()) texts.push((words.currentNode.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 60));
    return texts;
  });
  const cut = (await page.evaluate(findCutText)).filter((fault) => !fault.startsWith('covered by') && own.includes(/"([^"]*)"$/.exec(fault)?.[1] ?? ''));
  expect(cut).toEqual([]);
}

test('an admin sees the numbers, and a failing part says why', async ({ page }, info) => {
  await mock(page, {
    ...OVERVIEW,
    parts: { ...OVERVIEW.parts, services: { ok: false, message: 'MailCow said: access denied', hint: 'An admin key is needed for the services.' } },
  });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card).toContainText('MailCow overview');
  await expect(card).toContainText('4 (3 active)');
  await expect(card).toContainText('2 (1 active)');
  await expect(card).toContainText('Waiting in the queue');
  await expect(card).toContainText('Held by the quarantine');
  await expect(card).toContainText('Services unavailable');
  await expect(card).toContainText('MailCow said: access denied');
  await expect(card).toContainText('An admin key is needed for the services.');
  await expect(card).toContainText('Disk usage');
  await expect(card).toContainText('25%');
  await expect(card).toContainText('MailCow version');
  await expect(card).toContainText('2026-11');
  await expect(card.getByRole('button', { name: 'Try again' })).toBeVisible();
  await look(page, info, 'mailcow-overview-card', '1-numbers');
});

test('the whole overview failing offers Try again', async ({ page }, info) => {
  await mock(page, { detail: 'Only an admin or a parent can see the MailCow overview' });
  await page.route((u: URL) => u.pathname === '/api/mail/mailcow/overview', (route) => route.fulfill({ status: 403, json: { detail: 'Only an admin or a parent can see the MailCow overview' } }));
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card).toContainText('Only an admin or a parent can see the MailCow overview');
  await expect(card.getByRole('button', { name: 'Try again' })).toBeVisible();
  await look(page, info, 'mailcow-overview-card', '2-refused');
});

test('without a connection it asks to connect first', async ({ page }, info) => {
  await mock(page, { configured: false, parts: {} });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card).toContainText('Connect MailCow first, then this shows its numbers and history.');
  await expect(card.getByRole('button', { name: 'Try again' })).toHaveCount(0);
  await look(page, info, 'mailcow-overview-card', '3-not-configured');
});

test('the numbers hold up at 320 px with enlarged text', async ({ page }, info) => {
  await mock(page, OVERVIEW);
  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card).toContainText('Mailboxes');
  await enlargeText(page, 1.3);
  await look(page, info, 'mailcow-overview-card', '4-small-text');
});

test('logs show newest lines and can be filtered by part, level and words', async ({ page }, info) => {
  await mock(page, OVERVIEW);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/admin/integrations');
  const logs = page.getByTestId('mailcow-logs-section');
  await logs.scrollIntoViewIfNeeded();
  await expect(logs.getByRole('heading', { name: 'Logs' })).toBeVisible();
  await expect(logs.getByTestId('mailcow-log-line')).toHaveCount(3);
  await expect(logs).toContainText('postfix/smtpd');
  await expect(logs).toContainText('a***@example.org');
  await expect(logs).not.toContainText('alice.sender@example.org');

  await logs.getByTestId('mailcow-logs-kind').selectOption('dovecot');
  await expect(logs.getByTestId('mailcow-log-line')).toHaveCount(1);
  await expect(logs).toContainText('c***@example.org');

  await logs.getByTestId('mailcow-logs-kind').selectOption('postfix');
  await logs.getByTestId('mailcow-logs-level').selectOption('error');
  await expect(logs.getByTestId('mailcow-log-line')).toHaveCount(1);
  await expect(logs).toContainText('status=deferred');

  await logs.getByTestId('mailcow-logs-level').selectOption('all');
  await logs.getByTestId('mailcow-logs-words').fill('milter-reject');
  await expect(logs.getByTestId('mailcow-log-line')).toHaveCount(1);
  await expect(logs).toContainText('a***@example.org');

  await logs.getByRole('button', { name: 'Load logs again' }).click();
  await expect(logs.getByTestId('mailcow-log-line')).toHaveCount(1);
  await enlargeText(page, 1.3);
  await look(page, info, 'mailcow-logs-section', '5-logs-filtered');
});

test('logs show an empty state and an error state in plain words', async ({ page }, info) => {
  await mock(page, OVERVIEW, HISTORY, { postfix: [], dovecot: [], 'rspamd-history': [], netfilter: [] });
  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto('/admin/integrations');
  await page.waitForResponse('**/api/mail/mailcow/logs');
  const logs = page.getByTestId('mailcow-logs-section');
  await logs.scrollIntoViewIfNeeded();
  await expect(logs.getByText('No log lines to show')).toBeVisible();
  await expect(logs.getByText('There are no lines for this part right now.')).toBeVisible();
  await enlargeText(page, 1.3);
  await look(page, info, 'mailcow-logs-section', '6-logs-empty');

  await mock(page, OVERVIEW);
  await page.goto('/admin/integrations');
  await page.waitForResponse('**/api/mail/mailcow/logs');
  const logsFilter = page.getByTestId('mailcow-logs-section');
  await logsFilter.scrollIntoViewIfNeeded();
  await expect(logsFilter.getByTestId('mailcow-log-line')).toHaveCount(3);
  await logsFilter.getByTestId('mailcow-logs-words').fill('zzzz-no-match');
  await expect(logsFilter.getByText('No log lines to show')).toBeVisible();
  await expect(logsFilter.getByText('Nothing matches this level or these words. Try another filter.')).toBeVisible();

  await mock(page, OVERVIEW, HISTORY, { postfix: [], _error: 'MailCow did not answer as expected', _errorKind: 'postfix' });
  await page.goto('/admin/integrations');
  await page.waitForResponse('**/api/mail/mailcow/logs');
  const logsErr = page.getByTestId('mailcow-logs-section');
  await logsErr.scrollIntoViewIfNeeded();
  await expect(logsErr.getByText('Could not load these logs')).toBeVisible();
  await expect(logsErr.getByText('MailCow did not answer as expected')).toBeVisible();
  await look(page, info, 'mailcow-logs-section', '7-logs-error');
});

test('log lines stay whole on a 320 px screen with enlarged text', async ({ page }, info) => {
  await mock(page, OVERVIEW);
  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto('/admin/integrations');
  const logs = page.getByTestId('mailcow-logs-section');
  await logs.scrollIntoViewIfNeeded();
  await expect(logs.getByTestId('mailcow-log-line').first()).toBeVisible();
  await enlargeText(page, 1.3);
  await expect(logs).toContainText('status=deferred');
  await look(page, info, 'mailcow-logs-section', '8-logs-small-text');
});

test('history charts show with Day/Week/90-day picker', async ({ page }, info) => {
  await mock(page, OVERVIEW, HISTORY);
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card.getByRole('heading', { name: 'History' })).toBeVisible();
  await expect(card.getByTestId('mailcow-history-mailboxes-used')).toBeVisible();
  await expect(card.getByTestId('mailcow-history-queue-waiting')).toBeVisible();
  await expect(card.getByTestId('mailcow-history-quarantine-held')).toBeVisible();
  await expect(card.getByTestId('mailcow-history-disk-usage-%')).toBeVisible();
  await expect(card.getByTestId('period-90day')).toHaveAttribute('aria-checked', 'true');
  await look(page, info, 'mailcow-overview-card', '9-history');
});

test('switching to Day shows hourly times', async ({ page }, info) => {
  await mock(page, OVERVIEW, historyByPeriod);
  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  const chart = card.getByTestId('mailcow-history-mailboxes-used');
  await expect(chart).toBeVisible();
  const before = (await chart.locator('figcaption').innerText()).trim();
  // 90-day view shows the 90-day data (46.6 GiB from the first point).
  await expect(card).toContainText('46.6 GiB');
  await card.getByTestId('period-day').click();
  await expect(card.getByTestId('period-day')).toHaveAttribute('aria-checked', 'true');
  await expect(card.getByTestId('period-90day')).toHaveAttribute('aria-checked', 'false');
  await expect(chart).toBeVisible();
  await expect.poll(async () => (await chart.locator('figcaption').innerText()).trim()).not.toBe(before);
  await expect.poll(async () => (await chart.locator('figcaption').innerText())).toContain(':');
  // Day view fetched period=day and shows the Day-only value (103 GiB), not the 90-day value.
  await expect(card).toContainText('103 GiB');
  await expect(card).not.toContainText('46.6 GiB');
  // Switch back to 90-day: the 90-day value returns and the Day-only value is gone.
  await card.getByTestId('period-90day').click();
  await expect(card).toContainText('46.6 GiB');
  await expect(card).not.toContainText('103 GiB');
  await enlargeText(page, 1.3);
  await look(page, info, 'mailcow-overview-card', '10-history-day');
});

test('no history yet state shows a clear message', async ({ page }, info) => {
  await mock(page, OVERVIEW, EMPTY_HISTORY);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card.getByText('No MailCow history yet. History is collected once an hour.')).toBeVisible();
  await look(page, info, 'mailcow-overview-card', '11-no-history');
});

test('not connected state shows no history section', async ({ page }, info) => {
  await mock(page, { configured: false, parts: {} }, EMPTY_HISTORY);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-overview-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card.getByText('Connect MailCow first, then this shows its numbers and history.')).toBeVisible();
  await expect(card.getByRole('heading', { name: 'History' })).toHaveCount(0);
  await expect(card.getByRole('group', { name: 'History period' })).toHaveCount(0);
  await expect(card.getByTestId('mailcow-history-mailboxes-used')).toHaveCount(0);
  await expect(card.getByTestId('mailcow-history-disk-usage-%')).toHaveCount(0);
  await look(page, info, 'mailcow-overview-card', '12-not-connected');
});
