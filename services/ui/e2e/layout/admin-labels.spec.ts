import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockSettingsPages } from '../fixtures/settingsPagesMocks';
import { findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * The Admin console (/admin, every section) and Identity (/identity) stay
 * readable at 100% and 130% text: every word a person reads is at least 12px,
 * every field at least 16px, nothing cut off, and the page never scrolls
 * sideways, with the long made-up names settingsPagesMocks fills every list
 * with. The frame around the page (header, bottom nav) is audited by
 * frame-labels.spec.ts; this is each page's own area. Hermetic: mockHome
 * answers the household first, mockSettingsPages the admin/identity calls, and
 * anything not mocked shows up in `unmocked` instead of an empty list.
 */

const ADMIN_AREA = '[data-testid="admin-page"]';
const IDENTITY_AREA = '[data-testid="identity-page"]';

interface Run { mocks: Awaited<ReturnType<typeof mockHome>>; errors: string[]; found: string[] }

/** Wait for a heading the page's own content renders (not the shell's). */
const heading = (name: string) => async (page: Page) => {
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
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
  { path: '/admin/groups', label: 'groups', wait: heading('Media Groups') },
  { path: '/admin/hardware', label: 'hardware', wait: heading('Hardware Registry') },
  { path: '/admin/firmware', label: 'firmware', wait: panel('firmware-panel') },
  { path: '/admin/monitor', label: 'telemetry', wait: heading('Telemetry Overview') },
  { path: '/admin/storage', label: 'storage', wait: heading('Per-user storage') },
  { path: '/admin/network', label: 'network', wait: panel('network-panel') },
  { path: '/admin/intercom', label: 'intercom', wait: heading('Start Intercom Session') },
  { path: '/admin/ops', label: 'raven', wait: heading('Raven Mission Control') },
  { path: '/admin/integrations', label: 'settings', wait: heading('DNS Management') },
  { path: '/admin/database', label: 'database', wait: heading('Advanced Database Insights') },
  { path: '/admin/health', label: 'health', wait: panel('readiness-service') },
  { path: '/admin/services', label: 'services', wait: heading('System Services Health') },
  { path: '/admin/bible', label: 'bible', wait: panel('bible-admin') },
];

const waitIdentity = panel('identity-page');

async function boot(page: Page): Promise<Run> {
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
  run.found.push(...(await page.evaluate(findCutText, scope)).map((f) => `${where}: ${f}`));
  await expectNoHorizontalOverflow(page);
  await shot(page, info, where.replace(/\W+/g, '-'));
}

function done(run: Run) {
  expect(run.found, run.found.join('\n')).toEqual([]);
  expect(run.errors, `page errors: ${run.errors.join(' | ')}`).toEqual([]);
  expect(run.mocks.unmocked, `unmocked: ${run.mocks.unmocked.join(', ')}`).toEqual([]);
}

/** Open a form (dialog), audit it, close it again. */
async function lookForm(page: Page, run: Run, open: string, where: string, zoom: number, info: TestInfo): Promise<void> {
  await page.getByRole('button', { name: open }).first().click();
  await look(page, run, where, zoom, ADMIN_AREA, info);
  await page.keyboard.press('Escape');
  await settle(page);
}

test.describe('Admin and Identity labels are readable', () => {
  test.describe.configure({ timeout: 900_000 });

  // Narrow phones are the hard case: 360px and 320px, at 100% and 130% text
  // like Android's font-size setting.
  for (const [width, height, zoom] of [[360, 740, 1], [320, 640, 1], [360, 740, 1.3], [320, 640, 1.3]]) {
    test(`no text is cut off or tiny in the Admin sections at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      const run = await boot(page);
      for (const tab of TABS) {
        await page.goto(tab.path);
        await tab.wait(page);
        await look(page, run, `admin ${tab.label} ${width} ${zoom * 100}`, zoom, ADMIN_AREA, info);
        if (tab.label === 'users') await lookForm(page, run, 'Create User', `admin create-user ${width} ${zoom * 100}`, zoom, info);
        if (tab.label === 'device-access') await lookForm(page, run, /Manage access/, `admin access-sheet ${width} ${zoom * 100}`, zoom, info);
      }
      done(run);
    });

    test(`no text is cut off or tiny on Identity at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
      await page.setViewportSize({ width, height });
      const run = await boot(page);
      await page.goto('/identity');
      await waitIdentity(page);
      await look(page, run, `identity ${width} ${zoom * 100}`, zoom, IDENTITY_AREA, info);
      await lookForm(page, run, 'Generate New Key', `identity new-key ${width} ${zoom * 100}`, zoom, info);
      done(run);
    });
  }

  test('no text is cut off or tiny in the Admin sections on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width, height } = page.viewportSize()!;
    const run = await boot(page);
    for (const tab of TABS) {
      for (const zoom of [1, 1.3]) {
        await page.goto(tab.path);
        await tab.wait(page);
        await look(page, run, `admin ${tab.label} ${width} ${zoom * 100}`, zoom, ADMIN_AREA, info);
        if (tab.label === 'users') await lookForm(page, run, 'Create User', `admin create-user ${width} ${zoom * 100}`, zoom, info);
        if (tab.label === 'device-access') await lookForm(page, run, /Manage access/, `admin access-sheet ${width} ${zoom * 100}`, zoom, info);
      }
    }
    void height;
    done(run);
  });

  test('no text is cut off or tiny on Identity on the other form factors', async ({ page }, info) => {
    test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
    const { width } = page.viewportSize()!;
    const run = await boot(page);
    for (const zoom of [1, 1.3]) {
      await page.goto('/identity');
      await waitIdentity(page);
      await look(page, run, `identity ${width} ${zoom * 100}`, zoom, IDENTITY_AREA, info);
      await lookForm(page, run, 'Generate New Key', `identity new-key ${width} ${zoom * 100}`, zoom, info);
    }
    done(run);
  });
});
