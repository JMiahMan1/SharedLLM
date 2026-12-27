import { expect, type Page } from '@playwright/test';

/** Admin's sections are a row of tabs, and one choice box on a phone. */
const onPhone = (page: Page) => (page.viewportSize()?.width ?? 1280) < 640;
const tabs = (page: Page) => page.getByRole('tablist', { name: 'Admin sections' });
const choice = (page: Page) => page.getByTestId('admin-section-select');

export async function openAdminSection(page: Page, label: string): Promise<void> {
  if (onPhone(page)) {
    await choice(page).selectOption({ label });
    return;
  }
  const tab = tabs(page).getByRole('tab', { name: label });
  await tab.scrollIntoViewIfNeeded();
  await tab.click();
}

/** Whether the person is offered this section, in the control their screen shows. */
export async function expectAdminSection(page: Page, label: string, offered: boolean): Promise<void> {
  if (onPhone(page)) {
    await expect(choice(page)).toBeVisible();
    await expect(choice(page).locator('option', { hasText: label })).toHaveCount(offered ? 1 : 0);
    return;
  }
  await expect(tabs(page)).toBeVisible();
  await expect(tabs(page).getByRole('tab', { name: label })).toHaveCount(offered ? 1 : 0);
}
