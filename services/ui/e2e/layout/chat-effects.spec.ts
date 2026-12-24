import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages, MESSAGES } from '../fixtures/familyPagesMocks';
import { quietHotReload, screenFindings, settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * A family chat message sent with an effect: holding the send button offers
 * them, the effect plays as it goes out, one that fails keeps its effect for the
 * retry, and someone else's plays once when it arrives. Hermetic: the server is mocked.
 */
const TOKEN = 'room-trip';
const LONG = 'We are all packed, the car is full and the tent is on the roof: see everybody at the lake on Saturday at nine!';

test.describe('sending with an effect in the family chat', () => {
  test.describe.configure({ timeout: 90_000 });

  async function open(page: Page) {
    const room = { sent: [] as Array<Record<string, unknown>>, extra: [] as Array<Record<string, unknown>>, fail: false };
    await quietHotReload(page);
    await mockHome(page, 'admin');
    await mockHealth(page);
    await mockBible(page);
    await mockFamilyPages(page);
    await page.route(/\/api\/communication\/talk\/messages(\?|$)/, async (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        const body = req.postDataJSON() as Record<string, unknown>;
        room.sent.push(body);
        if (room.fail) return route.fulfill({ status: 502, json: { detail: 'Nextcloud is away' } });
        room.extra.push({ id: 60 + room.sent.length, actor_type: 'users', actor_id: 'parent', actor_display_name: 'Parent', message: body.message,
          timestamp: Math.floor(Date.now() / 1000), message_type: 'comment', ...(body.effect ? { effect: body.effect } : {}) });
        return route.fulfill({ json: { status: 'SUCCESS', detail: {} } });
      }
      return route.fulfill({ json: { status: 'SUCCESS', detail: { messages: [...MESSAGES, ...room.extra].map((m) => ({ ...m, token: TOKEN })) } } });
    });
    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('/family');
    await page.getByRole('list', { name: 'Conversations' }).getByText('Camping trip planning').first().click();
    const feed = page.getByTestId('chat-feed');
    await expect(feed).toContainText('Who is picking up the groceries?');
    return { room, errors, feed };
  }

  const hold = async (page: Page) => {
    await page.getByRole('button', { name: 'Send message' }).hover();
    await page.mouse.down();
    await expect(page.getByTestId('effect-picker')).toBeVisible();
    await page.mouse.up();
  };

  test('hold to pick one, it plays, a failed one keeps it, and theirs plays once', async ({ page }, info) => {
    const { room, errors, feed } = await open(page);
    const burst = page.getByTestId('reaction-animation');
    const found: string[] = [];

    await page.getByLabel('Message', { exact: true }).fill(LONG);
    await hold(page);
    expect(room.sent, 'holding alone sends nothing').toEqual([]);
    await expect(page.getByTestId('effect-picker')).toBeInViewport({ ratio: 1 });
    await settle(page);
    found.push(...await screenFindings(page, page.getByTestId('effect-picker'), 'effect picker'));
    await shot(page, info, 'chat-effect-picker');

    await page.getByTestId('send-effect-confetti').click();
    await expect(burst).toHaveAttribute('data-kind', 'confetti');
    await shot(page, info, 'chat-effect-plays');
    expect(room.sent).toHaveLength(1);
    expect(room.sent[0]).toMatchObject({ message: LONG, effect: 'confetti' });
    const mine = feed.locator('div.group', { hasText: LONG });
    await expect(mine).toHaveCount(1);
    await expect(mine.getByTestId('message-effect')).toHaveText(/Sent with confetti/);
    await expect(burst).toHaveCount(0);

    // Not sent: it says so, and the retry goes out with the same effect.
    room.fail = true;
    await page.getByLabel('Message', { exact: true }).fill('Love you all');
    await hold(page);
    await page.getByTestId('send-effect-hearts').click();
    await feed.getByRole('button', { name: 'Retry' }).waitFor();
    room.fail = false;
    await feed.getByRole('button', { name: 'Retry' }).click();
    await expect.poll(() => room.sent.length).toBe(3);
    expect(room.sent[2]).toMatchObject({ message: 'Love you all', effect: 'hearts' });

    // A tap is still just a tap.
    await page.getByLabel('Message', { exact: true }).fill('ok');
    await page.getByRole('button', { name: 'Send message' }).click();
    await expect.poll(() => room.sent.length).toBe(4);
    expect(room.sent[3].effect).toBeUndefined();

    // Robin's arrives: it plays here once, and not again after a reload.
    await expect(burst).toHaveCount(0);
    room.extra.push({ id: 90, actor_type: 'users', actor_id: 'robin', actor_display_name: 'Robin', message: 'We won the match!', effect: 'fireworks',
      timestamp: Math.floor(Date.now() / 1000), message_type: 'comment' });
    await expect(burst).toHaveAttribute('data-kind', 'fireworks', { timeout: 30_000 });
    await expect(burst).toHaveCount(0);
    await settle(page);
    found.push(...await screenFindings(page, feed, 'messages with effects'));
    await shot(page, info, 'chat-effect-messages');
    await page.reload();
    const list = page.getByRole('list', { name: 'Conversations' });
    if (!(await feed.isVisible())) await list.getByText('Camping trip planning').first().click();
    await expect(feed.getByText('We won the match!')).toBeVisible();
    await page.waitForTimeout(500);
    await expect(burst).toHaveCount(0);

    expect(found, found.join('\n')).toEqual([]);
    expect(errors, errors.join(' | ')).toEqual([]);
  });
});
