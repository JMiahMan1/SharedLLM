import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';
import { audit, isPhone } from '../fixtures/screenAudit';

/** The page for the doctor: off until asked for, readable on a phone, and complete on paper. */
test('a person switches the doctor summary on, reads it and can print it', async ({ page }, info) => {
  test.setTimeout(90_000);
  await mockHome(page, 'admin');
  const unknown = await mockHealth(page);
  await mockBible(page);
  await page.goto('/fitness');
  await page.getByTestId('health-tab-health').click();

  const card = page.getByTestId('clinician-summary-card');
  await card.scrollIntoViewIfNeeded();
  await expect(card.getByText('Open summary')).toHaveCount(0);
  await page.getByTestId('clinician-consent').click();
  await page.getByTestId('clinician-cycle').click();
  await expect(page.getByTestId('clinician-cycle')).toHaveAttribute('aria-checked', 'true');
  await enlargeText(page, 1.3);
  const findings = await audit(card, isPhone(page));
  expect(findings.small).toEqual([]);
  expect(findings.clipped).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'clinician-card');

  await card.getByText('Open summary').click();
  const paper = page.frameLocator('[data-testid="clinician-page"]');
  await expect(paper.getByRole('heading', { name: /Health summary for/ })).toBeVisible();
  for (const title of ['Measurements', 'Sleep, last two weeks', 'Daily check-ins', 'Food and water', 'Cycle']) {
    await expect(paper.getByRole('heading', { name: title, exact: true })).toHaveCount(1);
  }
  await expect(paper.getByText(/Left out of this summary: .*fasting/)).toHaveCount(1);
  expect(await paper.locator('html').evaluate((el) => el.scrollWidth - el.clientWidth), 'the page itself never scrolls sideways').toBeLessThanOrEqual(1);
  expect(await page.evaluate(findCutText)).toEqual([]);
  await expect(page.getByRole('button', { name: 'Print' })).toBeVisible();
  await snap(page, info, 'clinician-page');
  expect(unknown).toEqual([]);
});
