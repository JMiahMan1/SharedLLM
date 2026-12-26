import { test, expect as baseExpect, type WebSocketRoute } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

/**
 * A workspace's terminal on every form factor: it opens a socket to the
 * gateway with the user's token, shows the shell's prompt, sends keystrokes
 * and its size, and prints full-screen output where the program put it.
 * Hermetic: the gateway's terminal socket is answered by the test.
 */

const expect = baseExpect.configure({ timeout: 15_000 });

const WORKSPACE = {
  id: 'demo-ws', display_name: 'Demo', local_path: 'demo-ws', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/demo-ws', available: true,
};

test('the workspace terminal connects, echoes and resizes', async ({ page }, info) => {
  const mocks = await mockHome(page, 'admin');
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [WORKSPACE] } }));
  await page.route('**/api/workspaces/sessions', (route) => route.fulfill({ json: { sessions: {} } }));
  // The IDE's chat tab reads these; nothing in them matters to the terminal.
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/ai/capabilities', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: { status: 'SUCCESS', entries: [] } }));
  await page.route('**/api/workspaces/demo-ws/integrations', (route) => route.fulfill({ json: {
    workspace_id: 'demo-ws',
    alpaca: { status: 'online', proxy_url: '', loaded_models: [], models: [] },
    curator: { status: 'online', configured: false, privacy: 'private', enabled_for_workspace: false, auth_broker_ready: false, jobs: [], workspace_jobs: [] },
    services: [],
  } }));

  const typed: string[] = [];
  const resizes: Array<{ width: number; height: number }> = [];
  let socketUrl = '';
  let socket: WebSocketRoute | null = null;
  await page.routeWebSocket(/\/api\/workspaces\/demo-ws\/terminal/, (ws) => {
    socket = ws;
    socketUrl = ws.url();
    ws.send(JSON.stringify({ type: 'stdout', data: 'raven@wsbox:/workspaces/demo-ws$ ' }));
    ws.onMessage((message) => {
      const text = String(message);
      if (text.startsWith('{')) {
        const ctrl = JSON.parse(text) as { type?: string; width: number; height: number };
        if (ctrl.type === 'resize') resizes.push({ width: ctrl.width, height: ctrl.height });
        return;
      }
      typed.push(text);
      if (text === '\r') {
        // What a pty sends back: the command's output, then a fresh prompt.
        ws.send(JSON.stringify({ type: 'stdout', data: '\r\nhello from the sandbox\r\nraven@wsbox:/workspaces/demo-ws$ ' }));
      } else {
        ws.send(JSON.stringify({ type: 'stdout', data: text }));
      }
    });
  });

  await page.goto('/workspaces?select=demo-ws');
  // The activity rail (md and up) is a button titled Terminal; a phone has no
  // rail and switches views with the bottom tabs, which are role=tab. Either
  // way the named control opens the terminal. The rail button comes first in
  // the DOM but is hidden on phones, so wait for the one that is on screen.
  const terminalTab = page.getByRole('tab', { name: 'Terminal', exact: true });
  const terminalButton = page.getByRole('button', { name: 'Terminal', exact: true }).first();
  await expect.poll(async () => (await terminalTab.isVisible()) || (await terminalButton.isVisible())).toBe(true);
  if (await terminalTab.isVisible()) {
    await terminalTab.click();
  } else {
    await terminalButton.click();
  }
  const screen = page.locator('.xterm-rows');
  await expect(screen).toContainText('raven@wsbox:/workspaces/demo-ws$');
  expect(new URL(socketUrl).searchParams.get('token')).toBe('test-key');
  expect(new URL(socketUrl).host).toBe(new URL(page.url()).host);
  await expect.poll(() => resizes.length).toBeGreaterThan(0);
  expect(resizes.at(-1)!.width).toBeGreaterThan(10);
  expect(resizes.at(-1)!.height).toBeGreaterThan(2);

  await page.locator('.xterm').first().click();
  await page.keyboard.type('echo hi');
  await page.keyboard.press('Enter');
  await expect(screen).toContainText('hello from the sandbox');
  expect(typed.join('')).toBe('echo hi\r');

  // A bare line feed from a full-screen program moves down, not back to column 0.
  socket!.send(JSON.stringify({ type: 'stdout', data: '\r\nAB\nCD' }));
  await expect(screen).toContainText('CD');
  const rows = await screen.locator(':scope > div').allTextContents();
  const cdRow = rows.find((r) => r.includes('CD')) ?? '';
  expect(cdRow.indexOf('CD'), 'CD stays under the end of AB').toBe(2);

  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'workspace-terminal');
  expect(errors).toEqual([]);
  expect(mocks.unmocked).toEqual([]);
});

