import { expect, test, type Page } from '@playwright/test';
import { enlargeText } from './fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from './fixtures/layoutChecks';
import { mockHome } from './fixtures/homeMocks';

/**
 * Choice boxes must look like choice boxes (docs/PENDING_TASKS.md, first piece):
 * a down arrow at the right edge, in light and dark themes, and long choices
 * never run under it. Checked at every hermetic size with text at 130%.
 */

async function expectChoiceBoxLooksRight(page: Page, label: string, scope?: import('@playwright/test').Locator) {
  const box = (scope ?? page).locator('select:visible').first();
  await expect(box, `${label}: no choice box visible`).toBeVisible();
  await box.scrollIntoViewIfNeeded();
  await box.evaluate((el) => el.scrollIntoView({ block: 'center', inline: 'nearest' }));

  const m = await box.evaluate((el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    const opt = (el as HTMLSelectElement).selectedOptions[0]?.text ?? '';
    return {
      appearance: s.appearance,
      webkitAppearance: s.getPropertyValue('-webkit-appearance'),
      backgroundImage: s.backgroundImage,
      paddingRight: parseFloat(s.paddingRight),
      fontSize: parseFloat(s.fontSize),
      height: r.height,
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
      text: opt,
    };
  });

  // A down arrow at the right edge (the native arrow is replaced with ours).
  expect(m.appearance === 'none' || m.webkitAppearance === 'none', `${label}: native arrow not replaced`).toBe(true);
  expect(m.backgroundImage, `${label}: arrow image missing`).not.toBe('none');
  expect(m.backgroundImage, `${label}: arrow image missing`).toContain('data:image/svg');

  // Long choices never run under the arrow.
  expect(m.paddingRight, `${label}: no room kept for the arrow`).toBeGreaterThanOrEqual(28);
  expect(m.scrollWidth, `${label}: "${m.text}" runs under the arrow`).toBeLessThanOrEqual(m.clientWidth + 2);

  // Readable and tappable at 130% text.
  expect(m.height, `${label}: too short to tap`).toBeGreaterThanOrEqual(44);
  expect(m.fontSize, `${label}: text too small`).toBeGreaterThanOrEqual(16);
}

async function openSettings(page: Page) {
  await mockHome(page, 'member');
  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
  // The weather panel always renders a choice box (units) once it loads.
  const select = page.locator('select:visible').first();
  await expect(select).toBeVisible({ timeout: 15_000 });
}

async function openWorkspacesMusic(page: Page) {
  const SPACE = {
    id: 'song', display_name: 'Coming Home', local_path: 'song', scope: 'user', sync_mode: 'local_git_authoritative',
    capabilities: ['read', 'write'], resolved_path: '/workspaces/song', available: true,
  };
  const SONGS = [
    { kind: 'audio', path: 'assets/coming-home.wav', made_at: '2026-12-25T20:00:00Z', prompt: 'warm acoustic folk ballad', details: { duration_s: 4, bpm: 86, key: 'D major', lyrics: '[Verse 1]\nI took my share and I walked away' } },
    { kind: 'audio', path: 'assets/coming-home-backing-vocals.wav', made_at: '2026-12-25T19:00:00Z', details: { duration_s: 200 } },
  ];
  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [SPACE] } }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: { status: 'SUCCESS', entries: [] } }));
  await page.route('**/api/workspaces/files/raw', (route) => route.fulfill({ body: Buffer.alloc(44), contentType: 'audio/wav' }));
  await page.route('**/api/workspaces/song/integrations', (route) => route.fulfill({ json: { workspace_id: 'song', alpaca: {}, curator: {}, services: [] } }));
  await page.route('**/api/studio/profile**', (route) => route.fulfill({ json: { stack: 'unknown', commands: {} } }));
  await page.route('**/api/studio/assets**', (route) => route.fulfill({ json: { assets: [], updated_at: null } }));
  await page.route('**/api/studio/music/*', (route) => route.fulfill({ json: { songs: SONGS, sheets: [], making: [] } }));
  await page.goto('/workspaces?select=song');
  await expect(page.getByTestId('workspace-ide')).toBeVisible({ timeout: 20_000 });
  const more = page.getByRole('button', { name: 'More in this workspace' });
  if (await more.isVisible()) await more.click();
  await page.getByRole('button', { name: /^Tools/ }).or(page.getByTitle(/^Tools/)).filter({ visible: true }).first().click();
  await page.getByRole('button', { name: /Music studio/ }).click();
  const studio = page.getByTestId('music-studio');
  await expect(studio).toBeVisible();
  await studio.getByRole('button', { name: /^Coming home 0:04/ }).click();
  await studio.getByRole('tab', { name: 'Mix and export' }).click();
  await expect(studio.getByTestId('mix-desk')).toBeVisible();
}

async function openMailcowConnection(page: Page) {
  const ADMIN = { id: 1, username: 'pat', display_name: 'Pat', full_name: 'Pat', role: 'admin', is_admin: true, family_role: 'father' };
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, ADMIN);
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/'), async (route) => {
    const req = route.request();
    const p = new URL(req.url()).pathname;
    if (p === '/api/users/me') return route.fulfill({ json: ADMIN });
    if (p === '/api/mail/mailcow/connection') return route.fulfill({ json: { configured: false, url: '', auth: 'key', admin_user: 'admin', has_secret: false, own_certificate: false } });
    if (p === '/api/deploy-status') return route.fulfill({ status: 404, body: '' });
    if (/\/api\/telemetry\//.test(p)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  });
  await page.goto('/admin/integrations');
  const card = page.getByTestId('mailcow-card');
  await expect(card).toBeVisible({ timeout: 20_000 });
  await card.scrollIntoViewIfNeeded();
  // Open the editor so the "Sign in with" choice box is shown.
  await card.getByRole('button', { name: 'Connect' }).click();
  await expect(card.getByLabel('Sign in with')).toBeVisible();
}

test.describe('Choice boxes look like choice boxes', () => {
  test('Settings choice box keeps its arrow at 130% text', async ({ page }, info) => {
    await openSettings(page);
    await enlargeText(page, 1.3);
    await expectChoiceBoxLooksRight(page, 'Settings', page.locator('main'));
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'select-settings');
  });

  test('Workspaces music choice box keeps its arrow at 130% text', async ({ page }, info) => {
    await openWorkspacesMusic(page);
    await enlargeText(page, 1.3);
    await expectChoiceBoxLooksRight(page, 'Workspaces music', page.getByTestId('mix-desk'));
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'select-workspaces-music');
  });

  test('MailCow connection choice box keeps its arrow at 130% text', async ({ page }, info) => {
    await openMailcowConnection(page);
    await enlargeText(page, 1.3);
    await expectChoiceBoxLooksRight(page, 'MailCow connection', page.getByTestId('mailcow-card'));
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'select-mailcow');
  });
});
