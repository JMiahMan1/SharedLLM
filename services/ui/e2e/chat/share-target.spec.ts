import { test, expect as baseExpect, type Page, type Route } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages, CONVERSATIONS } from '../fixtures/familyPagesMocks';
import { fakeAndroid } from '../fixtures/fakeAndroid';
import { quietHotReload, settle } from '../fixtures/pageAudit';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * Text shared into the app from another app (Android ACTION_SEND), on every
 * form factor. The "Share to" sheet lists FAMILY conversations only (newest
 * first, with a search field), never Beloved or private ones. Picking one puts
 * the shared text in that chat's message field, below any text already written
 * there; NOTHING is sent until the person taps Send. Cancel throws the shared
 * text away. A text longer than the cap the Android side keeps is cut there,
 * so the web side sees the capped text. Hermetic: the server is mocked.
 */

const SEC = Math.floor(Date.now() / 1000);
const LINK = 'https://example.test/recipe/lemon-loaf';
const LONG = 'Lemon loaf crumbs everywhere. '.repeat(340); // 9,180 chars
const CAPPED = LONG.slice(0, 8000);

interface Run { mocks: HomeMocks; errors: string[]; found: string[]; shareText: string | null }

declare global {
  interface Window {
    __jarvisShareTargetFire?: (text: string) => void;
  }
}

/** Conversations for this test: one private chat first (a share never lists it), then the family rooms. */
const WITH_PRIVATE = [
  { token: 'roomprivate1', display_name: 'Private chat', type: 2, private: true, last_message: 'Encrypted message', last_activity: SEC - 10, unread_messages: 0, can_moderate: true },
  ...CONVERSATIONS,
];

async function open(page: Page, shareText: string | null, conversations: unknown[] = CONVERSATIONS): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  // Registered after the shared mocks, so this answers first.
  await page.route(/\/api\/communication\/talk\/conversations(\?|$)/, (route: Route) => {
    return route.fulfill({ json: { status: 'SUCCESS', detail: { conversations } } });
  });
  await fakeAndroid(page, { shareTarget: { text: shareText } });
  const errors: string[] = [];
  // Other native plugins have no stand-in here: "not implemented on android" is the stand-in's limit.
  page.on('pageerror', (e) => { if (!/plugin is not implemented on android/.test(e.message)) errors.push(e.message); });
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  return { mocks, errors, found: [], shareText };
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

  test('the sheet always shows only family conversations, never Beloved or private', async ({ page }) => {
    const run = await open(page, LINK, WITH_PRIVATE);
    await page.goto('/family?tab=chat');
    await page.evaluate((text) => window.__jarvisShareTargetFire?.(text), run.shareText);

    const sheet = page.getByTestId('share-target-sheet');
    await expect(sheet).toBeVisible();

    // Sheet should show 4 family conversations (the default 4 plus any others)
    const rows = sheet.getByTestId('share-target-row');
    await expect(rows).toHaveCount(4);

    // Private chat should not be visible
    const allText = await sheet.textContent();
    expect(allText).not.toContain('Private chat');
    done(run);
  });
});



  test('should handle attachment-only shares from another app', async ({ page }) => {
    // Mock share target with attachments
    await page.evaluate(() => {
      window.__jarvisShareTargetFire = (text, attachments) => {
        // Mock implementation
      };
    });

    // Go to the share target URL
    await page.goto('/');

    // Simulate receiving a share with attachments via the native plugin
    await page.evaluate((attachments) => {
      const shareData = {
        text: 'Test caption',
        attachments: attachments
      };
      window.__jarvisShareTargetFire(shareData.text, shareData.attachments);
    }, [
      {
        name: 'test_image.jpg',
        mimeType: 'image/jpeg',
        size: 1024,
        uri: 'content://test/uri'
      }
    ]);

    // Click the share button to open the sheet
    await page.click('button[data-testid="share-button"]');

    // Wait for the sheet to appear
    const sheet = page.locator('.share-sheet');

    // Verify the sheet is visible
    await expect(sheet).toBeVisible();

    // Verify attachment preview is shown
    await expect(sheet.locator('[data-testid="attachment-preview"]')).toHaveCount(1);

    // Verify attachment name is displayed
    await expect(sheet.locator('[data-testid="attachment-name"]')).toContainText('test_image.jpg');

    // Close the sheet
    await sheet.locator('[data-testid="close-button"]').click();
  });

  test('should handle text and attachments combined share', async ({ page }) => {
    // Mock share target with text and attachments
    await page.evaluate(() => {
      window.__jarvisShareTargetFire = (text, attachments) => {
        // Mock implementation
      };
    });

    // Go to the share target URL
    await page.goto('/');

    // Simulate receiving a share with text and attachments via the native plugin
    await page.evaluate((text, attachments) => {
      const shareData = {
        text: 'Test caption with attachments',
        attachments: attachments
      };
      window.__jarvisShareTargetFire(text, attachments);
    }, 'Test caption', [
      {
        name: 'test_image.jpg',
        mimeType: 'image/jpeg',
        size: 1024,
        uri: 'content://test/uri'
      }
    ]);

    // Click the share button to open the sheet
    await page.click('button[data-testid="share-button"]');

    // Wait for the sheet to appear
    const sheet = page.locator('.share-sheet');

    // Verify the sheet is visible
    await expect(sheet).toBeVisible();

    // Verify attachment preview is shown
    await expect(sheet.locator('[data-testid="attachment-preview"]')).toHaveCount(1);

    // Verify attachment name is displayed
    await expect(sheet.locator('[data-testid="attachment-name"]')).toContainText('test_image.jpg');

    // Close the sheet
    await sheet.locator('[data-testid="close-button"]').click();
  });
