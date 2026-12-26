/**
 * "Improve my text" in the mail composer: one spec, run at five hermetic sizes.
 * The mailbox and the improve route are hermetically mocked; nothing reaches a
 * real server, and every name/number in the fixtures is made up.
 */
import { expect, test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

async function mailbox(page: Page) {
  await seedAuth(page);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname === '/health', async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    if (path === '/api/users/me') return route.fallback();
    if (path === '/api/mail/accounts')
      return route.fulfill({ json: { accounts: [{ id: 'primary', label: 'Household mail', provider: 'mailcow', from_address: 'home@example.com' }] } });
    if (path === '/api/mail/account')
      return route.fulfill({ json: { linked: true, address: 'home@example.com', provider: 'mailcow' } });
    if (path === '/api/mail/folders')
      return route.fulfill({ json: { folders: [{ name: 'INBOX', flags: [], special_use: '' }] } });
    if (path === '/api/mail/messages')
      return route.fulfill({ json: { folder: 'INBOX', page: 1, page_size: 25, total: 1, messages: [{ uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@example.com>', date: 'Thu, 24 Dec 2026 09:00:00 -0700', seen: false, flagged: false, snippet: 'Pasta or curry?', size: 1200 }] } });
    if (path === '/api/mail/messages/4')
      return route.fulfill({ json: { uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@example.com>', date: 'Thu, 24 Dec 2026 09:00:00 -0700', seen: false, flagged: false, size: 1200, text_body: 'Pasta or curry?', html_body: '<p>Pasta or curry?</p>', attachments: [] } });
    if (path === '/api/mail/improve') {
      const body = await req.postDataJSON() as { text: string };
      if (!body.text || !body.text.trim()) return route.fulfill({ status: 422, json: { detail: 'No text to improve' } });
      if (body.text.includes('3 o\'clock')) return route.fulfill({ status: 422, json: { detail: 'The improvement changed 3. Refusing.' } });
      return route.fulfill({ json: { ok: true, improved: body.text.replace('Hi there', 'Hello there, friend'), marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend' }], notes: [] } });
    }
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS' } });
    if (/\/api\/(health|info)\b/.test(path)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(path)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    if (/\/api\/telemetry\//.test(path)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/mail');
  await expect(page.getByText('Dinner plans', { exact: true })).toBeVisible();
}

test('improve my text shows inline marked changes with Take / Use this / Keep mine / undo', async ({ page }, info) => {
  await mailbox(page);
  await page.getByRole('button', { name: /Compose/ }).click();
  await expect(page.getByRole('heading', { name: 'New message' })).toBeVisible();
  await page.getByLabel('To').fill('friend@example.com');
  await page.getByLabel('Message body').fill('Hi there, let me know tomorrow.');
  await page.getByRole('button', { name: /Improve my text/ }).click();
  await expect(page.getByText('Suggested improvement')).toBeVisible();
  await expect(page.getByText('Hello there, friend')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Take:/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /Use this/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /Keep mine/ })).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('page-header'));
  await page.getByRole('region', { name: 'Suggested improvement' }).scrollIntoViewIfNeeded();
  await page.getByRole('region', { name: 'Compose message' }).screenshot({ path: info.outputPath('mail-improve-pane.png') });
  await expectTapTargets(page.getByRole('region', { name: 'Suggested improvement' }));
});

test('altered number is refused and the pane does not appear', async ({ page }, info) => {
  await mailbox(page);
  await page.getByRole('button', { name: /Compose/ }).click();
  await page.getByLabel('To').fill('friend@example.com');
  await page.getByLabel('Message body').fill('Please meet at 3 o\'clock.');
  await page.getByRole('button', { name: /Improve my text/ }).click();
  await expect(page.getByText(/changed 3/)).toBeVisible();
  await expect(page.locator('text=Suggested improvement')).toHaveCount(0);
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('page-header'));
  await page.screenshot({ path: info.outputPath('mail-improve-refused.png'), fullPage: true });
});

test('text typed while answer in flight is refused with a clear error', async ({ page }, info) => {
  let releaseImprove: (() => void) | null = null;
  const improveDeferred = new Promise<void>((resolve) => { releaseImprove = () => resolve(); });

  await seedAuth(page);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname === '/health', async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    if (path === '/api/users/me') return route.fallback();
    if (path === '/api/mail/accounts')
      return route.fulfill({ json: { accounts: [{ id: 'primary', label: 'Household mail', provider: 'mailcow', from_address: 'home@example.com' }] } });
    if (path === '/api/mail/account')
      return route.fulfill({ json: { linked: true, address: 'home@example.com', provider: 'mailcow' } });
    if (path === '/api/mail/folders')
      return route.fulfill({ json: { folders: [{ name: 'INBOX', flags: [], special_use: '' }] } });
    if (path === '/api/mail/messages')
      return route.fulfill({ json: { folder: 'INBOX', page: 1, page_size: 25, total: 1, messages: [{ uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@example.com>', date: 'Thu, 24 Dec 2026 09:00:00 -0700', seen: false, flagged: false, snippet: 'Pasta or curry?', size: 1200 }] } });
    if (path === '/api/mail/messages/4')
      return route.fulfill({ json: { uid: 4, subject: 'Dinner plans', sender: 'Robin <robin@example.com>', date: 'Thu, 24 Dec 2026 09:00:00 -0700', seen: false, flagged: false, size: 1200, text_body: 'Pasta or curry?', html_body: '<p>Pasta or curry?</p>', attachments: [] } });
    if (path === '/api/mail/improve') {
      // Defer the response so the answer is "in flight" while the person types.
      await improveDeferred;
      const body = await req.postDataJSON() as { text: string };
      if (!body.text || !body.text.trim()) return route.fulfill({ status: 422, json: { detail: 'No text to improve' } });
      return route.fulfill({ json: { ok: true, improved: body.text.replace('Hi there', 'Hello there, friend'), marked: [{ start: 0, end: 8, original: 'Hi there', improved: 'Hello there, friend' }], notes: [] } });
    }
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS' } });
    if (/\/api\/(health|info)\b/.test(path)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(path)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    if (/\/api\/telemetry\//.test(path)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/mail');
  await expect(page.getByText('Dinner plans', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: /Compose/ }).click();
  await expect(page.getByRole('heading', { name: 'New message' })).toBeVisible();
  await page.getByLabel('To').fill('friend@example.com');
  await page.getByLabel('Message body').fill('Hi there, let me know tomorrow.');
  await page.getByRole('button', { name: /Improve my text/ }).click();

  // The improve request is now in flight (response deferred). Give it a moment
  // to be sent before we change the text.
  await page.waitForTimeout(500);

  // While the answer is in flight, change the text at the start of the body.
  await page.getByLabel('Message body').fill('XHi there, let me know tomorrow.');

  // Release the improve response.
  releaseImprove!();

  // The improve pane appears.
  await expect(page.getByText('Suggested improvement')).toBeVisible();

  // Clicking "Use this" should trigger the safety check because the text changed.
  await page.getByRole('button', { name: /Use this/ }).click();
  await expect(page.getByText(/changed while improving/)).toBeVisible();

  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('page-header'));
  await page.screenshot({ path: info.outputPath('mail-improve-in-flight.png'), fullPage: true });
});

test('take over then undo restores the exact former text', async ({ page }, info) => {
  await mailbox(page);
  await page.getByRole('button', { name: /Compose/ }).click();
  await expect(page.getByRole('heading', { name: 'New message' })).toBeVisible();
  await page.getByLabel('To').fill('friend@example.com');
  await page.getByLabel('Message body').fill('Hi there, let me know tomorrow.');
  await page.getByRole('button', { name: /Improve my text/ }).click();
  await expect(page.getByText('Suggested improvement')).toBeVisible();

  await page.getByRole('button', { name: /Use this/ }).click();
  await expect(page.getByLabel('Message body')).toHaveValue('Hello there, friend, let me know tomorrow.');
  await page.getByRole('button', { name: 'Undo improvement' }).click();
  await expect(page.getByText('Suggested improvement')).toHaveCount(0);
  await expect(page.getByLabel('Message body')).toHaveValue('Hi there, let me know tomorrow.');

  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('page-header'));
  await page.screenshot({ path: info.outputPath('mail-improve-undo.png'), fullPage: true });
});

test('composer fits with enlarged text at all sizes', async ({ page }, info) => {
  await mailbox(page);
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 2400 });
  await enlargeText(page, 1.3);
  await page.getByRole('button', { name: /Compose/ }).click();
  await expect(page.getByRole('heading', { name: 'New message' })).toBeVisible();
  await page.getByLabel('To').fill('friend@example.com');
  await page.getByLabel('Message body').fill('Hi there, let me know tomorrow.');
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('page-header'));
  await page.screenshot({ path: info.outputPath('mail-compose-enlarged.png'), fullPage: true });
});

for (const size of [1, 1.3]) {
  test(`grammar and spelling are marked while typing, quoted mail is not, at ${size * 100} % text`, async ({ page }, info) => {
    await mailbox(page);
    await page.getByRole('button', { name: /Compose/ }).click();
    const body = page.getByLabel('Message body');
    const text = 'Your welcome! I could of helpd you.\n\nOn Friday, Robin wrote:\n> We could of teh same';
    await body.fill(text);
    await enlargeText(page, size);
    const marks = page.locator('[aria-hidden="true"] > span.underline');
    await expect.poll(() => marks.allTextContents(), { timeout: 30_000 }).toEqual(['Your', 'could of', 'helpd']);

    // The caret goes where a tap would put it.
    await body.evaluate((field: HTMLTextAreaElement) => { field.scrollIntoView({ block: 'center' }); field.focus(); field.setSelectionRange(18, 18); });
    await body.dispatchEvent('click');
    const card = page.getByTestId('spelling-card');
    await expect(card).toContainText('Use "have"');
    await expect(card).toBeInViewport({ ratio: 1 });
    await expectTapTargets(card);
    await expectNoHorizontalOverflow(page);
    expect((await page.evaluate(findCutText)).filter((one) => /could|have|this time/.test(one) && !one.startsWith('covered by'))).toEqual([]);
    await snap(page, info, `mail-grammar-${size * 100}`);
    // A phone's keyboard moves the page after the tap: the card stays, beside its word.
    await page.evaluate(() => [...document.querySelectorAll('*')].filter((one) => one.scrollTop > 0).forEach((one) => one.scrollBy({ top: -60, behavior: 'instant' })));
    await page.waitForTimeout(300);
    await expect(card).toBeInViewport({ ratio: 1 });
    await card.getByRole('button', { name: 'could have', exact: true }).click();
    await expect(body).toHaveValue(text.replace('I could of', 'I could have'));
    await expect.poll(() => marks.allTextContents()).toEqual(['Your', 'helpd']);
  });
}
