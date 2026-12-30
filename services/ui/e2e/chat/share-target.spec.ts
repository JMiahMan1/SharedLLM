import { test, expect as baseExpect, type Page, type Route } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages, CONVERSATIONS } from '../fixtures/familyPagesMocks';
import { fakeAndroid, type FakeShareAttachment } from '../fixtures/fakeAndroid';
import { quietHotReload, settle } from '../fixtures/pageAudit';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * Text and attachments shared into the app from another app (Android ACTION_SEND), on every
 * form factor. The "Share to" sheet lists FAMILY conversations only (newest
 * first, with a search field), never Beloved or private ones. Picking one puts
 * the shared text in that chat's message field and attachments in the tray,
 * below any text already written there; NOTHING is sent until the person taps
 * Send. Cancel throws the shared content away. A text longer than the cap the
 * Android side keeps is cut there, so the web side sees the capped text.
 * Hermetic: the server is mocked.
 */

const SEC = Math.floor(Date.now() / 1000);
const LINK = 'https://example.test/recipe/lemon-loaf';
const LONG = 'Lemon loaf crumbs everywhere. '.repeat(340); // 9,180 chars
const CAPPED = LONG.slice(0, 8000);

interface Run {
  mocks: HomeMocks;
  errors: string[];
  found: string[];
  shareText: string | null;
  shareAttachments: FakeShareAttachment[];
}

declare global {
  interface Window {
    __jarvisShareTargetFire?: (text: string | null, attachments?: FakeShareAttachment[]) => void;
  }
}

/** Conversations for this test: one private chat first (a share never lists it), then the family rooms. */
const WITH_PRIVATE = [
  { token: 'roomprivate1', display_name: 'Private chat', type: 2, private: true, last_message: 'Encrypted message', last_activity: SEC - 10, unread_messages: 0, can_moderate: true },
  ...CONVERSATIONS,
];

async function open(
  page: Page,
  shareText: string | null,
  conversations: unknown[] = CONVERSATIONS,
  shareAttachments: FakeShareAttachment[] = [],
): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  // Registered after the shared mocks, so this answers first.
  await page.route(/\/api\/communication\/talk\/conversations(\?|$)/, (route: Route) => {
    return route.fulfill({ json: { status: 'SUCCESS', detail: { conversations } } });
  });
  await fakeAndroid(page, { shareTarget: { text: shareText, attachments: shareAttachments } });
  const errors: string[] = [];
  // Other native plugins have no stand-in here: "not implemented on android" is the stand-in's limit.
  page.on('pageerror', (e) => { if (!/plugin is not implemented on android/.test(e.message)) errors.push(e.message); });
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  return { mocks, errors, found: [], shareText, shareAttachments };
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

/** Posts this run made to the send endpoint. */
function sends(mocks: HomeMocks): Array<{ path: string; body: unknown }> {
  return mocks.posts.filter((p) => p.path === '/api/communication/talk/messages');
}

/** The message field in the open chat. */
function composer(page: Page) {
  return page.getByLabel('Message', { exact: true });
}

