import { test, expect as baseExpect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

/**
 * A workspace message while the AI is busy: the page says why it waits, keeps
 * its place when it is opened again, and a failed answer has "Try again".
 */

const expect = baseExpect.configure({ timeout: 15_000 });

const WORKSPACE = {
  id: 'demo-ws', display_name: 'Demo', local_path: 'demo-ws', scope: 'user', sync_mode: 'local_git_authoritative',
  capabilities: ['read', 'write'], resolved_path: '/workspaces/demo-ws', available: true,
};
const QUESTION = 'Prepare the discussion guide for Romans 8 with three questions for teenagers and a closing prayer.';
const FAILED = 'The AI model has trouble right now. Please try again in a moment. (error id 8f26c8c5)';

test('a busy AI is a wait with a reason, and a failure can be tried again', async ({ page }, info) => {
  const summary = { id: 'c1', workspace_id: 'demo-ws', title: 'Romans 8 discussion guide', created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z', message_count: 1 };
  const messages: unknown[] = [{ id: 1, role: 'user', parts: [{ type: 'text', text: QUESTION }], meta: { mode: 'single_task' } }];
  let running: unknown = { seconds: 75, waiting: { reason: 'picture', seconds: 75 } };
  const asked: Array<Record<string, unknown>> = [];

  await mockHome(page, 'admin');
  await page.route('**/api/workspaces', (route) => route.fulfill({ json: { status: 'SUCCESS', workspaces: [WORKSPACE] } }));
  await page.route('**/api/workspaces/sessions', (route) => route.fulfill({ json: { sessions: {} } }));
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/ai/capabilities', (route) => route.fulfill({ json: {} }));
  await page.route('**/api/workspaces/files/list', (route) => route.fulfill({ json: { status: 'SUCCESS', entries: [] } }));
  await page.route('**/api/workspaces/demo-ws/raven/missions', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/workspaces/demo-ws/integrations', (route) => route.fulfill({ json: {
    workspace_id: 'demo-ws',
    alpaca: { status: 'online', proxy_url: '', loaded_models: [], models: [] },
    curator: { status: 'online', configured: false, privacy: 'private', enabled_for_workspace: false, auth_broker_ready: false, jobs: [], workspace_jobs: [] },
    services: [],
  } }));
  await page.route('**/api/workspaces/demo-ws/chats', (route) => route.fulfill({ json: { chats: [summary] } }));
  await page.route('**/api/workspaces/demo-ws/chats/c1', (route) => route.fulfill({ json: { ...summary, messages, running } }));
  await page.route('**/api/workspaces/demo-ws/chats/c1/turn', async (route) => {
    asked.push(route.request().postDataJSON() as Record<string, unknown>);
    const message = { id: 3, role: 'assistant', parts: [{ type: 'text', text: 'Here is the guide.' }], meta: { status: 'done' } };
    messages.push(message);
    await route.fulfill({ contentType: 'application/x-ndjson', body: `${JSON.stringify({ type: 'done', message })}\n` });
  });

  await page.goto('/workspaces?select=demo-ws');
  const tab = page.getByRole('tab', { name: 'Chat', exact: true });
  const button = page.getByTitle('Chat', { exact: true }).first();
  await expect.poll(async () => (await tab.isVisible()) || (await button.isVisible())).toBe(true);
  await ((await tab.isVisible()) ? tab : button).click();
  await page.getByText('Romans 8 discussion guide').first().click();

  const notice = page.getByTestId('chat-waiting');
  await expect(notice).toContainText('Waiting for a picture to finish');
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'workspace-chat-waiting');

  // The ways to ask say their whole name, also with larger text. A phone has a list of them instead.
  const modes = page.getByRole('group', { name: 'Harness mode' }).getByRole('button');
  if (page.viewportSize()!.width >= 768) expect(await modes.count()).toBeGreaterThan(3);
  for (const size of ['', '130%']) {
    await page.evaluate((value) => { document.documentElement.style.fontSize = value; }, size);
    const cut = await modes.evaluateAll((buttons) => buttons.flatMap((button) => {
      const box = button.getBoundingClientRect();
      return [button, ...button.querySelectorAll('span')].some((el) => {
        const own = el.getBoundingClientRect();
        return own.width > 0 && (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== 'inline'
          || own.right > box.right + 1 || own.left < box.left - 1);
      }) || box.right > innerWidth ? [button.textContent] : [];
    }));
    expect(cut, `cut names at ${size || 'normal'} text`).toEqual([]);
  }
  await snap(page, info, 'workspace-chat-modes-large-text');
  await page.evaluate(() => { document.documentElement.style.fontSize = ''; });

  messages.push({ id: 2, role: 'assistant', parts: [{ type: 'error', text: FAILED }], meta: { status: 'error' } });
  running = null;
  const again = page.getByRole('button', { name: 'Try again' });
  await expect(again).toBeVisible();
  await expect(notice).toHaveCount(0);
  expect((await again.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'workspace-chat-try-again');

  await again.click();
  await expect(page.getByText('Here is the guide.')).toBeVisible();
  await expect(page.getByText('8f26c8c5')).toHaveCount(0);
  expect(asked).toEqual([expect.objectContaining({ message: QUESTION, mode: 'single_task', retry: true })]);
});
