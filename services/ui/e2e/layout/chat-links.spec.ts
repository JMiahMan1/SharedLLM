import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages, MESSAGES } from '../fixtures/familyPagesMocks';
import { quietHotReload, screenFindings, settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * Links in the family chat: a YouTube video and a web page get a card, a page
 * that gives none stays a plain link, the video plays only after a tap, the
 * thread stays at its newest message while the cards arrive, and a card can be
 * left out before sending. Hermetic: the server and every site are mocked.
 */

const VIDEO = 'https://www.youtube.com/watch?v=abcdefghijk';
const STORY = 'https://news.example/a-very-long-address/about-the-new-playground-by-the-river?utm_source=family';
const NOTHING = 'https://quiet.example/page';
const PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

const CARDS: Record<string, unknown> = {
  [VIDEO]: { url: VIDEO, title: 'How to build a birdhouse with the children in one rainy afternoon', description: 'Step by step, with a list of everything you need.',
    site_name: 'YouTube', kind: 'video', image: PNG, embed: { provider: 'youtube', id: 'abcdefghijk' } },
  [STORY]: { url: STORY, title: 'The new playground by the river opens on Saturday', description: 'Swings, a climbing net and a water pump, open every day from nine until sunset.',
    site_name: 'Riverside News', kind: 'link', image: PNG, embed: null },
};

async function open(page: Page): Promise<{ errors: string[]; asked: string[]; sent: string[]; outside: string[] }> {
  const asked: string[] = [];
  const sent: string[] = [];
  const outside: string[] = [];
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  const at = (id: number, text: string, mine = false) => ({ ...MESSAGES[mine ? 5 : 0], id, message: text, timestamp: MESSAGES[5].timestamp + id });
  const messages = [...MESSAGES, at(21, `This one is for the weekend ${VIDEO}`), at(22, `Did you see this? ${STORY}`), at(23, `And this: ${NOTHING}`, true)];
  await page.route(/\/api\/communication\/talk\/(messages|send)(\?|$)/, async (route) => {
    if (route.request().method() === 'POST') {
      sent.push(String((route.request().postDataJSON() as { message?: string }).message));
      return route.fulfill({ json: { status: 'SUCCESS', detail: {} } });
    }
    return route.fulfill({ json: { status: 'SUCCESS', detail: { messages: messages.map((m) => ({ ...m, token: 'room-trip' })), last_id: 23 } } });
  });
  await page.route(/\/api\/chat\/rooms\/[^/]+\/link-preview$/, async (route) => {
    const { url } = route.request().postDataJSON() as { url: string };
    asked.push(url);
    await new Promise((resolve) => setTimeout(resolve, 400));
    return route.fulfill({ json: { preview: CARDS[url] ?? null } });
  });
  await page.route(/youtube-nocookie\.com|news\.example|quiet\.example/, (route) => {
    outside.push(route.request().url());
    return route.fulfill({ contentType: 'text/html', body: '<!doctype html><p>player</p>' });
  });
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/family');
  await page.getByRole('list', { name: 'Conversations' }).getByText('Camping trip planning').first().click();
  await expect(page.getByTestId('chat-feed')).toContainText('And this:');
  return { errors, asked, sent, outside };
}

test('links get a card, a video plays after a tap, and nothing jumps', async ({ page }, info) => {
  const { errors, asked, outside } = await open(page);
  const feed = page.getByTestId('chat-feed');
  const video = feed.getByTestId('chat-link-card').filter({ hasText: 'birdhouse' });
  const story = feed.getByTestId('chat-link-card').filter({ hasText: 'playground' });
  await expect(story).toContainText('news.example');
  // The page without a preview is still a link, and the newest message is still the one on screen.
  await expect(feed.getByRole('link', { name: NOTHING })).toBeInViewport();
  expect(await feed.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(80);
  // The box to write in is on the screen too, above the bottom bar.
  await expect(page.getByPlaceholder(/^Message, or/)).toBeInViewport();
  await feed.getByRole('link', { name: VIDEO }).scrollIntoViewIfNeeded();
  await expect(video).toBeVisible();
  await settle(page);
  const found = await screenFindings(page, feed, 'chat links');
  await shot(page, info, 'chat-links');

  // A link further up is looked up once somebody scrolls there, and every link only once.
  await feed.getByRole('link', { name: /^https:\/\/[^ ]*$/ }).first().scrollIntoViewIfNeeded();
  await expect(feed.getByTestId('chat-link-place')).toHaveCount(0);
  expect(new Set(asked).size).toBe(asked.length);
  await feed.evaluate((el) => { el.scrollTop = el.scrollHeight; });

  // No site hears of it before the tap.
  expect(outside).toEqual([]);
  await video.getByTestId('chat-link-play').click();
  await expect(video.getByTestId('chat-link-player')).toHaveAttribute('src', /^https:\/\/www\.youtube-nocookie\.com\/embed\/abcdefghijk/);
  // Playing is not reacting.
  await expect(page.getByTestId('reaction-bar')).toHaveCount(0);
  expect(found, found.join('\n')).toEqual([]);
  expect(errors, errors.join(' | ')).toEqual([]);
});

test('a card can be left out before sending', async ({ page }, info) => {
  const { errors, sent } = await open(page);
  const box = page.getByLabel('Message', { exact: true });
  await box.fill(`Look at this ${STORY}`);
  const draft = page.getByTestId('chat-link-draft');
  await expect(draft).toContainText('The new playground');
  // The box and the card above it take room, and the newest message is still in sight.
  await expect(page.getByTestId('chat-feed').getByRole('link', { name: NOTHING })).toBeInViewport();
  await settle(page);
  await shot(page, info, 'chat-links-draft');
  await draft.getByRole('button', { name: 'Send without a preview' }).click();
  await expect(draft).toHaveCount(0);
  // Somebody reading further up is left where they are when the box grows.
  const feed = page.getByTestId('chat-feed');
  await feed.hover();
  await page.mouse.wheel(0, -600);
  await expect.poll(() => feed.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeGreaterThan(300);
  await settle(page);
  const before = await feed.evaluate((el) => el.scrollTop);
  await box.fill(`Look at this ${STORY}\none\ntwo`);
  await settle(page);
  expect(Math.abs(await feed.evaluate((el) => el.scrollTop) - before)).toBeLessThan(5);
  await box.fill(`Look at this ${STORY}`);
  await box.press('Enter');
  await expect.poll(() => sent).toEqual([`Look at this <${STORY}>`]);
  expect(errors, errors.join(' | ')).toEqual([]);
});
