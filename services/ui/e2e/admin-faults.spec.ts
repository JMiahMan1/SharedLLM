import { test, expect as baseExpect, type Page, type Route } from '@playwright/test';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from './fixtures/layoutChecks';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * Admin > Database & Audit > Faults (services/logging/faults.py) at every
 * hermetic size: the fault-group list - service, the message in plain words,
 * how often today, since when, last time, the state, and the Known and Solved
 * buttons - plus the empty state. Names and messages are made up.
 */

const ADMIN = { id: 1, username: 'pat', display_name: 'Pat', full_name: 'Pat', role: 'admin', is_admin: true, family_role: 'father' };

const nowSec = Math.floor(Date.now() / 1000);

const FAULTS = [
  {
    fingerprint: 'aaaa1111bbbb2222',
    service: 'gateway',
    message: 'Upstream unreachable: POST /api/telemetry/device_health: Cannot connect to host telemetry:8006 ssl:default [Temporary failure in name resolution] while_a_very_long_word_without_any_space_that_has_to_wrap_somewhere_else',
    count_today: 3,
    count_total: 12,
    first_seen: nowSec - 2 * 86400,
    last_seen: nowSec - 600,
    state: 'new' as const,
  },
  {
    fingerprint: 'cccc3333dddd4444',
    service: 'identity',
    message: 'Redis connection refused',
    count_today: 0,
    count_total: 2,
    first_seen: nowSec - 9 * 86400,
    last_seen: nowSec - 8 * 86400,
    state: 'solved' as const,
  },
];

async function mockApi(page: Page, faults: typeof FAULTS) {
  const posted: { fingerprint: string; action: string }[] = [];
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, ADMIN);
  // The admin shell asks for many things; everything not about this page answers empty.
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route: Route) => {
    const req = route.request();
    const p = new URL(req.url()).pathname;
    if (p === '/api/users/me') return route.fulfill({ json: ADMIN });
    if (p === '/api/admin/faults' && req.method() === 'GET') {
      return route.fulfill({ json: { status: 'success', faults } });
    }
    if (p === '/api/admin/faults' && req.method() === 'POST') {
      const url = new URL(req.url());
      posted.push({
        fingerprint: url.searchParams.get('fingerprint') || '',
        action: url.searchParams.get('action') || '',
      });
      return route.fulfill({ json: { status: 'success' } });
    }
    if (p === '/api/deploy-status') return route.fulfill({ status: 404, body: '' });
    if (/\/api\/telemetry\//.test(p)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  return posted;
}

test.describe('Admin > Faults', () => {
  test('lists fault groups with state and buttons, and changes state', async ({ page }, info) => {
    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    const posted = await mockApi(page, FAULTS);
    await page.goto('/admin/database');
    const panel = page.getByTestId('admin-faults');
    await expect(panel).toBeVisible();
    await expect(panel).toContainText('Faults');
    // The first group: service, plain-word message, how often today, since/last, state.
    await expect(panel).toContainText('gateway');
    await expect(panel).toContainText('Cannot connect to host telemetry');
    await expect(panel).toContainText('3 today, 12 in all');
    await expect(panel).toContainText('New');
    // The solved group is listed with its state too.
    await expect(panel).toContainText('Redis connection refused');
    await expect(panel).toContainText('Solved');
    // The buttons work: Known posts action=known for the first group.
    await panel.getByRole('button', { name: /^Known, stay quiet: gateway/ }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0]).toEqual({ fingerprint: 'aaaa1111bbbb2222', action: 'known' });
    // A solved one can be opened again.
    await panel.getByRole('button', { name: /^Open again: identity/ }).click();
    await expect.poll(() => posted.length).toBe(2);
    expect(posted[1]).toEqual({ fingerprint: 'cccc3333dddd4444', action: 'new' });
    await expectNoHorizontalOverflow(page);
    await expectTapTargets(panel);
    await panel.scrollIntoViewIfNeeded();
    await snap(page, info, 'admin-faults');
    expect(errors, `page errors: ${errors.join('; ')}`).toEqual([]);
  });

  test('a long list starts short', async ({ page }) => {
    await mockApi(page, Array.from({ length: 12 }, (_, i) => ({ ...FAULTS[0], fingerprint: `f${i}`, message: `Problem ${i}` })));
    await page.goto('/admin/database');
    const rows = page.getByTestId('admin-faults').getByRole('listitem');
    await expect(rows).toHaveCount(5);
    await page.getByRole('button', { name: 'Show all 12' }).click();
    await expect(rows).toHaveCount(12);
  });

  test('empty state when there are no faults', async ({ page }, info) => {
    await mockApi(page, []);
    await page.goto('/admin/database');
    const panel = page.getByTestId('admin-faults');
    await expect(panel).toBeVisible();
    await expect(panel).toContainText('No faults in the last 30 days.');
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'admin-faults-empty');
  });
});
