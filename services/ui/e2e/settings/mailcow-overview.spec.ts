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
    disk: { ok: true, data: { disk: '/dev/vda1', used: 53_687_091_200, total: 2_147_483_648_000, used_percent: 25 } },
    version: { ok: true, data: '2026-11' },
  },
};

async function mock(page: Page, overview: unknown): Promise<void> {
  await seedAuth(page);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route: Route) => {
    const req = route.request();
    const p = new URL(req.url()).pathname;
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/mail/mailcow/connection') return route.fulfill({ json: { configured: true, url: 'https://mail.example.com', auth: 'key', admin_user: '', own_certificate: false, has_secret: true } });
    if (p === '/api/mail/mailcow/overview') return route.fulfill({ json: overview });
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
  await expect(card).toContainText('Connect MailCow first, then this shows its numbers.');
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
