/** Where the family chat lives and the copying of the old chats: hermetic, checked at every size. */
import { expect, test, type Page } from '@playwright/test';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockSettingsPages } from '../fixtures/settingsPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

const PARENT = { id: 1, username: 'admin', display_name: 'Test Admin', full_name: 'Test Admin', role: 'admin', is_admin: true };

async function open(page: Page) {
  let backend = 'talk';
  const copies: string[] = [];
  await mockHealth(page);
  await mockBible(page);
  await mockSettingsPages(page);
  await page.addInitScript((p) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(p));
  }, PARENT);
  await page.route((u) => u.pathname === '/api/users/me', (route) => route.fulfill({ json: PARENT }));
  await page.route((u) => u.pathname === '/api/settings',
    (route) => route.fulfill({ json: [{ id: 1, key: 'family_chat_backend', value: backend }] }));
  await page.route((u) => u.pathname === '/api/settings/family_chat_backend', (route) => {
    backend = route.request().postDataJSON().value;
    return route.fulfill({ json: { id: 1, key: 'family_chat_backend', value: backend } });
  });
  await page.route((u) => u.pathname.startsWith('/api/chat/import/talk'), (route) => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({ dry_run: false });
      copies.push(new URL(route.request().url()).pathname);
    }
    return route.fulfill({ json: copies.length
      ? { running: false, started_at: 1, rooms_found: 0, messages: 37, files: 35, skipped: { 'the file is no longer in Nextcloud': 2 }, error: '' }
      : { running: false } });
  });
  await page.goto('/identity');
  const card = page.getByTestId('family-chat-service');
  await card.scrollIntoViewIfNeeded();
  return { card, copies, backend: () => backend };
}

test('a parent copies the old files, then switches after being asked', async ({ page }, info) => {
  const { card, copies, backend } = await open(page);
  await expect(card.getByRole('radio', { name: /Nextcloud Talk/ })).toHaveAttribute('aria-checked', 'true');

  await card.getByRole('button', { name: 'Copy files' }).click();
  await expect(card.getByRole('status')).toContainText('37 messages looked at, 35 files');
  await expect(card.getByText('Left out: 2 (the file is no longer in Nextcloud)')).toBeVisible();
  expect(copies).toEqual(['/api/chat/import/talk/files']);

  await card.getByRole('radio', { name: /Our own chat/ }).click();
  expect(backend()).toBe('talk');
  await snap(page, info, 'family-chat-service');
  await expectNoHorizontalOverflow(page);
  // Nothing in the card is cut or smaller than 12px (other cards of this page are not its business).
  expect(await card.evaluate((root) => [...root.querySelectorAll<HTMLElement>('*')]
    .filter((el) => !el.closest('svg') && (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== 'inline'
      || parseFloat(getComputedStyle(el).fontSize) < 12))
    .map((el) => el.textContent))).toEqual([]);
  await card.getByRole('button', { name: 'Switch for everybody' }).click();
  await expect(card.getByRole('radio', { name: /Our own chat/ })).toHaveAttribute('aria-checked', 'true');
  expect(backend()).toBe('own');
});

test('changing your mind switches nothing', async ({ page }) => {
  const { card, backend } = await open(page);
  await card.getByRole('radio', { name: /Our own chat/ }).click();
  await card.getByRole('button', { name: 'Cancel' }).click();
  await expect(card.getByRole('button', { name: 'Switch for everybody' })).toHaveCount(0);
  expect(backend()).toBe('talk');
});
