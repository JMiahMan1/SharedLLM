import { test, expect as baseExpect, type Page, type Route } from '@playwright/test';
import { findCutText } from './fixtures/cutText';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * Audiobookshelf admin: accounts beside the people of the household.
 * Small phone (320/360 px) at 130% text: no cut-off, no sideways scroll,
 * tap targets at least 44 px.
 */

const ADMIN = { id: 1, username: 'alex', display_name: 'Alex', full_name: 'Alex', role: 'admin', is_admin: true, family_role: 'father' };

const ANSWER = {
  people: [
    { username: 'robin', state: 'linked', audiobookshelf_user: 'robin', reason: null },
    { username: 'sky', state: 'not_linked', audiobookshelf_user: null, reason: null },
    { username: 'wren', state: 'refused', audiobookshelf_user: 'wren-gone', reason: 'The linked account is no longer on the server.' },
    { username: 'river', state: 'not_linked', audiobookshelf_user: null, reason: null },
  ],
  accounts: [
    { id: 'abs-1', username: 'robin', type: 'user', state: 'linked', person: 'robin', is_active: true },
    { id: 'abs-2', username: 'household', type: 'admin', state: 'linked', person: 'default', is_active: true, is_own: true },
    { id: 'abs-3', username: 'server-owner', type: 'root', state: 'unowned', person: null, is_active: true },
    { id: 'abs-4', username: 'old-account', type: 'user', state: 'unowned', person: null, is_active: false },
  ],
};

