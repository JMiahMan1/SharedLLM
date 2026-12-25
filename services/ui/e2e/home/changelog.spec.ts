import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectClearOfBottomBar, expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';
import { audit, isPhone } from '../fixtures/screenAudit';

/** A tap on a deploy's notice lands on that deploy, with its changes already open. */
test('a deploy notice opens its entry on the What\'s new page', async ({ page }, info) => {
  await mockHome(page, 'admin');
  const change = (n: number, title: string, details: string[]) => ({ sha: `abc${n}`, pr: 400 + n, title, details, services: ['ui', 'gateway'], at: '2026-01-02T03:04:05Z' });
  const deploy = (n: number, more = {}) => ({ id: `deploy-abc-${n}`, at: `2026-01-${String(20 - n).padStart(2, '0')}T18:04:05Z`, sha: 'abc', outcome: 'ok', services: ['ui', 'gateway'], reason: '',
    changes: Array.from({ length: 8 }, (_, i) => change(n * 10 + i, i % 2
      ? 'Bible references in workspaces: lists sent as text are understood, and a slow calendar no longer holds everything up'
      : 'A camera that comes back is shown again', [`Before, only the first ten were read (${n}, ${i}).`])), ...more });
  await page.route('**/api/changelog**', (route) => route.fulfill({ json: { more: true, deploys: [
    deploy(1, { outcome: 'failed', changes: [], reason: 'Stopped while updating the server. Timeout waiting for application startup in services/gateway/a_very_long_file_name_without_spaces.py' }),
    deploy(2), deploy(3), deploy(4)] } }));
  await page.goto('/changelog?focus=deploy-abc-4');
  const entry = page.locator('[data-focus-id="deploy-abc-4"]');
  await expect(entry).toBeInViewport();
  await expect(entry.getByTestId('change-details').first()).toBeVisible();
  await expect(page).toHaveURL(/\/changelog$/);
  await enlargeText(page, 1.3);
  const findings = await audit(page.getByTestId('changelog-page'), isPhone(page));
  expect(findings.small).toEqual([]);
  expect(findings.clipped).toEqual([]);
  // Lines under the bottom bar only need scrolling; the page itself keeps room below its last one.
  const bar = await page.locator('nav').evaluateAll((navs) => navs.filter((nav) => getComputedStyle(nav).position === 'fixed' || getComputedStyle(nav.parentElement!).position === 'fixed')
    .flatMap((nav) => [nav, ...nav.querySelectorAll('*')].map((el) => (el.textContent ?? '').trim().slice(0, 30))).filter(Boolean));
  const underTheBar = (line: string) => line.startsWith('covered by <a>') || bar.some((text) => line.startsWith('covered by <') && line.includes(`> "${text}`));
  expect((await page.evaluate(findCutText)).filter((line) => !underTheBar(line))).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await expectClearOfBottomBar(page);
  await snap(page, info, 'changelog-focused');
  await page.getByTestId('changelog-page').getByRole('heading', { level: 1 }).scrollIntoViewIfNeeded();
  await snap(page, info, 'changelog-top');
});
