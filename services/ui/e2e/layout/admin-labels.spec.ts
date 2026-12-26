import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockSettingsPages } from '../fixtures/settingsPagesMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The Admin console (/admin, every section), Identity (/identity) and Settings (/settings) stay
 * readable at 100% and 130% text: every word a person reads is at least 12px,
 * every field at least 16px, nothing cut off, broken inside a word or on top of
 * something else, and the page never scrolls sideways, with the long made-up names settingsPagesMocks fills every list
 * with. The frame around the page (header, bottom nav) is audited by
 * frame-labels.spec.ts; this is each page's own area. Hermetic: mockHome
 * answers the household first, mockSettingsPages the admin/identity calls, and
 * anything not mocked shows up in `unmocked` instead of an empty list.
 */

const ADMIN_AREA = '[data-testid="admin-page"]';
const IDENTITY_AREA = '[data-testid="identity-page"]';

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

/** Wait for a heading the page's own content renders. */
const heading = (name: string) => async (page: Page) => {
  await expect(page.getByRole('heading', { name })).toBeVisible();
};

/** Wait for a panel the page's own content renders. */
const panel = (testId: string) => async (page: Page) => {
  await expect(page.getByTestId(testId)).toBeVisible();
};

/** The marker each Admin section must show before any measuring starts. */
const TABS: { path: string; label: string; wait: (page: Page) => Promise<void> }[] = [
  { path: '/admin/users', label: 'users', wait: heading('User Management') },
  { path: '/admin/device-access', label: 'device-access', wait: panel('device-access-list') },
  { path: '/admin/people', label: 'people', wait: panel('admin-people') },
  { path: '/admin/groups', label: 'groups', wait: panel('admin-page') },
  { path: '/admin/hardware', label: 'hardware', wait: heading('Hardware Registry') },
  { path: '/admin/firmware', label: 'firmware', wait: panel('firmware-panel') },
  { path: '/admin/monitor', label: 'telemetry', wait: panel('admin-page') },
  { path: '/admin/storage', label: 'storage', wait: panel('admin-page') },
  { path: '/admin/network', label: 'network', wait: panel('network-panel') },
  { path: '/admin/intercom', label: 'intercom', wait: panel('admin-page') },
  { path: '/admin/ops', label: 'raven', wait: panel('admin-page') },
  { path: '/admin/integrations', label: 'settings', wait: panel('admin-page') },
  { path: '/admin/database', label: 'database', wait: panel('admin-page') },
  { path: '/admin/health', label: 'health', wait: panel('readiness-board') },
  { path: '/admin/services', label: 'services', wait: panel('admin-page') },
  { path: '/admin/bible', label: 'bible', wait: panel('bible-admin') },
];

async function boot(page: Page): Promise<Run> {
  page.setDefaultTimeout(15_000);
  await quietHotReload(page);
  const mocks = await mockHome(page, 'admin');
  await mockHealth(page);
  await mockSettingsPages(page);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) errors.push(m.text().slice(0, 400));
  });
  return { mocks, errors, found: [] };
}

/** Audit the page's own area (or an open dialog, which findCutText prefers). */
async function look(page: Page, run: Run, where: string, zoom: number, scope: string, info: TestInfo): Promise<void> {
  await settle(page);
  await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)];
  run.found.push(...found.map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

/** Open a form, audit it on its own, and close it again. */
async function lookForm(page: Page, run: Run, open: string | RegExp, where: string, zoom: number, info: TestInfo): Promise<void> {
  await page.getByRole('button', { name: open }).first().click();
  await expect(page.getByRole('dialog').first()).toBeVisible();
  await look(page, run, where, zoom, '[role="dialog"]', info);
}

const FORMS: Record<string, string | RegExp> = { users: 'Create User', 'device-access': /Manage access/ };

/** Every Admin section, opened by its own address, and the forms two of them hold. */
async function auditAdmin(page: Page, width: number, zoom: number, info: TestInfo) {
  const run = await boot(page);
  for (const tab of TABS) {
    await page.goto(tab.path);
    try {
      await tab.wait(page);
    } catch {
      run.found.push(`admin ${tab.label} ${width} ${zoom * 100}: did not open`);
      continue;
    }
    await look(page, run, `admin ${tab.label} ${width} ${zoom * 100}`, zoom, ADMIN_AREA, info);
    if (FORMS[tab.label]) await lookForm(page, run, FORMS[tab.label], `admin ${tab.label} form ${width} ${zoom * 100}`, zoom, info);
  }
  done(run);
}

test('on a phone the section starts on the first screen and the choice box opens another', async ({ page }, info) => {
  const run = await boot(page);
  await page.goto('/admin/storage');
  const phone = page.viewportSize()!.width < 640;
  const choice = page.getByTestId('admin-section-select');
  if (!phone) {
    await expect(page.getByRole('tab', { name: 'Storage' })).toHaveAttribute('aria-selected', 'true');
    await expect(choice).toBeHidden();
    return;
  }
  await expect(choice).toHaveValue('storage');
  await expect(page.getByText('Per-user storage')).toBeAttached();
  await choice.selectOption({ label: 'Firmware' });
  await expect(page).toHaveURL(/\/admin\/firmware$/);
  const box = await page.getByTestId('firmware-panel').boundingBox();
  expect(box!.y, 'the section is on the first screen').toBeLessThan(page.viewportSize()!.height - 80);
  await shot(page, info, 'admin-section-choice');
  done(run);
});

async function auditIdentity(page: Page, width: number, zoom: number, info: TestInfo) {
  const run = await boot(page);
  await page.goto('/identity');
  await panel('identity-page')(page);
  await look(page, run, `identity ${width} ${zoom * 100}`, zoom, IDENTITY_AREA, info);
  await lookForm(page, run, 'Generate New Key', `identity new-key ${width} ${zoom * 100}`, zoom, info);
  done(run);
}

/** Settings is one long page: every section must be there, then all of it is measured. */
async function auditSettings(page: Page, width: number, zoom: number, info: TestInfo) {
  const run = await boot(page);
  await page.goto('/settings');
  for (const section of ['appearance', 'voice', 'weather', 'family', 'device', 'watch', 'notifications']) {
    await expect(page.locator(`[data-focus-id="section-${section}"]`)).toBeVisible();
  }
  await look(page, run, `settings ${width} ${zoom * 100}`, zoom, 'main', info);
  done(run);
}

test.describe('Admin, Identity and Settings labels are readable', () => {
  test.describe.configure({ timeout: 300_000 });

  for (const zoom of [1, 1.3]) {
    for (const [page_, audit] of [['the Admin sections', auditAdmin], ['Identity', auditIdentity], ['Settings', auditSettings]] as const) {
      test(`no text is cut off or tiny in ${page_} with ${zoom * 100}% text`, async ({ page }, info) => {
        await audit(page, page.viewportSize()!.width, zoom, info);
      });

      // Narrow Android phones are the hard case; hermetic-small-phone is 320px wide itself.
      test(`no text is cut off or tiny in ${page_} at 360px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
        await page.setViewportSize({ width: 360, height: 740 });
        await audit(page, 360, zoom, info);
      });
    }
  }
});