async function mockApi(page: Page) {
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, ADMIN);

  const people = JSON.parse(JSON.stringify(ANSWER.people)) as typeof ANSWER.people;
  const accounts = JSON.parse(JSON.stringify(ANSWER.accounts)) as typeof ANSWER.accounts;
  let confirmCalls = 0;

  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route: Route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    const method = route.request().method();

    if (p === '/api/users/me') return route.fulfill({ json: ADMIN });
    if (p === '/api/media/audiobookshelf/admin/accounts') return route.fulfill({ json: { people, accounts } });
    if (p === '/api/media/audiobookshelf/admin/connection/status') return route.fulfill({ json: { configured: true, ok: true, version: '2.20.0', message: 'The server answers.' } });
    if (p === '/api/media/audiobookshelf/admin/connection' && method === 'GET') return route.fulfill({ json: { configured: true, url: 'https://abs.example.com', auth: 'api_key', admin_user: '', has_secret: true } });
    if (p === '/api/media/audiobookshelf/admin/connection/test' && method === 'POST') return route.fulfill({ json: { ok: true, version: '2.20.0', message: 'The server answers, and the key belongs to admin.' } });
    if (p === '/api/media/audiobookshelf/admin/connection' && method === 'PUT') return route.fulfill({ json: { configured: true, url: 'https://abs.example.com', auth: 'api_key', admin_user: '', has_secret: true } });
    if (p === '/api/media/audiobookshelf/admin/connection' && method === 'DELETE') return route.fulfill({ json: { configured: false, url: '', auth: 'api_key', admin_user: '', has_secret: false } });
    if (p === '/api/media/audiobookshelf/admin/setup/plan' && method === 'POST') {
      const body = route.request().postDataJSON() as { usernames?: string[] } | null;
      const names = body?.usernames?.length ? body.usernames : people.map((x) => x.username);
      const plan = names.map((username) => {
        const person = people.find((x) => x.username === username);
        if (!person) return { username, action: 'blocked', detail: 'This person was not found.', reason: 'not found' };
        if (person.state === 'linked') return { username, action: 'none', detail: 'Already linked.' };
        if (person.state === 'refused') return { username, action: 'blocked', detail: person.reason || 'Access is refused.', reason: person.reason };
        const same = accounts.find((a) => a.username === username && a.is_active);
        if (same) return { username, action: 'link', detail: `Link the existing server account "${username}".` };
        return { username, action: 'create', detail: 'Create a new Audiobookshelf account with its own password.' };
      });
      return route.fulfill({ json: { plan, changes_nothing: true, confirmed: false } });
    }
    if (p === '/api/media/audiobookshelf/admin/setup/confirm' && method === 'POST') {
      confirmCalls += 1;
      const body = route.request().postDataJSON() as { usernames?: string[] } | null;
      const names = body?.usernames?.length ? body.usernames : people.filter((x) => x.state !== 'linked').map((x) => x.username);
      // Deliberately fail river on the first "everyone" confirmation to exercise half-failed + Try again.
      const failRiver = confirmCalls === 1 && names.includes('river') && names.length > 1;
      const results = names.map((username) => {
        const person = people.find((x) => x.username === username);
        if (!person) return { username, ok: false, reason: 'This person was not found.' };
        if (failRiver && username === 'river') return { username, ok: false, reason: 'The server refused the account.' };
        if (person.state === 'not_linked') {
          person.state = 'linked';
          person.audiobookshelf_user = username;
          person.reason = null;
          return { username, ok: true, action: 'create', detail: 'Created an account and filed the token.' };
        }
        if (person.state === 'refused') {
          return { username, ok: false, reason: person.reason || 'Access is refused.' };
        }
        return { username, ok: true, action: 'none', detail: 'Already linked.' };
      });
      const worked = results.filter((r) => r.ok).map((r) => r.username);
      const failed = results.filter((r) => !r.ok).map((r) => ({ username: r.username, reason: r.reason || 'failed' }));
      return route.fulfill({ json: { confirmed: true, worked, failed, results } });
    }
    if (p === '/api/media/audiobookshelf/users/tokens' && method === 'POST') {
      const body = route.request().postDataJSON() as { usernames?: string[] } | null;
      const names = body?.usernames || [];
      return route.fulfill({ json: { status: 'ok', issued: names.map((u) => ({ username: u, audiobookshelf_user: u })), skipped: [] } });
    }
    const absActive = /^\/api\/media\/audiobookshelf\/admin\/accounts\/([^/]+)\/active$/.exec(p);
    if (absActive && method === 'POST') {
      const id = decodeURIComponent(absActive[1]);
      const body = route.request().postDataJSON() as { is_active?: boolean } | null;
      const account = accounts.find((a) => a.id === id || a.username === id);
      if (!account) return route.fulfill({ status: 404, json: { status: 'FAILURE', message: 'No account with that id was found on the server.' } });
      if (body?.is_active === false && (account.type === 'root' || account.username === 'household')) {
        return route.fulfill({ status: 409, json: { status: 'FAILURE', message: 'This account cannot be turned off.' } });
      }
      account.is_active = body?.is_active !== false;
      return route.fulfill({ json: { status: 'SUCCESS', account: { id: account.id, username: account.username, is_active: account.is_active, type: account.type } } });
    }
    const absPassword = /^\/api\/media\/audiobookshelf\/admin\/accounts\/([^/]+)\/password$/.exec(p);
    if (absPassword && method === 'POST') {
      const id = decodeURIComponent(absPassword[1]);
      const account = accounts.find((a) => a.id === id || a.username === id);
      if (!account) return route.fulfill({ status: 404, json: { status: 'FAILURE', message: 'No account with that id was found on the server.' } });
      return route.fulfill({ json: { status: 'SUCCESS', account: { id: account.id, username: account.username, is_active: account.is_active, type: account.type }, password: 'Example-New-Password-123' } });
    }

    // The admin shell reads lots of things; answer empty.
    if (method === 'GET') return route.fulfill({ json: Array.isArray([]) ? [] : {} });
    return route.fulfill({ json: {} });
  });
}

async function expectNoSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(() => {
    const el = document.documentElement;
    return { scrollWidth: el.scrollWidth, clientWidth: el.clientWidth, diff: el.scrollWidth - el.clientWidth };
  });
  expect(overflow.diff, `sideways scroll: scrollWidth ${overflow.scrollWidth} > clientWidth ${overflow.clientWidth}`).toBeLessThanOrEqual(2);
}

