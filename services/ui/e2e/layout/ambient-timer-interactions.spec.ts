import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockDashboard } from '../fixtures/dashboardMocks';
import { quietHotReload, screenFindings, settle } from '../fixtures/pageAudit';

test.describe('ambient timer widget interactions', () => {
  test('creates, pauses, resumes, resets, configures options, and deletes timers without errors or overflow', async ({ page }, info) => {
    await quietHotReload(page);
    await mockHome(page, 'admin');
    await mockHealth(page);
    await mockBible(page);
    await mockDashboard(page);

    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (m) => {
      if (m.type() === 'error' && /React UI error|Uncaught|TypeError|ReferenceError/.test(m.text())) {
        errors.push(m.text().slice(0, 300));
      }
    });

    await page.goto('/');
    const timerWidget = page.locator('[data-widget="ambient_timer"]');
    await expect(timerWidget).toBeVisible({ timeout: 15_000 });
    await expect(timerWidget.getByText('Pasta', { exact: true })).toBeVisible();

    // Create a new timer via the quick form
    await timerWidget.getByLabel('Timer name').fill('Steep tea');
    await timerWidget.getByLabel('Timer duration in seconds').fill('120');
    await timerWidget.getByLabel('Add timer').click();
    await expect(timerWidget.getByText('Steep tea').first()).toBeVisible();

    // Pause, then resume, then reset, then delete the new timer
    const pauseBtn = timerWidget.getByRole('button', { name: 'Pause' }).first();
    await pauseBtn.click();
    await expect(timerWidget.getByText('Paused').first()).toBeVisible();

    await timerWidget.getByRole('button', { name: 'Resume' }).first().click();
    await timerWidget.getByRole('button', { name: 'Reset' }).first().click();

    // Open options and switch between Timer / Alarm / Reminder
    await timerWidget.getByRole('button', { name: 'Timer & alarm options' }).click();
    await expect(timerWidget.getByText('Emoji & Sound')).toBeVisible();

    await timerWidget.getByRole('button', { name: /^alarm$/i }).click();
    await expect(timerWidget.getByLabel('Alarm time')).toBeVisible();

    await timerWidget.getByRole('button', { name: /^reminder$/i }).click();
    await expect(timerWidget.getByLabel('Recurrence')).toBeVisible();

    await timerWidget.getByRole('button', { name: 'Egg Timer', exact: true }).click();

    // Delete the created timer
    await timerWidget.getByRole('button', { name: 'Delete Steep tea' }).click();
    await expect(timerWidget.getByText('Steep tea')).toHaveCount(0);

    await settle(page);
    const findings = await screenFindings(page, timerWidget, info);
    expect(findings, `Layout findings: ${findings.join('; ')}`).toEqual([]);
    expect(errors, `Browser errors: ${errors.join('; ')}`).toEqual([]);
  });
});
