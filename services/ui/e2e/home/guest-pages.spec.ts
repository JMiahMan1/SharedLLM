import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { isServerCall } from '../fixtures/serverCalls';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

// The page a guest of the family chat gets, and the parents' page for guests. All names are made up.
const TOKEN = 'one-time-code-0123456789abcdef';
const NAME = 'Great-grandmother Wilhelmina Featherstonehaugh';
const ROOM = { id: 'room-1', kind: 'group', name: 'Cousins, aunts, uncles and everybody at the lake house', people: ['Alexandria Montgomery', 'Bartholomew'], newest_at: null, unread: true };
const said = (n: number, mine = false) => ({
  id: `m${n}`, sender: mine ? 'You' : 'Alexandria Montgomery', mine, text: `Message number ${n}`, edited: n === 119, deleted: false, reply_to_id: null, files: [], reactions: [],
  at: new Date(Date.UTC(2026, 11, 20, 10, n)).toISOString(),
});

/** With large letters nothing is cut off. `lies` names what may lie over scrolled text on this page. */
async function noCutText(page: Page, lies: RegExp): Promise<void> {
  await expectNoHorizontalOverflow(page);
  await enlargeText(page, 1.3);
  await expectNoHorizontalOverflow(page);
  expect((await page.evaluate(findCutText)).filter((one) => !lies.test(one))).toEqual([]);
}

test('a guest opens the link, reads back, writes and leaves, and the app does not start around it', async ({ page }, info) => {
  // Somebody of the family is signed in on this device: still nothing but the guest's own calls.
  await page.addInitScript(() => {
    localStorage.setItem('jarvis_api_key', 'somebodys-key');
    localStorage.setItem('jarvis_user', JSON.stringify({ id: 1, username: 'parent', family_role: 'mother', is_admin: true }));
  });
  const all = Array.from({ length: 120 }, (_, i) => said(i));
  const seen: string[] = [];
  let accepts = 0;
  let signOuts = 0;
  await page.route(isServerCall, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    seen.push(url.pathname);
    if (url.pathname === '/api/guest/accept') {
      accepts += 1;
      expect(request.postDataJSON()).toEqual({ token: TOKEN });
      return accepts === 1 ? route.abort() : route.fulfill({ json: { name: NAME } });
    }
    if (accepts < 2) return route.fulfill({ status: 401, json: { detail: 'Use your invitation link' } });
    if (url.pathname === '/api/guest/rooms') return route.fulfill({ json: { name: NAME, access_until: '2027-01-24T10:00:00+00:00', rooms: [ROOM] } });
    if (url.pathname.endsWith('/messages') && request.method() === 'POST') {
      all.push({ ...said(all.length, true), text: request.postDataJSON().body });
      return route.fulfill({ json: all[all.length - 1] });
    }
    if (url.pathname.endsWith('/messages')) {
      const before = url.searchParams.get('before');
      const end = before ? all.findIndex((one) => one.id === before) : all.length;
      return route.fulfill({ json: { messages: all.slice(Math.max(0, end - 100), end) } });
    }
    if (url.pathname.endsWith('/sign-out')) {
      signOuts += 1;
      return signOuts === 1 ? route.fulfill({ status: 502, json: { detail: 'down' } }) : route.fulfill({ json: { status: 'ok' } });
    }
    return route.fulfill({ json: { status: 'ok' } });
  });

  await page.goto(`/guest?invite=${TOKEN}`);
  // The connection broke before the server answered: the code is out of the address and still works.
  await expect(page.getByText('No connection')).toBeVisible();
  expect(new URL(page.url()).search).toBe('');
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByText('Message number 119')).toBeVisible();
  await expect(page.getByText('Message number 19', { exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: 'Show earlier messages' }).click();
  await expect(page.getByText('Message number 0', { exact: true })).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Show earlier messages' })).toHaveCount(0);

  await page.getByLabel('Message', { exact: true }).fill('Merry Christmas from the mountains');
  await page.getByRole('button', { name: 'Send' }).click();
  const mine = page.locator('.guest-msg.mine');
  await expect(mine).toHaveText(/Merry Christmas/);
  // What was loaded before stays after the next look at the server, nothing twice.
  await page.waitForTimeout(4500);
  await expect(page.locator('.guest-msg')).toHaveCount(121);
  const [box, writing] = [await mine.boundingBox(), await page.getByLabel('Message', { exact: true }).boundingBox()];
  expect(box!.y + box!.height, 'the own message lies under the writing box').toBeLessThanOrEqual(writing!.y);
  const [own, others] = [await mine.boundingBox(), await page.locator('.guest-msg.theirs').last().boundingBox()];
  expect(own!.x).toBeGreaterThan(others!.x + 20);
  await expectTapTargets(page.locator('body'));
  await snap(page, info, 'guest-chat');

  await page.getByRole('button', { name: 'Leave' }).click();
  await page.getByRole('button', { name: 'Yes, leave' }).click();
  await expect(page.getByText('You are still signed in')).toBeVisible();
  await page.getByRole('button', { name: 'Leave' }).click();
  await noCutText(page, /covered by <(textarea|button|p|div)>/);
  await snap(page, info, 'guest-leaving');
  await page.getByRole('button', { name: 'Yes, leave' }).click();
  await expect(page.getByText('You have left the chat')).toBeVisible();
  expect(seen.filter((path) => !path.startsWith('/api/guest/'))).toEqual([]);
});