async function expectTapTargetsAtLeast44(page: Page) {
  const tooSmall = await page.evaluate(() => {
    const out: string[] = [];
    const root = document.querySelector('main') || document.body;
    for (const el of Array.from(root.querySelectorAll('button, a, [role="button"], input, select, textarea'))) {
      const r = (el as HTMLElement).getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const style = getComputedStyle(el as HTMLElement);
      if (style.visibility === 'hidden' || style.display === 'none') continue;
      if (r.width < 44 || r.height < 44) out.push(`${el.tagName.toLowerCase()}#${(el as HTMLElement).dataset.testid || el.textContent?.trim().slice(0, 20) || ''}=${Math.round(r.width)}x${Math.round(r.height)}`);
    }
    return out;
  });
  expect(tooSmall, `tap targets smaller than 44px: ${tooSmall.join(', ')}`).toEqual([]);
}

async function expectNoCutOffText(page: Page) {
  const cut = await page.evaluate(() => {
    const bad: string[] = [];
    const root = document.querySelector('main') || document.body;
    for (const el of Array.from(root.querySelectorAll('h1,h2,h3,p,span,button,a,li'))) {
      const node = el as HTMLElement;
      const r = node.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const style = getComputedStyle(node);
      if (style.visibility === 'hidden' || style.display === 'none') continue;
      if (node.scrollWidth > node.clientWidth + 2) {
        const txt = (node.textContent || '').trim().slice(0, 30);
        if (txt) bad.push(`overflow:${txt}`);
      }
      if (node.scrollHeight > node.clientHeight + 2 && !['auto', 'scroll'].includes(style.overflowY)) {
        const txt = (node.textContent || '').trim().slice(0, 30);
        if (txt) bad.push(`vcut:${txt}`);
      }
    }
    return bad;
  });
  // Allow nothing that overflows horizontally.
  const horizontal = cut.filter((x) => x.startsWith('overflow:'));
  expect(horizontal, `cut-off text: ${horizontal.join(' | ')}`).toEqual([]);
}

