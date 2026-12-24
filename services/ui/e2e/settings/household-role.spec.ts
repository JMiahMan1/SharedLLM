/**
 * The household account and tasks in the role system (docs/ROLES.md), hermetic: every call is mocked.
 *
 * Admin > Users & Devices shows the account speakers act as when they recognise nobody: it can be edited,
 * not signed in to, made an admin or deleted. Admin > Roles says what Jarvis may do for whom; the Household
 * role can lose tasks and never gain the ones that delete or change things.
 */
import { expect as baseExpect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { HOUSEHOLD_USER, mockSettingsPages } from '../fixtures/settingsPagesMocks';
import { quietHotReload, settle } from '../fixtures/pageAudit';
import { expectFits, expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

const expect = baseExpect.configure({ timeout: 15_000 });

async function open(page: Page) {
  const saved: Record<string, unknown>[] = [];
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockSettingsPages(page);
  await page.route((url) => url.pathname === '/api/users', async (route) => {
    const all = new URL(route.request().url()).searchParams.get('include_test_accounts') === 'true';
    const people = [{ id: 1, username: 'parent', full_name: 'Parent', role: 'admin', is_admin: true, has_password: true, role_ids: [] },
      { id: 3, username: 'robin', full_name: 'Robin', role: 'user', is_admin: false, has_password: true, role_ids: [2] }];
    await route.fulfill({ json: all ? [...people, HOUSEHOLD_USER] : people });
  });
  await page.route('**/api/users/household', async (route) => {
    saved.push(route.request().postDataJSON());
    await route.fulfill({ json: HOUSEHOLD_USER });
  });
  await page.route('**/api/users/roles/3', async (route) => {
    saved.push(route.request().postDataJSON());
    await route.fulfill({ json: { id: 3, builtin: true, builtin_key: 'household', members: ['household'], ...route.request().postDataJSON() } });
  });
  await page.goto('/admin/users');
  return saved;
}

test('the household account is listed, holds shared logins and cannot become a person', async ({ page }, info) => {
  const saved = await open(page);
  const edit = page.getByRole('button', { name: 'Edit household', exact: true });
  await edit.scrollIntoViewIfNeeded();
  await expect(page.getByTestId('household-badge')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change password for household' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Delete household' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Delete robin' })).toHaveCount(1);
  await snap(page, info, 'household-account-listed');

  await edit.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Speakers and wall displays act as this account')).toBeVisible();
  await expect(dialog.getByText('Grant admin privileges')).toHaveCount(0);
  await expect(dialog.getByRole('group', { name: 'Nextcloud' })).toHaveCount(1);
  await expect(dialog.getByRole('group', { name: 'GitHub' })).toHaveCount(0);
  await settle(page);
  await expectFits(page, dialog);
  await snap(page, info, 'household-account-edit');
  await dialog.getByRole('button', { name: /Save User/ }).click();
  await expect.poll(() => saved.length).toBe(1);
  expect(saved[0]).toMatchObject({ is_admin: false, account_scope: 'family' });
});

test('the Household role loses tasks and never gains the ones that change things', async ({ page }, info) => {
  const saved = await open(page);
  const panel = page.getByTestId('roles-panel');
  await panel.getByRole('button', { name: /^Household/ }).click();
  const change = panel.getByLabel(/^Delete or rewrite lists/);
  await change.scrollIntoViewIfNeeded();
  await expect(change).toBeDisabled();
  await expect(panel.getByLabel(/^Change the system/)).toBeDisabled();
  await expect(panel.getByText('People with this role')).toHaveCount(0);
  await settle(page);
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'household-role-edit');
  await panel.getByLabel(/^Set, pause and stop timers/).uncheck();
  await panel.getByRole('button', { name: 'Save role' }).click();
  await expect.poll(() => saved[0]?.permissions).toEqual(['tasks.look_up']);
});
