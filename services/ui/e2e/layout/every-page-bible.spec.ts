import { test, expect as baseExpect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed, quietHotReload } from '../fixtures/pageAudit';
import { isPhone } from '../fixtures/screenAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The Bible pages (Read, Today, Play, Memorize, Studies, Progress) on every
 * form factor: nothing drawn past its card or dialog, no text cut off, no
 * control off the screen, no sideways scroll, and 44px targets on phones.
 * Hermetic: fixtures/bibleMocks.ts answers these pages and mockHome's catch-all
 * stays empty. The made-up Bible has long names and long text on purpose.
 */

const ALLOWED: Allowed[] = [];

interface Run { mocks: unknown; errors: string[]; found: string[] }

async function open(page: Page, path: string, ready: (p: Page) => Locator, today?: Date): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  const unknown = await mockBible(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  await page.goto(path);
  await expect(ready(page)).toBeVisible().catch((e: Error) => {
    throw new Error(`${e.message}\npage errors: ${errors.join(' | ')}\nunmocked: ${mocks.unmocked.join(', ')}`);
  });
  return { mocks, errors, found: [], unknown };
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

/** Open the Read tab and verify the reader layout. */
async function readTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Read' }).click();
  await expect(page.getByRole('tab', { name: 'Read' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'read');
}

/** Open the Today tab and verify the today layout. */
async function todayTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Today' }).click();
  await expect(page.getByRole('tab', { name: 'Today' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'today');
}

/** Open the Play tab and verify the games layout. */
async function playTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Play' }).click();
  await expect(page.getByRole('tab', { name: 'Play' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'play');
}

/** Open the Memorize tab and verify the memorize layout. */
async function memorizeTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Memorize' }).click();
  await expect(page.getByRole('tab', { name: 'Memorize' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'memorize');
}

/** Open the Studies tab and verify the studies layout. */
async function studiesTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Studies' }).click();
  await expect(page.getByRole('tab', { name: 'Studies' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'studies');
}

/** Open the Progress tab and verify the progress layout. */
async function progressTab(page: Page, run: Run) {
  await page.getByRole('tab', { name: 'Progress' }).click();
  await expect(page.getByRole('tab', { name: 'Progress' })).toHaveAttribute('aria-selected', 'true');
  await check(page, info, run, 'progress');
}

test.describe('every Bible page on every form factor', () => {
  test.describe.configure({ timeout: 120_000 });

  test('Bible: Read tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=read', (p) => p.getByTestId('bible-page'));
    await readTab(page, run);
    done(run);
  });

  test('Bible: Today tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=today', (p) => p.getByTestId('bible-page'));
    await todayTab(page, run);
    done(run);
  });

  test('Bible: Play tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=play', (p) => p.getByTestId('bible-page'));
    await playTab(page, run);
    done(run);
  });

  test('Bible: Memorize tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=memorize', (p) => p.getByTestId('bible-page'));
    await memorizeTab(page, run);
    done(run);
  });

  test('Bible: Studies tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=studies', (p) => p.getByTestId('bible-page'));
    await studiesTab(page, run);
    done(run);
  });

  test('Bible: Progress tab on all form factors', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=progress', (p) => p.getByTestId('bible-page'));
    await progressTab(page, run);
    done(run);
  });

  test('Bible: open study book from shelf', async ({ page }, info) => {
    const run = await open(page, '/bible?tab=studies', (p) => p.getByTestId('bible-page'));
    await studiesTab(page, run);
    // Open the first study book on the shelf
    await page.getByRole('button', { name: /Continue/ }).first().click();
    await check(page, info, run, 'study book open');
    done(run);
  });
});