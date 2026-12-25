/**
 * Acting on messages in Mail: archive, delete, move, star and undo, hermetic.
 * The pretend mailbox gives a message a new number in every folder it goes to,
 * as real servers do, and another message already has the old number there.
 */
import { expect, test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

interface Msg { uid: number; subject: string; sender: string; seen: boolean; flagged: boolean }
const LONG_FOLDER = 'Household receipts, warranties and instruction manuals';

async function mailbox(page: Page) {
  await seedAuth(page);
  const msg = (uid: number, subject: string): Msg => ({ uid, subject, sender: 'Bartholomew Featherstonehaugh-Worthington <b@example.com>', seen: false, flagged: false });
  const boxes: Record<string, Msg[]> = {
    INBOX: [msg(3, 'Piano lesson moved'), msg(2, 'Library books are due'), msg(1, 'Soccer snacks')],
    Archive: [msg(3, 'Old archive letter')],
    Trash: [msg(3, 'Old trash letter')],
    [LONG_FOLDER]: [msg(3, 'Old receipt')],
  };
  const special: Record<string, string> = { Archive: 'archive', Trash: 'trash' };
  let next = 500;
  const find = (folder: string, uid: number) => boxes[folder].find((m) => m.uid === uid);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/') || u.pathname === '/health', async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const folder = url.searchParams.get('folder') || 'INBOX';
    if (path === '/api/users/me') return route.fallback();
    if (path === '/api/mail/accounts') return route.fulfill({ json: { accounts: [{ id: 'primary', label: 'Household mail', provider: 'mailcow', from_address: 'home@example.com' }] } });
    if (path === '/api/mail/account') return route.fulfill({ json: { linked: true, address: 'home@example.com', provider: 'mailcow' } });
    if (path === '/api/mail/folders') return route.fulfill({ json: { folders: Object.keys(boxes).map((name) => ({ name, flags: [], special_use: special[name] ?? '' })) } });
    if (path === '/api/mail/messages') {
      return route.fulfill({ json: { folder, page: 1, page_size: 25, total: boxes[folder].length, messages: boxes[folder].map((m) => ({ ...m, date: 'Thu, 24 Dec 2026 09:00:00 -0700', snippet: 'See you there', size: 900 })) } });
    }
    if (path === '/api/mail/messages/actions') {
      const body = req.postDataJSON() as { action: string; uids: number[]; folder: string; target: string | null };
      const target = body.action === 'archive' ? 'Archive' : body.action === 'delete' ? (body.folder === 'Trash' ? null : 'Trash') : body.target;
      const results = body.uids.map((uid) => {
        const found = find(body.folder, uid);
        if (!found) return { uid, ok: false, error: 'The message is no longer there', new_uid: null };
        if (body.action === 'star' || body.action === 'unstar') found.flagged = body.action === 'star';
        else if (body.action.startsWith('mark_')) found.seen = body.action === 'mark_read';
        else {
          boxes[body.folder] = boxes[body.folder].filter((m) => m !== found);
          if (target) {
            const moved = { ...found, uid: (next += 1) };
            boxes[target].unshift(moved);
            return { uid, ok: true, error: '', new_uid: moved.uid };
          }
        }
        return { uid, ok: true, error: '', new_uid: null };
      });
      const failed = results.filter((row) => !row.ok).length;
      return route.fulfill({ json: { action: body.action, folder: body.folder, target, ok: failed === 0, failed, results } });
    }
    const one = path.match(/^\/api\/mail\/messages\/(\d+)$/);
    if (one) {
      const found = find(folder, Number(one[1]));
      return found
        ? route.fulfill({ json: { ...found, date: 'Thu, 24 Dec 2026 09:00:00 -0700', size: 900, text_body: 'See you there.', html_body: '', attachments: [] } })
        : route.fulfill({ status: 404, json: { detail: 'gone' } });
    }
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS' } });
    if (/\/api\/(health|info)\b/.test(path)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(path)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    if (/\/api\/telemetry\//.test(path)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/mail');
  await expect(page.getByText('Piano lesson moved', { exact: true })).toBeVisible();
  return boxes;
}

const subjects = (messages: Msg[]) => messages.map((m) => m.subject).sort();
const cut = (page: Page) => page.evaluate(findCutText);
const bar = (page: Page) => page.getByTestId('mail-undo-bar');

for (const [button, folder, other] of [['Archive', 'Archive', 'Old archive letter'], ['Delete', 'Trash', 'Old trash letter']] as const) {
  test(`${button} takes the chosen messages away and Undo brings exactly those back`, async ({ page }) => {
    const boxes = await mailbox(page);
    const list = page.getByTestId('mail-messages');
    await page.getByTestId('mail-select-3').check();
    await page.getByTestId('mail-select-1').check();
    await page.getByTestId('mail-selection-bar').getByRole('button', { name: button }).click();
    await expect(bar(page)).toContainText(`2 messages moved to ${folder}`);
    await expect(list.getByText('Piano lesson moved', { exact: true })).toHaveCount(0);
    await expect(list.getByText('Soccer snacks', { exact: true })).toHaveCount(0);
    await expect(list.getByText('Library books are due', { exact: true })).toBeVisible();

    await bar(page).getByRole('button', { name: 'Undo' }).click();
    await expect(list.getByText('Piano lesson moved', { exact: true })).toBeVisible();
    await expect(list.getByText('Soccer snacks', { exact: true })).toBeVisible();
    await expect(bar(page)).toHaveCount(0);
    expect(subjects(boxes.INBOX)).toEqual(['Library books are due', 'Piano lesson moved', 'Soccer snacks']);
    expect(subjects(boxes[folder])).toEqual([other]);
  });
}

test('an open message shows its star at once, and moves to a chosen folder', async ({ page }) => {
  const boxes = await mailbox(page);
  await page.getByText('Piano lesson moved', { exact: true }).click();
  const pane = page.getByTestId('mail-reading-pane');
  await pane.getByTitle('Star this message').click();
  await expect(pane.getByTitle('Remove star')).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await pane.getByLabel('Move to a folder').selectOption(LONG_FOLDER);
  await expect(bar(page)).toContainText(`Message moved to ${LONG_FOLDER}`);
  expect(subjects(boxes[LONG_FOLDER])).toEqual(['Old receipt', 'Piano lesson moved']);
  await bar(page).getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByTestId('mail-messages').getByText('Piano lesson moved', { exact: true })).toBeVisible();
  expect(subjects(boxes[LONG_FOLDER])).toEqual(['Old receipt']);
});

test('deleting from the trash asks first', async ({ page }) => {
  const boxes = await mailbox(page);
  const drawer = page.getByRole('button', { name: /^Folders:/ });
  if (await drawer.isVisible()) await drawer.click();
  await page.getByRole('button', { name: 'Trash' }).last().click();
  const row = page.getByTestId('mail-messages').getByText('Old trash letter', { exact: true });
  for (const answer of ['Cancel', 'Delete for good']) {
    await expect(row).toBeVisible();
    await page.getByTestId('mail-select-3').setChecked(true);
    await page.getByTestId('mail-selection-bar').getByRole('button', { name: 'Delete' }).click();
    await page.getByRole('dialog').getByRole('button', { name: answer, exact: true }).click();
  }
  await expect(row).toHaveCount(0);
  await expect(bar(page)).toHaveCount(0);
  expect(boxes.Trash).toEqual([]);
});

test('the selection bar and the undo bar fit with enlarged text', async ({ page }, info) => {
  await mailbox(page);
  // The whole page at once: what the bottom menu covers while scrolling is not cut.
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 2400 });
  await enlargeText(page, 1.3);
  await page.getByTestId('mail-select-3').check();
  await expectNoHorizontalOverflow(page);
  await expectTapTargets(page.getByTestId('mail-selection-bar'));
  expect(await cut(page)).toEqual([]);
  await page.screenshot({ path: info.outputPath('mail-selection.png'), fullPage: true });
  await page.getByLabel('Move to a folder').first().selectOption(LONG_FOLDER);
  await expect(bar(page)).toBeVisible();
  await expectNoHorizontalOverflow(page);
  expect(await cut(page)).toEqual([]);
  await page.screenshot({ path: info.outputPath('mail-undo.png'), fullPage: true });
});

test('the action buttons stay in view while choosing messages further down', async ({ page }) => {
  const boxes = await mailbox(page);
  boxes.INBOX = Array.from({ length: 25 }, (_, i) => ({ ...boxes.INBOX[0], uid: 25 - i, subject: `Letter ${25 - i}` }));
  await page.reload();
  await page.getByTestId('mail-select-1').check();
  await expect(page.getByTestId('mail-selection-bar').getByRole('button', { name: 'Archive' })).toBeInViewport({ ratio: 1 });
  await page.getByTestId('mail-selection-bar').getByRole('button', { name: 'Archive' }).click();
  await expect(page.getByTestId('mail-messages').getByText('Letter 1', { exact: true })).toHaveCount(0);
  await expect(bar(page)).toBeInViewport();
});