test.describe('share text from another app into the family chat', () => {
  test.describe.configure({ timeout: 120_000 });

  test('a shared link lands in the chosen chat and nothing is sent', async ({ page }, info) => {
    const run = await open(page, LINK);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);

    // The sheet is up with the shared text shown as a preview.
    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet).toContainText(LINK);

    // Family conversations, newest first.
    const rows = sheet.getByTestId('share-target-row');
    await expect(rows).toHaveCount(4);
    await expect(rows.first()).toHaveAttribute('data-token', 'room-family');
    await expect(rows.nth(1)).toHaveAttribute('data-token', 'room-sky');
    await expect(rows.nth(2)).toHaveAttribute('data-token', 'room-jordan');
    await expect(rows.nth(3)).toHaveAttribute('data-token', 'room-trip');

    await expectTapTargets(sheet);
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'share-target-sheet');

    // Picking one opens the chat with the text in the field, nothing sent.
    await rows.first().click();
    await expect(composer(page)).toHaveValue(LINK);
    await settle(page);
    expect(sends(run.mocks), JSON.stringify(sends(run.mocks))).toEqual([]);
    done(run);
  });

  test('private conversations are never listed; the search field filters', async ({ page }, info) => {
    const run = await open(page, 'Made-up plan for Saturday', WITH_PRIVATE);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId('share-target-row')).toHaveCount(4);
    await expect(sheet).not.toContainText('Private chat');

    // The search field narrows the list.
    await sheet.getByTestId('share-target-search').fill('jordan');
    await expect(sheet.getByTestId('share-target-row')).toHaveCount(1);
    await expect(sheet.getByTestId('share-target-row').first()).toHaveAttribute('data-token', 'room-jordan');
    await snap(page, info, 'share-target-search');

    // Picking the found conversation still lands the text in the field.
    await sheet.getByTestId('share-target-row').first().click();
    await expect(composer(page)).toHaveValue('Made-up plan for Saturday');
    done(run);
  });

  test('cancel throws the shared text away', async ({ page }) => {
    const run = await open(page, LINK);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await sheet.getByTestId('share-target-cancel').click();
    await expect(sheet).toHaveCount(0);

    // The list is there, no chat opened by itself, no staged text anywhere.
    await expect(page.getByRole('list', { name: 'Conversations' })).toBeVisible();
    // A phone shows the list only; a wide screen has a chat open beside it, whose field stays empty.
    if (await composer(page).count()) await expect(composer(page)).toHaveValue('');
    await settle(page);
    expect(sends(run.mocks)).toEqual([]);
    done(run);
  });

  test('text already written is kept above the shared text', async ({ page }) => {
    const run = await open(page, null);
    await page.goto('/family?chat=room-family');

    // A draft half written in the chat that is open.
    const draft = 'Meet at the car at five';
    await composer(page).fill(draft);

    // A share arrives while the app is already open (singleTask onNewIntent).
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), LINK);
    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();

    // The conversation that is already open can be picked again and keeps the draft.
    await sheet.getByTestId('share-target-row').first().click();
    await expect(composer(page)).toHaveValue(`${draft}\n${LINK}`);
    await settle(page);
    expect(sends(run.mocks)).toEqual([]);
    done(run);
  });

  test('a very long text is cut to what the Android side keeps', async ({ page }, info) => {
    const run = await open(page, LONG);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await sheet.getByTestId('share-target-row').first().click();
    await expect(composer(page)).toHaveValue(CAPPED);
    await snap(page, info, 'share-target-long-text');
    await settle(page);
    expect(sends(run.mocks)).toEqual([]);
    done(run);
  });

  test('the sheet fits 320 and 360 px at 130 % text', async ({ page }) => {
    const run = await open(page, LONG);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);
    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();

    await enlargeText(page, 1.3);
    const own = page.viewportSize() ?? { width: 1440, height: 900 };
    const problems: string[] = [];
    for (const width of [320, 360, own.width]) {
      await page.setViewportSize({ width, height: own.height });
      await page.waitForTimeout(150);
      const scroll = await page.evaluate(() => ({
        doc: document.documentElement.scrollWidth,
        inner: document.documentElement.clientWidth,
      }));
      if (scroll.doc > scroll.inner + 1) problems.push(`${width}px: the page scrolls sideways (${scroll.doc} > ${scroll.inner})`);
      const cut = await page.evaluate(findCutText);
      problems.push(...cut.map((c) => `${width}px: ${c}`));
    }
    expect(problems, problems.join('\n')).toEqual([]);
    done(run);
  });

  test('a shared picture lands in the chosen chat as a pending attachment and nothing is sent', async ({ page }, info) => {
    const picture: FakeShareAttachment = { name: 'holiday-photo.jpg', mimeType: 'image/jpeg', size: 245760, uri: 'content://media/photo/1' };
    const run = await open(page, 'Look at this', WITH_PRIVATE, [picture]);
    await page.goto('/family?tab=chat');
    await page.evaluate(({ text, attachments }) => window.__jarvisShareTargetFire?.(text, attachments), { text: run.shareText, attachments: run.shareAttachments });

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    // The attachment is shown in the sheet preview, never Beloved/private.
    await expect(sheet.getByTestId('share-target-attachment-0')).toContainText('holiday-photo.jpg');
    await expect(sheet.getByTestId('share-target-row')).toHaveCount(4);
    await expect(sheet).not.toContainText('Private chat');
    await expect(sheet).not.toContainText('Beloved');

    await sheet.getByTestId('share-target-row').first().click();
    // The text lands in the field and the picture lands in the tray. Nothing is sent until Send.
    await expect(composer(page)).toHaveValue('Look at this');
    const tray = page.getByTestId('attachment-tray');
    await expect(tray).toBeVisible();
    await expect(tray).toContainText('holiday-photo.jpg');
    await settle(page);
    expect(sends(run.mocks), JSON.stringify(sends(run.mocks))).toEqual([]);
    await snap(page, info, 'share-target-picture-staged');
    done(run);
  });

  test('a shared video or file lands in the tray and nothing is sent until Send', async ({ page }, info) => {
    const video: FakeShareAttachment = { name: 'family-video.mp4', mimeType: 'video/mp4', size: 1048576, uri: 'content://media/video/2' };
    const file: FakeShareAttachment = { name: 'notes.pdf', mimeType: 'application/pdf', size: 8192, uri: 'content://docs/file/3' };
    const run = await open(page, null, WITH_PRIVATE, [video, file]);
    await page.goto('/family?tab=chat');
    await page.evaluate(({ text, attachments }) => window.__jarvisShareTargetFire?.(text, attachments), { text: run.shareText, attachments: run.shareAttachments });

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId('share-target-attachment-0')).toContainText('family-video.mp4');
    await expect(sheet.getByTestId('share-target-attachment-1')).toContainText('notes.pdf');
    // Never Beloved/private.
    await expect(sheet).not.toContainText('Private chat');
    await expect(sheet).not.toContainText('Beloved');

    await sheet.getByTestId('share-target-row').nth(1).click(); // Skywatchers
    const tray = page.getByTestId('attachment-tray');
    await expect(tray).toBeVisible();
    await expect(tray).toContainText('family-video.mp4');
    await expect(tray).toContainText('notes.pdf');
    await settle(page);
    expect(sends(run.mocks), JSON.stringify(sends(run.mocks))).toEqual([]);
    await snap(page, info, 'share-target-video-file-staged');
    done(run);
  });

  test('cancel throws a shared attachment away and nothing is sent', async ({ page }) => {
    const file: FakeShareAttachment = { name: 'notes.pdf', mimeType: 'application/pdf', size: 8192, uri: 'content://docs/file/3' };
    const run = await open(page, null, CONVERSATIONS, [file]);
    await page.goto('/family?tab=chat');
    await page.evaluate(({ text, attachments }) => window.__jarvisShareTargetFire?.(text, attachments), { text: run.shareText, attachments: run.shareAttachments });

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId('share-target-attachment-0')).toContainText('notes.pdf');
    await sheet.getByTestId('share-target-cancel').click();
    await expect(sheet).toHaveCount(0);

    await expect(page.getByRole('list', { name: 'Conversations' })).toBeVisible();
    if (await composer(page).count()) {
      await expect(composer(page)).toHaveValue('');
      await expect(page.getByTestId('attachment-tray')).toHaveCount(0);
    }
    await settle(page);
    expect(sends(run.mocks)).toEqual([]);
    done(run);
  });
});
