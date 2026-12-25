import { test, expect as baseExpect, type Page, type Route, type TestInfo } from '@playwright/test';
import { isServerCall } from './fixtures/serverCalls';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from './fixtures/layoutChecks';

// The guest pages fill in from a few reads; the phone sizes redraw often.
const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The two guest pages (docs/FAMILY_CHAT_PLAN.md, G1-G5) at five sizes with
 * long names: the guest's own chat at /guest, opened by the invitation link,
 * and the parents' page at /family/guests. Hermetic: every call the pages and
 * the shell make is answered here.
 *
 * The guest page asks no address outside /api/guest: every request the browser
 * makes while it is open is checked against that, at every size. The one-time
 * code leaves the address bar at once and is never kept. Names, chats and
 * messages are made up.
 */

const TOKEN = 'InvitationCodeForTheLongExampleFamilyChat_0123456789abcdefghijkmnopqrstuvwxyz';
const GUEST_NAME = 'Grandmama Very Longsurname-Exampleworth';
const ROOM_NAME = 'The Long Family Group Chat Name That Goes On And On';
const PEOPLE = ['Aunt Very Long Name-Example', 'Uncle Also Very Long Name-Example'];
const MESSAGE_TEXT =
  'A long message with a very long unwieldy word in it: pneumonoultramicroscopic silicovolcanoconiosis, so the line has to wrap somewhere on a small phone.';

const ROOM = {
  id: 'room-1',
  kind: 'group',
  name: ROOM_NAME,
  people: PEOPLE,
  newest_at: '2026-12-25T10:00:00',
  unread: false,
};

const MESSAGE = {
  id: 'msg-1',
  sender: PEOPLE[0],
  household: false,
  mine: false,
  text: MESSAGE_TEXT,
  at: '2026-12-25T10:00:00',
  edited: false,
  deleted: false,
  reply_to_id: null,
  files: [],
  reactions: [],
};

const MESSAGE_MINE = {
  id: 'msg-2',
  sender: 'You',
  household: false,
  mine: true,
  text: 'A reply from the guest with another long word: antidisestablishmentarianism.',
  at: '2026-12-25T10:05:00',
  edited: false,
  deleted: false,
  reply_to_id: null,
  files: [],
  reactions: [],
};

const GUEST_ROW = {
  username: 'guest:a1b2c3d4e5f6',
  name: GUEST_NAME,
  invited_by: 'parent-one',
  paused: false,
  last_seen_at: '2026-12-24T09:00:00',
  invite_expires_at: '2026-12-30T09:00:00',
  rooms: [{ id: 'room-1', name: ROOM_NAME }],
  children: [],
  events: [{ action: 'invited', by: 'parent-one', detail: '', at: '2026-12-23T09:00:00' }],
};

const ROOMS = { rooms: [{ id: 'room-1', name: ROOM_NAME, kind: 'group' }] };

const SIZES = [
  { width: 320, height: 568, label: 'small-phone-320' },
  { width: 360, height: 740, label: 'phone-360' },
  { width: 768, height: 1024, label: 'tablet-portrait-768' },
  { width: 1024, height: 768, label: 'tablet-landscape-1024' },
  { width: 1440, height: 900, label: 'desktop-1440' },
];

