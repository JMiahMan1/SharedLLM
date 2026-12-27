import { test, expect as baseExpect, type Page, type Route } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { controlsOffScreen, expectNoHorizontalOverflow, expectTapTargets, snap } from './fixtures/layoutChecks';
import { STATS } from './fixtures/adminPersonStats';

const expect = baseExpect.configure({ timeout: 15_000 });

/**
 * Admin > People (docs/PROFILE_STATS.md) at every hermetic size: the flags
 * first, request outcomes, devices and collection health, what is used and
 * what is missing, screen time, the Guardian and errors, then the person's
 * profile without the opt-in. The server refuses non-admins (gateway tests);
 * here a member is shown the app's refusal and never asks for the stats.
 */

const ADMIN = { id: 1, username: 'pat', display_name: 'Pat', full_name: 'Pat', role: 'admin', is_admin: true, family_role: 'father' };
const MEMBER = { id: 2, username: 'kit', display_name: 'Kit', full_name: 'Kit', role: 'user', is_admin: false, family_role: 'child' };

const DIRECTORY = [
  { username: 'pat', display_name: 'Pat', nextcloud_user: null, avatar: null, family_role: 'father' },
  { username: 'kit', display_name: 'Kit Longname-Example', nextcloud_user: null, avatar: null, family_role: 'child' },
];


async function mockApi(page: Page, user: typeof ADMIN | typeof MEMBER) {
  const asked: string[] = [];
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, user);
  // The admin shell asks for many things; everything not about this page answers empty.
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route: Route) => {
    const p = new URL(route.request().url()).pathname;
    asked.push(p);
    if (p === '/api/users/me') return route.fulfill({ json: user });
    if (p === '/api/users/family-directory') return route.fulfill({ json: DIRECTORY });
    if (p === '/api/profile/admin/kit') return route.fulfill({ json: STATS });
    if (p === '/api/profile/admin/pat') return route.fulfill({ json: { ...STATS, username: 'pat', person: { username: 'pat', display_name: 'Pat' }, flags: [] } });
    if (p === '/api/deploy-status') return route.fulfill({ status: 404, body: '' });
    if (p === '/api/integrations/status') return route.fulfill({ json: { homehub: { enabled: true }, home_assistant: { enabled: true } } });
    if (/\/api\/telemetry\//.test(p)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    if (/\/api\/(config|calendar\/settings)\b/.test(p)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    return route.fulfill({ json: [] });
  });
  return asked;
}

test.describe('Admin > People', () => {
  test('one person, with what needs a look first', async ({ page }, info) => {
    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await mockApi(page, ADMIN);
    await page.goto('/admin/people/kit');
    const view = page.getByTestId('admin-person-stats');
    await expect(view).toBeVisible();
    await expect(page.getByTestId('admin-flags')).toContainText('streak has stopped');
    await expect(page.getByTestId('admin-voice')).toContainText('Did not go through');
    await expect(page.getByTestId('admin-voice')).toContainText('set_oven_temperature_on_the_kitchen_range');
    await expect(page.getByTestId('admin-devices')).toContainText('app 1.9.0');
    await expect(page.getByTestId('admin-collector-problems')).toContainText('Permission off: read sms');
    await expect(page.getByTestId('admin-gaps')).toContainText('set_oven');
    await expect(page.getByTestId('admin-assistant')).toContainText('counted, not read');
    await expect(page.getByTestId('admin-logs-error')).toContainText('not answering');
    await expect(page.getByTestId('admin-person-profile').getByTestId('profile-card-garden')).toBeVisible();

    await expectNoHorizontalOverflow(page);
    await expectTapTargets(page.getByTestId('admin-people-strip'));
    await expectTapTargets(view);
    expect(await controlsOffScreen(page)).toEqual([]);
    const axe = await new AxeBuilder({ page }).include('[data-testid="admin-people"]').analyze();
    expect(axe.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical').map((v) => v.id)).toEqual([]);
    await snap(page, info, 'admin-people');

    // Choosing another person from the strip.
    await page.getByTestId('admin-person-pat').click();
    await expect(page).toHaveURL(/\/admin\/people\/pat$/);
    await expect(page.getByTestId('admin-flags-none')).toContainText('Nothing stands out for Pat');
    expect(errors).toEqual([]);
  });

  test('a member is refused and never asks for the stats', async ({ page }) => {
    const asked = await mockApi(page, MEMBER);
    await page.goto('/admin/people/kit');
    await expect(page.getByTestId('admin-person-stats')).toHaveCount(0);
    expect(asked.filter((p) => p.startsWith('/api/profile/admin'))).toEqual([]);
  });
});
