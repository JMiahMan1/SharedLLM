import { expect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { fakeAndroid } from '../fixtures/fakeAndroid';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';

async function phone(page: Page, photoBackup?: Record<string, unknown>) {
  await mockHome(page, 'member');
  await mockFamilyPages(page);
  await fakeAndroid(page, { photoBackup });
}

/** What was asked of the phone, without the questions that change nothing. */
const calls = (page: Page) => page.evaluate(() => (window as unknown as { __nativeCalls: { plugin: string; method: string; options: unknown }[] }).__nativeCalls
  .filter((one) => one.plugin === 'PhotoBackup' && !['getState', 'listAlbums'].includes(one.method)).map((one) => [one.method, one.options]));

async function snap(page: Page, name: string) {
  if (process.env.SNAP_DIR) await page.getByTestId('photo-backup-panel').screenshot({ path: `${process.env.SNAP_DIR}/${name}-${page.viewportSize()?.width}.png` });
}

test('asks what to save first, then shows how far it is, and every choice reaches the phone', async ({ page }) => {
  await phone(page, {});
  await page.goto('/settings#photo-backup');
  const card = page.getByTestId('photo-backup-panel');
  await expect(card).toBeInViewport();
  await card.getByTestId('photo-backup-toggle').click();
  expect(await calls(page)).toEqual([]);
  await expect(card.getByRole('button', { name: 'Only new photos' })).toBeInViewport({ ratio: 1 });
  await snap(page, 'backup-first');
  await card.getByRole('button', { name: 'Only new photos' }).click();
  await expect(card.getByTestId('photo-backup-status')).toContainText('1,284 files to go');
  await card.getByText('Albums: 1 chosen').click();
  await card.getByRole('switch', { name: 'Screenshots' }).click();
  await expect(card.getByText('Albums: 2 chosen')).toBeVisible();
  await snap(page, 'backup-on');
  await card.getByRole('switch', { name: 'Only on Wi-Fi' }).click();
  await card.getByRole('button', { name: 'Pause for a day' }).click();
  await expect(card.getByTestId('photo-backup-status')).toContainText('Paused until tomorrow');
  await card.getByRole('button', { name: 'Go on' }).click();
  await card.getByTestId('photo-backup-toggle').click();
  await expect(card.getByTestId('photo-backup-status')).toHaveCount(0);
  expect(await calls(page)).toEqual([
    ['switchOn', { olderToo: false }], ['choose', { albums: ['Camera', 'Screenshots'] }], ['choose', { wifiOnly: false }],
    ['pause', { hours: 24 }], ['pause', { hours: 0 }], ['switchOff', undefined],
  ]);
  const wide = await card.evaluate((node) => [node, ...node.querySelectorAll('*')].filter((one) => one.scrollWidth > one.clientWidth + 1 && getComputedStyle(one).overflowX !== 'visible').length);
  expect(wide).toBe(0);
});

test('phone small viewport: #photo-backup panel stays in view after panels settle', async ({ page }, testInfo) => {
  // Only run on hermetic-small-phone
  if (!testInfo.project.name.includes('hermetic-small-phone')) {
    test.skip();
  }
  await phone(page, {});
  await page.goto('/settings#photo-backup');
  const card = page.getByTestId('photo-backup-panel');
  await expect(card).toBeInViewport();
  // Scroll the page down so the panel is pushed out of view.
  await page.evaluate(() => {
    const main = document.querySelector('main');
    if (main) { main.scrollTop = main.scrollHeight; }
  });
  // Wait for panels above to load and settle; ResizeObserver should
  // re-scroll the panel back into view as their layout changes.
  await page.waitForTimeout(2000);
  // Verify the panel is back in viewport after panels settle.
  await expect(card).toBeInViewport();
});

test('says plainly when something keeps it from going on', async ({ page }) => {
  await phone(page, { enabled: true, waiting: '', problem: 'no_account', left: 12, saved: 0, refused: 2, albums: ['Camera'], onlySelected: true });
  await page.goto('/settings#photo-backup');
  const card = page.getByTestId('photo-backup-panel');
  await expect(card.getByTestId('photo-backup-status')).toContainText('Your Nextcloud account is not connected');
  await expect(card.getByTestId('photo-backup-status')).toContainText('2 files could not be taken');
  await snap(page, 'backup-trouble');
  await card.getByRole('button', { name: 'Allow all photos' }).click();
  await expect.poll(() => calls(page)).toEqual([['switchOn', {}]]);
});

test('an app from before the backup does not offer it', async ({ page }) => {
  await phone(page);
  await page.goto('/settings');
  await expect(page.getByTestId('location-pause-panel').or(page.getByTestId('room-detection-panel')).first()).toBeVisible();
  await expect(page.getByTestId('photo-backup-panel')).toHaveCount(0);
});