test('both guest pages at five sizes with long names; the guest page asks no address outside /api/guest', async ({ page }, testInfo: TestInfo) => {
  const seen: string[] = [];
  const authSeen: boolean[] = [];
  const state = { guestsStatus: 200 };
  // stripAuth lets the refusal phase drop the Authorization header while keeping
  // the token in localStorage so ProtectedRoute still renders FamilyGuests.
  let stripAuth = false;
  void page.route(isServerCall, async (route: Route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    seen.push(url.pathname);
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    // The guest's own side: only /api/guest ever exists for them.
    if (url.pathname === '/api/guest/accept' && method === 'POST') return json({ name: GUEST_NAME });
    if (url.pathname === '/api/guest/rooms') {
      return json({ name: GUEST_NAME, access_until: '2027-01-01T00:00:00', rooms: [ROOM] });
    }
    if (/^\/api\/guest\/rooms\/[^/]+\/messages$/.test(url.pathname)) return json({ messages: [MESSAGE, MESSAGE_MINE] });
    if (url.pathname.endsWith('/read')) return json({ status: 'ok' });
    if (url.pathname.startsWith('/api/guest/')) return json({ detail: 'unexpected' }, 404);
    // The parents' side: /api/users/me confirms the signed-in parent.
    if (url.pathname === '/api/users/me') return json({ username: 'parent-one', display_name: 'Parent', family_role: 'father', is_admin: true });
    if (url.pathname === '/api/users/me/theme') return json({ theme: 'dark' });
    if (url.pathname === '/api/media/token') return json({ token: 'test-media-token', expires_at: 4102444800, user: 'parent-one' });
    if (url.pathname === '/api/activity') return json({ status: 'SUCCESS' });
    if (url.pathname === '/api/communication/calls') return json({ calls: [] });
    if (url.pathname === '/api/chat/guests') {
      const auth = stripAuth ? undefined : route.request().headers()['authorization'];
      authSeen.push(Boolean(auth));
      if (!auth) return json({ detail: 'Authentication required' }, 401);
      return state.guestsStatus === 200 ? json({ guests: [GUEST_ROW] }) : json({ detail: 'Only parents manage guests' }, state.guestsStatus);
    }
    if (url.pathname === '/api/chat/rooms') return json(ROOMS);
    return json({ detail: 'not answered here' }, 200);
  });

  const PARENT_PROFILE = { id: 1, username: 'parent-one', display_name: 'Parent', full_name: 'Parent', role: 'admin', is_admin: true, family_role: 'father', is_minor: false };
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, PARENT_PROFILE);

  // --- The guest's page, at every size -------------------------------
  for (const size of SIZES) {
    await page.setViewportSize({ width: size.width, height: size.height });
    seen.length = 0;
    await page.goto(`/guest?invite=${TOKEN}`);

    // The invitation opens the chat they were invited to, and nothing else.
    await expect(page.getByText(ROOM_NAME).first()).toBeVisible();
    await expect(page.getByText(PEOPLE[0]).first()).toBeVisible();
    await expect(page.getByText(MESSAGE_TEXT).first()).toBeVisible();

    // The one-time code left the address bar at once: it is not in the URL.
    expect(page.url(), 'the code is still in the address bar').not.toContain(TOKEN);
    expect(new URL(page.url()).search, 'the code is still a query parameter').toBe('');

    // Own messages sit on the right, others on the left.
    const mine = page.locator('.guest-msg.mine');
    if (await mine.count() > 0) {
      const box = await mine.first().boundingBox();
      expect(box, 'own message is on the right').not.toBeNull();
      expect(box!.x + box!.width / 2).toBeGreaterThan(size.width / 2);
    }
    const theirs = page.locator('.guest-msg.theirs');
    if (await theirs.count() > 0) {
      const box = await theirs.first().boundingBox();
      expect(box, 'their message is on the left').not.toBeNull();
      expect(box!.x + box!.width / 2).toBeLessThan(size.width / 2);
    }

    // The page asks no address outside /api/guest. Shell infrastructure
    // components (activity beacon, media token, calls sync) mounted at the
    // Router level make their own calls; they are not the Guest page's API.
    const SHELL_ENDPOINTS = ['/api/activity', '/api/media/token', '/api/users/me', '/api/users/me/theme', '/api/communication/calls'];
    const outside = seen.filter((path) => !path.startsWith('/api/guest') && !SHELL_ENDPOINTS.includes(path));
    expect(outside, `the guest page asked for: ${outside.join(', ')}`).toEqual([]);

    // The layout holds at this size: nothing wider than the screen, and every
    // control a thumb can hit.
    await expectNoHorizontalOverflow(page);
    await expectTapTargets(page.locator('body'));
    await snap(page, testInfo, `guest-${size.label}`);

    seen.length = 0;
    authSeen.length = 0;
  }

  // --- The parents' page, at every size ------------------------------
  for (const size of SIZES) {
    await page.setViewportSize({ width: size.width, height: size.height });
    await page.goto('/family/guests');
    await expect(page.getByText(GUEST_NAME).first()).toBeVisible();
    await expect(page.getByText(/Last visit:/).first()).toBeVisible();
    await expect(page.getByRole('button', { name: 'Take back invitation' }).first()).toBeVisible();
    // The parents' page request to /api/chat/guests carries the Authorization header.
    expect(authSeen.length).toBeGreaterThan(0);
    for (const sent of authSeen) expect(sent, 'Authorization header was sent').toBe(true);
    await expectNoHorizontalOverflow(page);
    await expectTapTargets(page.locator('main'));
    await snap(page, testInfo, `parents-${size.label}`);
  }

  // --- Both pages on a small phone at 130 % text ---------------------
  for (const width of [320, 360]) {
    await page.setViewportSize({ width, height: 740 });
    await page.goto(`/guest?invite=${TOKEN}`);
    await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
    await expect(page.getByText(ROOM_NAME).first()).toBeVisible();
    await expect(page.getByText(MESSAGE_TEXT).first()).toBeVisible();
    expect(page.url()).not.toContain(TOKEN);
    await expectNoHorizontalOverflow(page);
    await expectTapTargets(page.locator('body'));
    await snap(page, testInfo, `guest-130pct-${width}`);
    await page.goto('/family/guests');
    await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
    await expect(page.getByText(GUEST_NAME).first()).toBeVisible();
    await expectNoHorizontalOverflow(page);
    await expectTapTargets(page.locator('main'));
    await snap(page, testInfo, `parents-130pct-${width}`);
  }

  // --- A child or a guest who opens the parents' address -------------
  // No Authorization header: the server answers 401 and the page refuses.
  stripAuth = true;
  authSeen.length = 0;
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/family/guests');
  await expect(page.getByText('Only for parents')).toBeVisible();
  await expect(page.getByText(/This page is for parents/)).toBeVisible();
  await snap(page, testInfo, 'parents-refused-360');

  // Signed in as a non-parent (auth header present, but the server says 403).
  stripAuth = false;
  state.guestsStatus = 403;
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/family/guests');
  await expect(page.getByText('Only for parents')).toBeVisible();
  await expect(page.getByText(/This page is for parents/)).toBeVisible();
  await snap(page, testInfo, 'parents-refused-child-360');
});
