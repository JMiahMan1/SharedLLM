import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';

// The person card on a phone: tapping a member in the family sheet raises the
// sheet and shows who they are, where they are headed, and whether a
// "tell me when" watch is waiting. Back closes the card first and leaves the
// sheet raised on the family list.
test('the phone person card shows a member and a watch can be set and undone', async ({ page }, info) => {
  test.skip((info.project.use.viewport?.width ?? 1000) > 500, 'phone layout only');
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await page.goto('/wander');

  await page.getByTestId('member-row-jordan').click();

  const sheet = page.getByTestId('wander-sheet');
  await expect(sheet).toHaveAttribute('data-snap', 'half');

  const card = page.getByTestId('person-card');
  await expect(card).toBeVisible();
  // The mocked heading for jordan is a trip to Home.
  await expect(page.getByTestId('person-heading')).toBeVisible();
  // Today's mocked stops render, newest first.
  await expect(page.getByTestId('person-today')).toContainText('Left Home');
  await page.screenshot({ path: '../../.tmp/wander-person-card-mobile.png' });

  // Setting "Gets home" tells the geo service to watch for the arrival;
  // tapping the chip again unsets it.
  const getsHome = page.getByTestId('watch-chip-gets-home');
  await expect(getsHome).toHaveAttribute('aria-pressed', 'false');
  await getsHome.click();
  await expect(getsHome).toHaveAttribute('aria-pressed', 'true');
  await getsHome.click();
  await expect(getsHome).toHaveAttribute('aria-pressed', 'false');
  await getsHome.click();
  await expect(getsHome).toHaveAttribute('aria-pressed', 'true');

  // Back closes the card, not Wander, and returns to the family list.
  await page.goBack();
  await expect(page.getByTestId('person-card')).toHaveCount(0);
  await expect(page.getByTestId('wander-sheet-family')).toBeVisible();
  await expect(sheet).toHaveAttribute('data-snap', 'half');

  // The card's own Close button returns to the same family list.
  await page.getByTestId('member-row-jordan').click();
  await page.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(page.getByTestId('person-card')).toHaveCount(0);
  await expect(page.getByTestId('wander-sheet-family')).toBeVisible();
});

test('a person notification opens the phone card at half height', async ({ page }, info) => {
  test.skip((info.project.use.viewport?.width ?? 1000) > 500, 'phone layout only');
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page);
  await page.goto('/wander?person=jordan');

  await expect(page.getByTestId('person-card')).toBeVisible();
  await expect(page.getByTestId('person-card-name')).toHaveText('Jordan');
  await expect(page.getByTestId('wander-sheet')).toHaveAttribute('data-snap', 'half');
});
