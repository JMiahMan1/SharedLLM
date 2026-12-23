import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockCuratorWorkspace } from '../fixtures/curatorWorkspaceMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

const ALLOWED: Allowed[] = [
  { where: /curator review/, finding: /under 44px: (Comment on|No line)/, why: 'Line comment trigger buttons and change bars are inline diff elements' },
];

interface Run { mocks: HomeMocks; errors: string[]; found: string[] }

async function openCuratorReview(page: Page): Promise<Run> {
  const mocks = await mockHome(page, 'admin');
  // Register Curator mocks LAST so they take precedence over home catch-alls.
  await mockCuratorWorkspace(page);
  await mockHealth(page);
  await mockBible(page);

  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });

  await page.goto('/workspaces/review/job_test0000000001');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/review\/job_test0000000001/);
  await expect(page.getByRole('heading', { name: /Fix the greeting/i })).toBeVisible({ timeout: 15_000 });
  // The review view is a section inside the shell's single <main>. A nested
  // second <main> broke locator('main') and let the outer main scroll.
  await expect(page.locator('main')).toHaveCount(1);
  // The page fills exactly the room the shell leaves: the outer main must not
  // scroll, so the decision bar can never end up below the fold.
  const outerOverflow = await page.locator('main').evaluate((el) => el.scrollHeight - el.clientHeight);
  expect(outerOverflow, 'outer main must not scroll').toBeLessThanOrEqual(1);
  return { mocks, errors, found: [] };
}

async function check(page: Page, info: TestInfo, run: Run, where: string, scope?: Page['locator'], allowed: Allowed[] = []): Promise<void> {
  const target = scope ?? page.locator('[data-testid="workspace-review-view"]');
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

test('Curator review: shows the code and the four choices', async ({ page }, info) => {
  const run = await openCuratorReview(page);
  await check(page, info, run, 'curator review');

  // The person sees what they need to decide (title/why/question/size).
  // On mobile: in folded block (sm:hidden). On desktop: in grid (hidden sm:grid).
  const viewport = page.viewportSize();
  const isMobile = viewport ? viewport.width < 640 : false;
  
  if (isMobile) {
    await expect(page.getByText('What you need to decide').first()).toBeVisible();
    await expect(page.getByText('Should this greeting go in as it is?').first()).toBeVisible();
  } else {
    // On desktop, these are in the grid layout
    await expect(page.getByText('What you need to decide').nth(1)).toBeVisible();
    await expect(page.getByText('Should this greeting go in as it is?').nth(1)).toBeVisible();
  }

  // All four choices are in view.
  const approve = page.getByRole('button', { name: 'Approve', exact: true });
  const change = page.getByRole('button', { name: 'Change the code myself', exact: true });
  const sendBack = page.getByRole('button', { name: 'Send back to AI', exact: true });
  const disapprove = page.getByRole('button', { name: 'Disapprove', exact: true });
  await expect(approve).toBeVisible();
  await expect(change).toBeVisible();
  await expect(sendBack).toBeVisible();
  await expect(disapprove).toBeVisible();
  // On mobile, the decision bar is sticky at bottom and should be in viewport.
  // On desktop, the page uses sticky positioning; check visibility only.
  if (isMobile) {
    for (const btn of [approve, change, sendBack, disapprove]) {
      await expect(btn).toBeInViewport();
    }
  }

  // Code is visible without scrolling on a phone (the diff is in view).
  const diff = page.getByTestId('review-diff');
  await expect(diff).toBeVisible();
  await expect(diff).toBeInViewport();
  await expect(page.getByTestId('review-diff')).toBeVisible();

  done(run);
});

test('Curator review: file list, next/prev, and comment on a line', async ({ page }, info) => {
  const run = await openCuratorReview(page);
  await check(page, info, run, 'curator review files');

  const viewport = page.viewportSize();
  const isMobile = viewport ? viewport.width < 640 : false;

  // File list shows the count (7 files in mock) and the big file.
  if (isMobile) {
    await page.getByRole('button', { name: 'Open file list' }).click();
    await page.waitForTimeout(500);
  }
  await page.getByRole('button', { name: /big_change\.ts/ }).click();
  await expect(page.getByRole('heading', { name: /big_change\.ts/ })).toBeVisible();
  await expect(page.getByText(/oldValue0/).first()).toBeVisible();

  // Next/previous file controls work.
  await page.getByRole('button', { name: 'Next file' }).click();
  await expect(page.getByRole('heading', { name: /main\.py/ })).toBeVisible();
  await page.getByRole('button', { name: 'Previous file' }).click();
  await expect(page.getByRole('heading', { name: /big_change\.ts/ })).toBeVisible();

  // Comment on a line.
  if (isMobile) {
    await page.getByRole('button', { name: 'Open file list' }).click();
    await page.waitForTimeout(500);
  }
  await page.getByRole('button', { name: /main\.py/ }).click();
  await expect(page.getByRole('heading', { name: /main\.py/ })).toBeVisible();
  const lineBtn = page.getByLabel(/Comment on (new|old) line 2/).first();
  await lineBtn.click();
  await expect(page.getByLabel('Comment', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Suggest a change' }).click();
  await expect(page.getByLabel('Suggested change')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel' }).first().click();

  await check(page, info, run, 'curator review after comment');
  done(run);
});

test('Curator review: change the code myself opens editor', async ({ page }, info) => {
  const run = await openCuratorReview(page);
  await page.getByRole('button', { name: 'Change the code myself', exact: true }).click();
  await expect(page.getByRole('dialog', { name: /Editing/i })).toBeVisible();
  await check(page, info, run, 'curator review editor', page.getByRole('dialog', { name: /Editing/i }));
  await page.getByRole('button', { name: 'Close editor' }).click();
  await expect(page.getByRole('dialog', { name: /Editing/i })).toBeHidden();
  done(run);
});

test('Curator review: disapprove asks for reason and confirmation', async ({ page }, info) => {
  const run = await openCuratorReview(page);
  await page.getByRole('button', { name: 'Disapprove', exact: true }).click();
  await expect(page.getByLabel('Reason for disapproving')).toBeVisible();
  await page.getByLabel('Reason for disapproving').fill('Not safe to ship');
  await page.getByRole('button', { name: 'Disapprove', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Yes, disapprove' })).toBeVisible();
  await check(page, info, run, 'curator review disapprove confirm');
  done(run);
});