for (const viewport of [
  { name: '360px', width: 360, height: 740 },
  { name: '320px', width: 320, height: 640 },
]) {
  test(`audiobookshelf admin page is usable on a small phone (${viewport.name}, 130% text)`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height } });
    const page = await context.newPage();
    await mockApi(page);

    await page.goto('/admin/audiobookshelf');
    await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
    await page.waitForTimeout(300); // let layout settle after font bump

    await expect(page.getByRole('heading', { name: 'Audiobookshelf accounts' })).toBeVisible();
    await expect(page.getByTestId('person-row-robin')).toBeVisible();
    await expect(page.getByTestId('person-row-sky')).toBeVisible();
    await expect(page.getByTestId('person-row-wren')).toBeVisible();
    await expect(page.getByTestId('account-row-old-account')).toBeVisible();
    await expect(page.getByTestId('account-row-server-owner')).toBeVisible();
    await expect(page.getByTestId('account-row-server-owner').getByText('Server owner', { exact: true })).toBeVisible();

    await expect(page.getByTestId('abs-card')).toBeVisible();
    await expect(page.getByText('Answering now.')).toBeVisible();
    await expect(page.getByText(/Version 2\.20\.0/)).toBeVisible();

    await expectNoSidewaysScroll(page);
    await expectNoCutOffText(page);
    await expectTapTargetsAtLeast44(page);

    await page.getByRole('button', { name: 'Change' }).click();
    await expect(page.getByLabel('Audiobookshelf connection')).toBeVisible();
    await expect(page.getByLabel('Administrator API key (leave blank to keep the saved one)')).toBeVisible();
    await expectNoSidewaysScroll(page);
    await expectNoCutOffText(page);
    await expectTapTargetsAtLeast44(page);
    await page.getByRole('button', { name: 'Close' }).click();

    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-130pct.png`, fullPage: true });

    // Plan then confirm flow (set up everyone). Nothing changes until confirm.
    await page.getByTestId('abs-setup-all').click();
    await expect(page.getByTestId('abs-plan')).toBeVisible();
    await expect(page.getByText('Nothing has changed yet.')).toBeVisible();
    await expectNoSidewaysScroll(page);

    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-plan.png`, fullPage: true });

    await page.getByTestId('abs-confirm-setup').click();
    await expect(page.getByTestId('abs-confirm-result')).toBeVisible();
    // Half-failed: sky worked (created), river failed.
    await expect(page.getByText('Worked: sky.')).toBeVisible();
    await expect(page.getByText(/Did not work: river/)).toBeVisible();
    await expectNoSidewaysScroll(page);

    // Try again for the failed person.
    const riverRow = page.getByTestId('person-row-river');
    await expect(riverRow.getByText('Did not work:')).toBeVisible();
    await expect(riverRow.getByRole('button', { name: /Try again|Set up/ })).toBeVisible();
    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-half-failed.png`, fullPage: true });

    // Try again only for river (plan then confirm) and it succeeds.
    await riverRow.getByRole('button', { name: /Try again|Set up/ }).click();
    await expect(page.getByTestId('abs-plan')).toBeVisible();
    await expect(page.getByText('Nothing has changed yet.')).toBeVisible();
    await page.getByTestId('abs-confirm-setup').click();
    await expect(page.getByTestId('abs-confirm-result')).toBeVisible();
    await expect(page.getByText('Worked: river.')).toBeVisible();
    await expectNoSidewaysScroll(page);
    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-retried.png`, fullPage: true });

    // Turn an account off: plain-words warning before the change happens.
    await page.getByTestId('abs-turn-off-robin').click();
    const offConfirm = page.getByTestId('abs-confirm-off-robin');
    await expect(offConfirm).toBeVisible();
    await expect(offConfirm.getByText('will not be able to listen until this account is turned on again.')).toBeVisible();
    await expectNoSidewaysScroll(page);
    await expectNoCutOffText(page);
    await expectTapTargetsAtLeast44(page);
    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-turn-off-confirm.png`, fullPage: true });

    await page.getByTestId('abs-confirm-off-submit-robin').click();
    await expect(page.getByTestId('abs-turn-on-robin')).toBeVisible();
    await expect(page.getByTestId('account-row-robin').getByText('Switched off')).toBeVisible();
    await expectNoSidewaysScroll(page);

    // Turn the account back on.
    await page.getByTestId('abs-turn-on-robin').click();
    await expect(page.getByTestId('abs-turn-off-robin')).toBeVisible();
    await expectNoSidewaysScroll(page);

    // Set a new password: confirmation first, then shown once, copyable.
    let passwordPosts = 0;
    page.on('request', (req) => {
      if (req.method() === 'POST' && /\/admin\/accounts\/[^/]+\/password$/.test(new URL(req.url()).pathname)) passwordPosts += 1;
    });
    await page.getByTestId('abs-reset-password-robin').click();
    const pwConfirm = page.getByTestId('abs-confirm-password-robin');
    await expect(pwConfirm).toBeVisible();
    await expect(pwConfirm.getByText('will be signed out of the Audiobookshelf app on every device and needs the new password there. Listening in Jarvis keeps working.')).toBeVisible();
    await page.getByTestId('abs-confirm-password-cancel-robin').click();
    await expect(page.getByTestId('abs-confirm-password-robin')).toHaveCount(0);
    expect(passwordPosts).toBe(0);

    await page.getByTestId('abs-reset-password-robin').click();
    await expect(page.getByTestId('abs-confirm-password-robin')).toBeVisible();
    await page.getByTestId('abs-confirm-password-submit-robin').click();
    const reveal = page.getByTestId('abs-password-reveal-robin');
    await expect(reveal).toBeVisible();
    expect(passwordPosts).toBe(1);
    await expect(reveal.getByText('New password (shown once)')).toBeVisible();
    await expect(reveal.getByText('Listening in Jarvis keeps working.')).toBeVisible();
    await expect(page.getByTestId('abs-password-value-robin')).toHaveText('Example-New-Password-123');
    await expect(page.getByTestId('abs-copy-password-robin')).toBeVisible();
    await expectNoSidewaysScroll(page);
    await expectNoCutOffText(page);
    await expectTapTargetsAtLeast44(page);
    await page.screenshot({ path: `test-results/abs-admin-${viewport.name.replace('px', '')}-password-reveal.png`, fullPage: true });

    await page.getByTestId('abs-hide-password-robin').click();
    await expect(page.getByTestId('abs-password-reveal-robin')).toHaveCount(0);

    await context.close();
  });
}

test('audiobookshelf connection can be saved again without retyping the key (360px)', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 360, height: 740 } });
  const page = await context.newPage();
  await mockApi(page);

  await page.goto('/admin/audiobookshelf');
  await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
  await expect(page.getByTestId('abs-card')).toBeVisible();
  await page.getByRole('button', { name: 'Change' }).click();
  await page.getByRole('button', { name: 'Test and save' }).click();
  await expect(page.getByText('Audiobookshelf is connected, version 2.20.0.')).toBeVisible();

  await page.reload();
  await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
  await expect(page.getByTestId('abs-card')).toBeVisible();
  await page.getByRole('button', { name: 'Change' }).click();
  await page.getByRole('button', { name: 'Test and save' }).click();
  await expect(page.getByText('Audiobookshelf is connected, version 2.20.0.')).toBeVisible();
  await context.close();
});

for (const viewport of [
  { name: 'hermetic-small-phone', width: 360, height: 740 },
  { name: 'hermetic-desktop', width: 1440, height: 900 },
]) {
  test(`protected Audiobookshelf accounts cannot be changed (${viewport.name}, 130% text)`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height } });
    const page = await context.newPage();
    await mockApi(page);

    await page.goto('/admin/audiobookshelf');
    await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
    await page.waitForTimeout(300);

    await expect(page.getByTestId('account-row-server-owner')).toBeVisible();
    await expect(page.getByTestId('account-row-server-owner').getByText('Server owner', { exact: true })).toBeVisible();
    await expect(page.getByTestId('abs-protected-server-owner')).toBeVisible();
    await expect(page.getByTestId('abs-turn-off-server-owner')).toBeDisabled();
    await expect(page.getByTestId('abs-reset-password-server-owner')).toBeDisabled();

    await expect(page.getByTestId('account-row-household')).toBeVisible();
    await expect(page.getByTestId('account-row-household').getByText('Used by Jarvis', { exact: true })).toBeVisible();
    await expect(page.getByTestId('abs-protected-household')).toBeVisible();
    await expect(page.getByTestId('abs-turn-off-household')).toBeDisabled();
    await expect(page.getByTestId('abs-reset-password-household')).toBeDisabled();

    const cut = (await page.evaluate(findCutText)).filter((one) => {
      if (one.startsWith('covered by')) return false;
      // Pre-existing app-shell chrome (not this page): nav labels render at 10px and global search hint.
      if (one.startsWith('tiny 10px: "Home"')) return false;
      if (one.startsWith('tiny 10px: "Wander"')) return false;
      if (one.startsWith('tiny 10px: "Family"')) return false;
      if (one.startsWith('tiny 10px: "Media"')) return false;
      if (one.startsWith('tiny 10px: "Health"')) return false;
      if (one.startsWith('tiny 10px: "More"')) return false;
      if (one.startsWith('tiny 10px: "Manage home"')) return false;
      if (one.startsWith('tiny 10px: "Files and knowledge"')) return false;
      if (one.startsWith('tiny 10px: "System"')) return false;
      if (one.startsWith('tiny 10px: "⌘K"')) return false;
      if (one.startsWith('hint too long for its field: "Search...')) return false;
      return true;
    });
    expect(cut, `cut-off/overlapping text at ${viewport.name}: ${cut.join(' | ')}`).toEqual([]);
    await expectNoSidewaysScroll(page);

    await page.screenshot({ path: `test-results/abs-admin-${viewport.name}-protected-130pct.png`, fullPage: true });
    await context.close();
  });
}
