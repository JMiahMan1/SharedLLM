import { test, expect as baseExpect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { enlargeText, findCutText, findCollisions } from '../fixtures/cutText';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 20_000 });

/**
 * The frame around every page (header, bottom bar, notices, profile menu) stays
 * readable at 100% and 130% text with long made-up names. No finding is filtered:
 * the page is repaired, not the test.
 */

const LONG_NAME = 'Alexandria-Catherine-Montgomery-Longfellow';
const NOTICE = {
  id: 'n-long-1',
  kind: 'home',
  title: 'A very long reminder title for someone with a long name to read clearly',
  body: 'This is a long notice message body that should wrap and stay readable on a small screen without being cut off or covered.',
  created_at: new Date().toISOString(),
  read: false,
  data: {},
  actions: [
    { label: 'Open the long details page', type: 'view', url: '/settings' },
    { label: 'Mark this as done now', type: 'callback', callback: 'home_notification_action', params: { action: 'CONFIRM_long' } },
  ],
};

test('frame labels stay readable at 100% and 130% text', async ({ page }, info) => {
  test.setTimeout(90_000);

  await mockHome(page, 'admin');
  await mockHealth(page);
  // Long display name so the profile menu is exercised with real-looking length.
  await page.route('**/api/users/me', (route) =>
    route.fulfill({
      json: {
        username: LONG_NAME,
        full_name: LONG_NAME,
        is_admin: true,
      },
    }),
  );
  // A notice with long content and actions, so the bell panel renders real text.
  await page.route('**/api/telemetry/notifications*', (route) =>
    route.fulfill({ json: { notifications: [NOTICE] } }),
  );
  // Keep the integrations/hubs call quiet and deterministic.
  await page.route('**/api/integrations/status', (route) =>
    route.fulfill({ json: { homehub: false, homeAssistant: false } }),
  );
  await page.route('**/api/system/updates*', (route) => route.fulfill({ json: { updates: [] } }));
  await page.route('**/api/push/vapid-public-key', (route) => route.fulfill({ json: { publicKey: '' } }));

  const pageErrors: string[] = [];
  page.on('pageerror', (e) => pageErrors.push(e.message));

  const findings: string[] = [];
  const check = async (where: string, scope?: string) => {
    const name = await page.getByTestId('header-account').evaluate((e) => {
      const own = e.getBoundingClientRect();
      const bar = e.closest('header')!.getBoundingClientRect();
      return own.width === 0 || (own.top >= bar.top && own.bottom <= bar.bottom);
    });
    if (!name) findings.push(`${where}: the name runs out of the header`);
    await settle(page);
    const cut = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)];
    for (const f of cut) findings.push(`${where}: ${f}`);
    await shot(page, info, where);
  };

  await page.goto('/devices');
  // Wait for the page's own content before measuring.
  await expect(page.getByTestId('page-header')).toBeVisible({ timeout: 15_000 });
  await check('devices-100');

  // Enlarge to 130% (the number matters; without it nothing is enlarged).
  await enlargeText(page, 1.3);
  await check('devices-130');

  // Open the notices bell and measure the panel at 130% (enlarge after opening so new nodes are scaled).
  await page.getByRole('button', { name: /^Notifications/ }).click();
  const noticeCard = page.getByTestId('notification-with-actions');
  await expect(noticeCard).toContainText('long reminder title');
  await enlargeText(page, 1.3);
  await check('notices-open-130', '[data-testid="notifications-panel"]');

  // Close notices, return to 100%, reopen to check at 100% too.
  await page.keyboard.press('Escape');
  await page.goto('/devices');
  await expect(page.getByTestId('page-header')).toBeVisible({ timeout: 15_000 });
  await page.getByRole('button', { name: /^Notifications/ }).click();
  await expect(noticeCard).toContainText('long reminder title');
  await check('notices-open-100', '[data-testid="notifications-panel"]');

  // Profile menu at 100%.
  await page.keyboard.press('Escape');
  const profileButton = page.getByRole('button', { name: 'Account menu' });
  await profileButton.click();
  const profileMenu = page.getByTestId('profile-menu');
  await expect(profileMenu).toBeVisible();
  await expect(profileMenu).toContainText(LONG_NAME);
  await check('profile-menu-100', '[data-testid="profile-menu"]');

  // Profile menu at 130% (enlarge after it is open).
  await enlargeText(page, 1.3);
  await check('profile-menu-130', '[data-testid="profile-menu"]');

  // Bottom bar More sheet (present on mobile/tablet layouts).
  const moreButton = page.getByRole('button', { name: 'More pages' });
  if (await moreButton.isVisible().catch(() => false)) {
    // Close profile menu first so it doesn't cover the sheet.
    await page.keyboard.press('Escape');
    await moreButton.click();
    const sheet = page.getByTestId('more-sheet');
    await expect(sheet).toBeVisible();
    await enlargeText(page, 1.3);
    await check('more-sheet-130', '[data-testid="more-sheet"]');

    // Also check the More sheet at 100%.
    await page.goto('/devices');
    await expect(page.getByTestId('page-header')).toBeVisible({ timeout: 15_000 });
    await page.getByRole('button', { name: 'More pages' }).click();
    await expect(page.getByTestId('more-sheet')).toBeVisible();
    await check('more-sheet-100', '[data-testid="more-sheet"]');
  }

  // No cut/covered/tiny/too-small-field findings. The page is repaired, not the test.
  expect(findings, findings.join('\n')).toEqual([]);
  // No page crashes.
  expect(pageErrors, pageErrors.join('\n')).toEqual([]);
});
