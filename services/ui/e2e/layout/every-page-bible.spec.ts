import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed, quietHotReload } from '../fixtures/pageAudit';


const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The Bible page (every tab: Read, Today, Play, Memorize, Studies, Progress)
 * on every form factor: nothing drawn past its card or dialog, no text cut off,
 * no control off the screen, no sideways scroll, and 44px targets on phones.
 * Hermetic: fixtures/bibleMocks.ts answers these pages and mockHome's catch-all
 * stays empty. The made-up Bible has long book names and long verses on purpose.
 */

const ALLOWED: Allowed[] = [
  // The reader's verse highlights render outside the text container on purpose.
  { where: /^bible read$/, finding: /outside its card: .*\[data-verse-key="1:1"\]/, why: 'verse highlight extends into margin by design' },
];

interface Run { mocks: HomeMocks; errors: string[]; found: string[] }

async function open(page: Page, path: string, ready: (p: Page) => Locator): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(path);
  await expect(ready(page)).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [] };
}

/** Audit `scope` (the page's main area unless a dialog is given), with every section opened. */
async function check(page: Page, info: TestInfo, run: Run, where: string, scope?: Locator, allowed: Allowed[] = []): Promise<void> {
  const target = scope ?? page.locator('main');
  await settle(page);
  await openAllDetails(target);
  run.found.push(...await screenFindings(page, target, where, [...ALLOWED, ...allowed]));
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

test.describe('every Bible page on every form factor', () => {
  test.describe.configure({ timeout: 180_000 });

  test('Bible: Read tab - chapter, verse actions, search, toolbar', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=read', (p) => p.getByTestId('bible-page-surface'));
    await check(page, info, run, 'bible read');

    // Open verse action sheet by clicking a verse
    const verse = page.getByTestId('bible-verse-1-1').first();
    await verse.click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await check(page, info, run, 'bible verse actions', page.getByRole('dialog').last());
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);

    // Open passage panel
    await page.getByTestId('bible-browse-open').click();
    await expect(page.getByTestId('bible-browse-sheet')).toBeVisible();
    await check(page, info, run, 'bible passage panel', page.getByTestId('bible-browse-sheet'));
    await page.keyboard.press('Escape');

    // Open version panel
    await page.getByTestId('bible-version-open').click();
    await expect(page.getByTestId('bible-version-panel').locator('..').first()).toBeVisible();
    await check(page, info, run, 'bible version panel', page.getByRole('dialog').last());
    await page.keyboard.press('Escape');

    // Open display panel
    await page.getByTestId('bible-display-toggle').click();
    await expect(page.getByTestId('bible-display-panel').locator('..').first()).toBeVisible();
    await check(page, info, run, 'bible display panel', page.getByRole('dialog').last());
    await page.keyboard.press('Escape');
    done(run);
  });

  test('Bible: Today tab - verse of day, devotional, reminders', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=today', (p) => p.getByTestId('bible-today'));
    await check(page, info, run, 'bible today');

    // Click the verse of day "Read" action
    await page.getByTestId('bible-votd-read').click();
    await expect(page.getByTestId('bible-reader-header')).toBeVisible();
    await check(page, info, run, 'bible read from today', page.getByTestId('bible-page-surface'));

    // Go back to Today
    await page.goto('/bible?tab=today');
    await expect(page.getByTestId('bible-today')).toBeVisible();
    await check(page, info, run, 'bible today returned');
    done(run);
  });

  test('Bible: Play tab - daily game, leaderboard, practice games shelf', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=play', (p) => p.getByTestId('bible-games'));
    await check(page, info, run, 'bible play');

    // Check daily game card
    await expect(page.getByTestId('bible-daily-game')).toBeVisible();

    // Check leaderboard
    await expect(page.getByTestId('bible-leaderboard')).toBeVisible();

    // Check games shelf
    await expect(page.getByTestId('bible-games-shelf')).toBeVisible();

    // Start daily game
    await page.getByTestId('bible-game-start-daily').click();
    await expect(page.getByTestId('bible-game-round')).toBeVisible();
    await check(page, info, run, 'bible daily game round', page.getByTestId('bible-game-round'));

    // Quit game
    await page.getByTestId('bible-game-round').getByRole('button', { name: 'Leave the game' }).click();
    await expect(page.getByTestId('bible-games')).toBeVisible();
    await check(page, info, run, 'bible play returned');
    done(run);
  });

  test('Bible: Memorize tab - add verse, memory sets, practice', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=memorize', (p) => p.getByTestId('bible-memorize'));
    await check(page, info, run, 'bible memorize');

    // Nothing on the list yet: no practice button that leads nowhere, but a way to begin.
    await expect(page.getByTestId('bible-memory-nothing-due')).toBeVisible();
    await expect(page.getByTestId('bible-memory-practise-anyway')).toHaveCount(0);
    await expect(page.getByTestId('bible-memory-add-now')).toBeVisible();

    // Check add verse form
    await expect(page.getByRole('textbox', { name: 'Verse to memorise' })).toBeVisible();

    // Check memory sets section
    await check(page, info, run, 'bible memorize sets');
    done(run);
  });

  test('Bible: Studies tab - study books shelf, open book', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=studies', (p) => p.getByTestId('bible-study-books'));
    await check(page, info, run, 'bible studies');

    // Check study books shelf
    await expect(page.getByTestId('bible-study-books-shelf')).toBeVisible();

    // Open first study book
    await page.getByTestId('bible-study-books-shelf').getByRole('button').first().click();
    await expect(page.getByTestId('bible-study-reader')).toBeVisible();
    await check(page, info, run, 'bible study book reader', page.getByTestId('bible-study-reader'));

    // Close book
    await page.getByTestId('bible-study-reader').getByRole('button', { name: 'Back to books' }).click();
    await expect(page.getByTestId('bible-study-books')).toBeVisible();
    await check(page, info, run, 'bible studies returned');
    done(run);
  });

  test('Bible: Progress tab - stats, calendar, badges, saved verses, family feed', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=progress', (p) => p.getByTestId('bible-progress'));
    await check(page, info, run, 'bible progress');

    // Check stats cards
    await expect(page.getByTestId('bible-progress-stats')).toBeVisible();

    // Check encouragement line
    await expect(page.getByTestId('bible-progress-encouragement')).toBeVisible();

    // Check calendar
    await expect(page.getByTestId('bible-progress-calendar')).toBeVisible();

    // Check badges section (may not show if no badges)
    // Check saved verses (may not show if none)
    // Check family feed (may not show if no entries)

    done(run);
  });

  test('Bible: tab navigation - all six tabs accessible and selected style applied', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=read', (p) => p.getByTestId('bible-page'));
    await check(page, info, run, 'bible read tab selected');

    const tabs = ['today', 'play', 'memorize', 'studies', 'progress'];
    for (const tab of tabs) {
      await page.getByTestId(`bible-tab-${tab}`).click();
      await expect(page.getByTestId(`bible-tab-${tab}`)).toHaveAttribute('aria-pressed', 'true');
      await page.waitForLoadState('networkidle', { timeout: 5_000 }).catch(() => {});
      await check(page, info, run, `bible ${tab} tab selected`);
    }

    // Back to read
    await page.getByTestId('bible-tab-read').click();
    await expect(page.getByTestId('bible-tab-read')).toHaveAttribute('aria-pressed', 'true');
    await check(page, info, run, 'bible read tab selected again');
    done(run);
  });

  test('Bible: deep link to study book opens it, with and without a # section', async ({ page }, info) => {
    // Without a section part: the book opens on its first session.
    const plain = await open(page, '/bible?tab=studies&book=7', (p) => p.getByTestId('bible-study-reader'));
    await expect(page.getByTestId('bible-study-reader')).toBeVisible();
    await check(page, info, plain, 'bible deep link study book');
    done(plain);

    // With a section part and a # paragraph anchor: still opens the book.
    const withSection = await open(page, '/bible?tab=studies&book=7&section=s-lesson-3#p-1a2b3c4d', (p) =>
      p.getByTestId('bible-study-reader'));
    await expect(page.getByTestId('bible-study-reader')).toBeVisible();
    await check(page, info, withSection, 'bible deep link study book section');
    done(withSection);
  });
});