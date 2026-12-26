import { expect, test } from '@playwright/test';
import { mockHome } from './fixtures/homeMocks';
import { mockFamilyPages } from './fixtures/familyPagesMocks';
import { settle } from './fixtures/pageAudit';

test('the family scores read well, and a guest gets a name', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  await page.goto('/family?tab=games');
  await page.addStyleTag({ content: 'html { font-size: 130% !important; }' });
  await settle(page);

  const card = page.getByTestId('arcade-scores');
  await card.scrollIntoViewIfNeeded();
  await expect(card.getByTestId('arcade-scores-person')).toHaveCount(3);
  await expect(card.getByText('A draw')).toBeVisible();
  await card.evaluate((el) => { el.scrollIntoView({ behavior: 'instant' }); window.scrollBy({ top: -260, behavior: 'instant' }); });
  await page.screenshot({ path: info.outputPath('top.png') });
  await card.getByRole('button', { name: 'Show all 4 matches' }).click();
  await expect(card.getByTestId('arcade-match')).toHaveCount(4);

  const wide = await card.evaluate((el) => [...el.querySelectorAll('*')].filter((n) => n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).overflowX !== 'visible').length);
  expect(wide).toBe(0);
  for (const box of await card.getByRole('button').all()) expect((await box.boundingBox())!.height).toBeGreaterThanOrEqual(44);

  await card.getByRole('button', { name: 'Change Jo' }).click();
  const sheet = page.getByTestId('arcade-person-sheet');
  await expect(sheet.getByLabel('Name', { exact: true })).toHaveValue('Jo');
  await page.screenshot({ path: info.outputPath('sheet.png') });
  const sent = page.waitForRequest((r) => r.url().endsWith('/api/arcade/people/4') && r.method() === 'POST');
  await sheet.getByRole('button', { name: 'Family', exact: true }).click();
  await sheet.getByRole('button', { name: 'Save' }).click();
  expect((await sent).postDataJSON()).toEqual({ kind: 'family' });
  await expect(sheet).toBeHidden();
});