test('a parent invites a guest, is told when something did not work, and takes the invitation back', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  await page.route('**/api/chat/rooms', (route) => route.fulfill({ json: { rooms: [ROOM, { ...ROOM, id: 'dm-1', kind: 'dm', name: 'Not for guests' }] } }));
  await page.route('**/api/users/family-directory', (route) => route.fulfill({ json: [
    { username: 'kid', display_name: 'Maximiliana', family_role: 'child' }, { username: 'parent', display_name: 'Parent', family_role: 'mother' },
  ] }));
  let guests = [{
    username: 'guest:a1', name: NAME, invited_by: 'parent', paused: false, last_seen_at: '2026-12-24T09:00:00+00:00', invite_expires_at: null as string | null,
    rooms: [{ id: ROOM.id, name: ROOM.name }], children: [] as string[], events: [{ action: 'signed in', by: 'guest:a1', detail: '', at: '2026-12-24T09:00:00+00:00' }],
  }];
  let broken = true;
  await page.route('**/api/chat/guests**', async (route) => {
    const request = route.request();
    if (!request.headers().authorization) return route.fulfill({ status: 401, json: { detail: 'Authentication required' } });
    if (request.method() === 'GET') return route.fulfill({ json: { guests } });
    if (broken) return route.fulfill({ status: 502, json: { detail: 'Chat service unavailable' } });
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (request.method() === 'POST') {
      const name = path.endsWith('/link') ? NAME : request.postDataJSON().name;
      if (!path.endsWith('/link')) guests = [...guests, { ...guests[0], username: 'guest:b2', name, last_seen_at: null as never, invite_expires_at: '2027-01-01T09:00:00+00:00', events: [] }];
      return route.fulfill({ json: { username: 'guest:b2', name, token: TOKEN, expires_at: '2027-01-01T09:00:00+00:00' } });
    }
    if (request.method() === 'PATCH') guests = guests.map((one) => (path.endsWith(one.username) ? { ...one, paused: request.postDataJSON().paused } : one));
    if (request.method() === 'PUT') guests = guests.map((one) => (path.includes(one.username) ? { ...one, children: request.postDataJSON().allowed ? ['kid'] : [] } : one));
    if (request.method() === 'DELETE') guests = guests.filter((one) => !path.endsWith(one.username));
    return route.fulfill({ json: { status: 'ok' } });
  });

  await page.goto('/family/guests');
  const card = page.getByRole('article', { name: NAME });
  await expect(card).toBeVisible();

  // Taking back fails: nobody is told that the guest is gone.
  await card.getByRole('button', { name: 'Take back' }).click();
  await page.getByRole('button', { name: 'Take back, keep messages' }).click();
  await expect(page.getByRole('alert')).toContainText('still has access');
  await expect(card).toBeVisible();
  broken = false;

  // The only group chat is chosen already; a private chat cannot be.
  await expect(page.getByRole('checkbox')).toHaveCount(1);
  await expect(page.getByLabel(ROOM.name)).toBeChecked();
  await page.getByLabel('Name').fill('Uncle Ferdinand');
  await page.getByRole('button', { name: 'Make an invitation link' }).click();
  await expect(page.getByText(`/guest?invite=${TOKEN}`)).toBeVisible();
  await expect(page.getByRole('article')).toHaveCount(2);

  await card.getByRole('button', { name: 'Pause' }).click();
  await expect(card.getByText('Paused')).toBeVisible();
  await card.getByText('Private messages with a child').click();
  await card.getByRole('switch').click();
  await expect(card.getByRole('switch')).toBeChecked();
  await page.evaluate(() => document.querySelector('main')?.scrollTo(0, 0));
  await snap(page, info, 'guests-for-parents');
  await expectTapTargets(page.locator('main'));
  // The app's own frame around the page (bottom bar, search) has its own tests.
  await noCutText(page, /^covered by <|^tiny 10px|"Search/);
  await snap(page, info, 'guests-for-parents-large-text');

  await card.getByRole('button', { name: 'Take back' }).click();
  await page.getByRole('button', { name: 'Take back, keep messages' }).click();
  await expect(card).toHaveCount(0);
});
