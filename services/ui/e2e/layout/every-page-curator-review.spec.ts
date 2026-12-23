import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockCuratorWorkspace } from '../fixtures/curatorWorkspaceMocks';
import { openAllDetails, screenFindings, settle, shot, type Allowed, quietHotReload } from '../fixtures/pageAudit';
import { isPhone } from '../fixtures/screenAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

const ALLOWED: Allowed[] = [
  // The diff editor and code viewer may have wider content; allow on desktop
  { where: /^curator review$/, finding: /the page scrolls sideways by \d+px/, why: 'diff content may be wide on desktop' },
]

interface Run { mocks: HomeMocks; errors: string[]; found: string[] }

async function openCuratorReview(page: Page, ready: (p: Page) => Promise<void>): Promise<Run> {
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  // Register the Curator workspace mocks LAST: Playwright checks routes in
  // reverse registration order, so these take precedence over mockHome's
  // catch-all (which would answer every /api call with an empty list).
  await mockCuratorWorkspace(page);
  await mockHealth(page);
  await mockBible(page);

  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });

  // Navigate to the full-screen review route for the Curator job
  await page.goto('/workspaces/review/job_test0000000001');
  // Wait for the review tab to be available and click it
  await expect(page.getByRole('tab', { name: 'Review' })).toBeVisible({ timeout: 15_000 });
  await page.getByRole('tab', { name: 'Review' }).click();
  await expect(page.getByText('Changed files')).toBeVisible({ timeout: 15_000 });
  await ready(page);

  return { mocks, errors, found: [] };
}

async function check(page: Page, info: TestInfo, run: Run, where: string, scope?: Page['locator'], allowed: Allowed[] = []): Promise<void> {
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

// Main test: file list, diff view, verdict bar, editor modal
test('Curator review: file list, diff view, verdict bar, editor modal', async ({ page }, info) => {
  const run = await openCuratorReview(page, async (p) => {
    await expect(p.getByText('Changed files')).toBeVisible({ timeout: 15_000 });
  });
  await check(page, info, run, 'curator review');

  // Test unified and side-by-side diff views
  await page.getByRole('button', { name: 'Side-by-side' }).click();
  await expect(page.getByText('Old')).toBeVisible();
  await expect(page.getByText('New')).toBeVisible();
  await check(page, info, run, 'curator review side-by-side');

  await page.getByRole('button', { name: 'Unified' }).click();
  await check(page, info, run, 'curator review unified');

  // Test file list toggle
  await page.getByRole('button', { name: 'File list' }).click();
  await expect(page.getByText('Changed files')).toBeHidden();
  await check(page, info, run, 'curator review no file list');

  await page.getByRole('button', { name: 'File list' }).click();
  await check(page, info, run, 'curator review with file list');

  // Test editor modal
  await page.getByRole('button', { name: 'Change code myself' }).click();
  await expect(page.getByRole('dialog', { name: /Editing/i })).toBeVisible();
  await check(page, info, run, 'curator review editor modal', page.getByRole('dialog', { name: /Editing/i }).last());

  await page.getByRole('button', { name: 'Cancel' }).last().click();
  await expect(page.getByRole('dialog', { name: /Editing/i })).toBeHidden();

  // Test disapprove modal
  await page.getByRole('button', { name: 'Disapprove' }).click();
  await expect(page.getByRole('dialog', { name: 'Disapprove this review' })).toBeVisible();
  await check(page, info, run, 'curator review disapprove modal', page.getByRole('dialog', { name: 'Disapprove this review' }));

  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByRole('dialog', { name: 'Disapprove this review' })).toBeHidden();

  // Test your changes preview
  await page.getByRole('button', { name: 'Change code myself' }).click();
  await expect(page.getByRole('dialog', { name: /Editing/i })).toBeVisible();
  await page.getByRole('button', { name: 'Your changes' }).click();
  await expect(page.getByText('Your changes')).toBeVisible();
  await check(page, info, run, 'curator review your changes', page.getByRole('dialog', { name: /Editing/i }).last());

  await page.getByRole('button', { name: 'Cancel' }).last().click();

  done(run);
});

// Mobile form factor test
test('Curator review: mobile file list sheet works on small phone', async ({ page }, info) => {
  test.skip(!isPhone(page), 'Only runs on phone form factor');
  const run = await openCuratorReview(page, async (p) => {
    await expect(p.getByText('Changed files')).toBeVisible({ timeout: 15_000 });
  });
  await check(page, info, run, 'curator review mobile');

  // On mobile, the file list is a bottom sheet
  await page.getByRole('button', { name: 'File list' }).click();
  const sheet = page.locator('[class*="fixed bottom-0"]:has-text("Changed files")');
  await expect(sheet).toBeVisible();
  await check(page, info, run, 'curator review mobile file list sheet', sheet);

  // Select a file from the sheet (the sheet shows basenames with a status mark)
  await page.getByRole('button', { name: /main\.py/ }).first().click();
  await expect(sheet).toBeHidden();
  await check(page, info, run, 'curator review mobile after file select');

  done(run);
});

// Verdict choices test
test('Curator review: all four verdict choices visible', async ({ page }, info) => {
  const run = await openCuratorReview(page, async (p) => {
    await expect(p.getByText('Changed files')).toBeVisible({ timeout: 15_000 });
  });
  await check(page, info, run, 'curator review verdict bar');

  // All four choices should be visible
  await expect(page.getByRole('button', { name: 'Approve' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change code myself' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Send back to AI' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Disapprove' })).toBeVisible();

  // Save comments link should also be present
  await expect(page.getByRole('button', { name: 'Save comments' })).toBeVisible();
});

// Comments test
test('Curator review: line comments and suggestions work', async ({ page }, info) => {
  const run = await openCuratorReview(page, async (p) => {
    await expect(p.getByText('Changed files')).toBeVisible({ timeout: 15_000 });
  });
  await check(page, info, run, 'curator review comments');

  // Hover a diff line to reveal comment button
  const diffLine = page.locator('.font-mono:has-text("print")').first();
  await diffLine.hover();
  await expect(page.getByLabelText('Add comment')).toBeVisible();

  // Click to add a comment
  await page.getByLabelText('Add comment').click();
  await expect(page.getByRole('dialog', { name: /Add comment/i }).first()).toBeVisible();

  // Fill and save
  await page.getByRole('textbox', { name: /comment/i }).fill('Test comment');
  await page.getByRole('button', { name: 'Save' }).click();

  await check(page, info, run, 'curator review after comment');

  done(run);
});
