import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

/** What the family has to celebrate next: a tile that opens the list, on any screen. */
test('the family sees what is coming up and can announce it', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  const card = (id: string, name: string, days: number, scenes: unknown[], text: string) => ({
    id, name, kind: 'custom', date: `2026-12-${20 + days}`, days_until: days, source: 'config', announce: { text }, decoration_scenes: scenes });
  const posts: string[] = [];
  await page.route('**/api/celebrations/cards**', (route) => {
    if (route.request().method() === 'POST') {
      posts.push(new URL(route.request().url()).pathname);
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ json: { cards: [
      card('long', 'Grandmother and Grandfather Montgomery\'s fiftieth wedding anniversary', 1, [{ domain: 'scene', service: 'turn_on' }],
        'Happy Anniversary, Grandmother and Grandfather! Wishing you a beautiful day together.'),
      card('season', 'New Year', 8, [], 'Happy New Year! Wishing the whole household a joyful year ahead.'),
    ] } });
  });
  await page.goto('/family');
  const tile = page.getByTestId('family-widget-celebration');
  await tile.scrollIntoViewIfNeeded();
  await expect(tile).toContainText('Tomorrow');
  await snap(page, info, 'celebration-tile');
  await tile.click();
  await expect(page.getByTestId('celebration-list')).toBeVisible();
  await enlargeText(page, 1.3);
  await expectNoHorizontalOverflow(page);
  expect(await page.evaluate(findCutText)).toEqual([]);
  await snap(page, info, 'celebration-list');
  await page.getByRole('button', { name: 'Announce' }).first().click();
  await expect(page.getByText('Say this on the speakers at home?')).toBeVisible();
  expect(posts).toEqual([]);
  await page.getByRole('button', { name: 'Announce' }).last().click();
  await expect.poll(() => posts).toEqual(['/api/celebrations/cards/long/announce']);
});
