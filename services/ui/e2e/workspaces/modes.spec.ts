import { expect, test, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

const SPACE = {
  id: 'songs', display_name: 'Songs for the long way home', local_path: 'songs', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/songs', available: true,
};

async function start(page: Page, files: string[], mode: string | null = null) {
  const saved = { mode, refuse: false };
  await mockHome(page, 'member');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [{ ...SPACE, mode: saved.mode }] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({
    json: { status: 'SUCCESS', entries: files.map((path) => ({ name: path, path, type: 'file', size: 128 })) },
  }));
  await page.route('**/api/workspaces/files/read', (route) => route.fulfill({ json: { status: 'SUCCESS', content: 'milk' } }));
  await page.route('**/api/workspaces/songs/integrations', (route) => route.fulfill({ json: { workspace_id: 'songs', alpaca: {}, curator: {}, services: [] } }));
  await page.route('**/api/workspaces/songs/mode', (route) => {
    if (saved.refuse) return route.fulfill({ status: 403, json: { detail: 'This workspace can only be read.' } });
    saved.mode = (route.request().postDataJSON() as { mode: string }).mode;
    return route.fulfill({ json: { status: 'SUCCESS', mode: saved.mode } });
  });
  await page.route('**/api/studio/music/list', (route) => route.fulfill({ json: { songs: [], sheets: [], making: [] } }));
  await page.goto('/workspaces?select=songs');
  await expect(page.getByTestId('workspace-ide')).toBeVisible({ timeout: 20_000 });
  return saved;
}

const chip = (page: Page) => page.getByRole('button', { name: /^Mode: / });
async function choose(page: Page, label: string) {
  await chip(page).click();
  await page.getByRole('radio', { name: label }).click();
  await expect(page.getByRole('radiogroup')).toHaveCount(0);
}

test('a workspace full of songs opens with the music studio at hand', async ({ page }, info) => {
  await start(page, ['home.mp3', 'home.wav', 'words.txt']);
  await expect(chip(page)).toHaveAccessibleName('Mode: Music. Change it');
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'mode-music');
  const more = page.getByRole('button', { name: 'More in this workspace' });
  if (await more.isVisible()) await more.click();
  await page.getByRole('button', { name: 'Music studio' }).locator('visible=true').first().click();
  await expect(page.getByRole('dialog', { name: /music/i })).toBeVisible();
});

test('changing the mode keeps the open file and its unsaved words, and is remembered', async ({ page }, info) => {
  const saved = await start(page, ['words.txt', 'plan.docx']);
  await expect(chip(page)).toHaveAccessibleName('Mode: Writing. Change it');
  const width = page.viewportSize()!.width;
  if (width < 768) await page.getByRole('tab', { name: 'Files' }).click();
  else if (width < 1180) await page.getByTitle('Explorer').click();
  await page.getByText('words.txt').locator('visible=true').first().click();
  const text = page.locator('.cm-content');
  await expect(text).toContainText('milk');
  await text.click();
  await page.keyboard.type('bread ');

  await chip(page).click();
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'mode-window');
  await page.getByRole('radio', { name: 'Pictures' }).click();
  await expect(chip(page)).toHaveAccessibleName('Mode: Pictures. Change it');
  await expect.poll(() => saved.mode).toBe('pictures');
  await expect(text).toContainText('bread');
  expect(page.url()).toContain('/workspaces');

  await page.getByRole('button', { name: 'Make a picture' }).locator('visible=true').first().click();
  const tools = page.getByTestId('workspace-studio');
  await expect(tools.getByText(/^\s*(Pictures|Slides|Games)\s*$/).first()).toHaveText(/Pictures/);
  await snap(page, info, 'mode-pictures');
  await choose(page, 'Everything');
  await expect.poll(() => saved.mode).toBe('everything');
  await page.goto('/workspaces?select=songs');
  // Chosen on purpose: not suggested away again.
  await expect(chip(page)).toHaveAccessibleName('Mode: Everything. Change it');
});

test('a mode that cannot be saved goes back and says so', async ({ page }) => {
  const saved = await start(page, ['words.txt'], 'code');
  saved.refuse = true;
  await choose(page, 'Games');
  await expect(page.getByText(/The mode could not be saved/)).toBeVisible();
  await expect(chip(page)).toHaveAccessibleName('Mode: Code. Change it');
});

test('Git stays one tap away on a phone when the mode takes its place', async ({ page }, info) => {
  test.skip(page.viewportSize()!.width >= 768, 'phones only');
  await start(page, ['a.md'], 'slides');
  await expect(page.getByRole('tab', { name: 'Git' })).toHaveCount(0);
  await page.getByRole('button', { name: 'More in this workspace' }).click();
  await snap(page, info, 'mode-more');
  await page.getByRole('button', { name: /^Git/ }).click();
  await expect(page.getByTestId('ws-more-sheet')).toHaveCount(0);
  await page.getByRole('tab', { name: 'Chat' }).click();
  await expect(page.getByRole('button', { name: 'Summarise the slides here' })).toBeVisible();
  await snap(page, info, 'mode-chat');
});