test.describe('with an Android phone keyboard', () => {
  test.use({ userAgent: 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36', hasTouch: true });

  test('what the keyboard corrects is not what the shell gets, and the missing keys are there', async ({ page }, info) => {
    await mockHome(page, 'admin');
    await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [WORKSPACE] } }));
    await page.route('**/api/workspaces/sessions', (route) => route.fulfill({ json: { sessions: {} } }));
    await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: { status: 'SUCCESS', entries: [] } }));
    await page.route('**/api/workspaces/demo-ws/integrations', (route) => route.fulfill({ json: { workspace_id: 'demo-ws', alpaca: {}, curator: {}, services: [] } }));
    let typed = '';
    let sockets = 0;
    let socket: WebSocketRoute | null = null;
    await page.routeWebSocket(/\/api\/workspaces\/demo-ws\/terminal/, (ws) => {
      socket = ws;
      sockets += 1;
      ws.send(JSON.stringify({ type: 'stdout', data: 'raven$ ' }));
      ws.onMessage((message) => {
        const text = String(message);
        if (text.startsWith('{')) return;
        typed += text;
        ws.send(JSON.stringify({ type: 'stdout', data: text.replace('\r', '\r\nraven$ ') }));
      });
    });
    await page.goto('/workspaces?select=demo-ws');
    const tab = page.getByRole('tab', { name: 'Terminal', exact: true });
    const button = page.getByRole('button', { name: 'Terminal', exact: true }).first();
    await expect.poll(async () => (await tab.isVisible()) || (await button.isVisible())).toBe(true);
    await ((await tab.isVisible()) ? tab : button).click();
    const screen = page.locator('.xterm-rows').filter({ visible: true });
    await expect(screen).toContainText('raven$');
    await page.locator('.xterm').filter({ visible: true }).click();

    const keyboard = await page.context().newCDPSession(page);
    const write = async (word: string, corrected: string) => {
      for (let n = 1; n <= word.length; n += 1) {
        await keyboard.send('Input.imeSetComposition', { text: word.slice(0, n), selectionStart: n, selectionEnd: n });
      }
      await keyboard.send('Input.insertText', { text: corrected });
    };
    await write('ls', 'is');
    await keyboard.send('Input.insertText', { text: ' ' });
    await write('cd', 'CD ');
    await write('docker', 'docker');
    await expect.poll(() => typed).toBe('ls cd docker');

    const keys = page.getByRole('toolbar', { name: 'More keys' }).filter({ visible: true });
    await keys.getByRole('button', { name: 'Tab', exact: true }).click();
    await keys.getByRole('button', { name: 'Up', exact: true }).click();
    await keys.getByRole('button', { name: 'Ctrl' }).click();
    await write('c', 'c');
    await expect.poll(() => typed).toBe('ls cd docker\t\x1b[A\x03');
    await expect(keys.getByRole('button', { name: 'Ctrl' })).toHaveAttribute('aria-pressed', 'false');
    await expectNoHorizontalOverflow(page);
    await snap(page, info, 'workspace-terminal-phone');

    await socket!.close({ code: 1011, reason: 'gone' });
    await page.getByRole('button', { name: 'Reconnect' }).filter({ visible: true }).click();
    await expect.poll(() => sockets).toBeGreaterThan(1);
    await expect(page.getByRole('button', { name: 'Reconnect' })).toHaveCount(0);
  });
});
