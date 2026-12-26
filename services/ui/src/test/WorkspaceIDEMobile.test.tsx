import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest';
import WorkspaceIDE from '../components/workspace/WorkspaceIDE';
import type { Workspace, WorkspaceChatMessage } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

const ideWorkspace: Workspace = {
  id: 'ws-1',
  display_name: 'Test Workspace',
  local_path: '/tmp/ws-1',
  sync_mode: 'git',
  scope: 'isolated',
  capabilities: [],
  auto_pull_enabled: false,
};

const chatMessages: WorkspaceChatMessage[] = [
  { role: 'user', parts: [{ type: 'text', text: 'The tap is dripping.' }] },
  { role: 'assistant', parts: [{ type: 'text', text: 'Faucet fixed.' }] },
];

/** Every folder path the IDE has asked the server for, in order. */
const listedPaths: string[] = [];

const phoneServer = () =>
  server.use(
    http.post('/api/workspaces/files/list', async ({ request }) => {
      const body = (await request.json()) as { relative_path?: string; recursive?: boolean };
      const path = body.relative_path ?? '.';
      // Looking for what the workspace is used for reads deeper; it is not the folder on the screen.
      if (!body.recursive) listedPaths.push(path);
      const entries =
        path === '.'
          ? [
              { name: 'src', path: 'src', is_dir: true, size: 0 },
              { name: 'notes.txt', path: 'notes.txt', is_dir: false, size: 5, mtime: '2026-11-20T10:00:00Z' },
            ]
          : [{ name: 'main.ts', path: 'src/main.ts', is_dir: false, size: 30, mtime: '2026-11-21T10:00:00Z' }];
      return HttpResponse.json({ status: 'SUCCESS', relative_path: path, entries, truncated: false });
    }),
    http.post('/api/workspaces/files/read', () =>
      HttpResponse.json({ status: 'SUCCESS', relative_path: 'notes.txt', content: 'hello' }),
    ),
    http.get('/api/workspaces/:id/raven/missions', () => HttpResponse.json([])),
    http.get('/api/workspaces/:id/chats', () =>
      HttpResponse.json({
        chats: [
          {
            id: 'c1',
            workspace_id: 'ws-1',
            title: 'Roof repair',
            created_at: '',
            updated_at: '',
            message_count: 2,
          },
        ],
      }),
    ),
    http.get('/api/workspaces/:id/chats/:chatId', () =>
      HttpResponse.json({
        id: 'c1',
        workspace_id: 'ws-1',
        title: 'Roof repair',
        created_at: '',
        updated_at: '',
        messages: chatMessages,
      }),
    ),
  );

const realMatchMedia = window.matchMedia;
const realInnerWidth = window.innerWidth;
const realInnerHeight = window.innerHeight;

/**
 * jsdom has no matchMedia, and without one the IDE renders its desktop layout.
 * This answers the phone query so we exercise the 390x844 experience.
 */
function pretendPhone() {
  window.matchMedia = ((query: string) => ({
    matches: query.includes('max-width'),
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

beforeAll(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 });
  Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 });
});

afterAll(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: realInnerWidth });
  Object.defineProperty(window, 'innerHeight', { configurable: true, value: realInnerHeight });
});

afterEach(() => {
  window.matchMedia = realMatchMedia;
  listedPaths.length = 0;
});

describe('the workspace IDE on a phone', () => {
  it('jumps to a parent folder from a breadcrumb segment', async () => {
    pretendPhone();
    phoneServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    fireEvent.click(await screen.findByText('src'));
    expect(await screen.findByText('main.ts')).toBeInTheDocument();

    const crumbs = screen.getByTestId('ws-phone-breadcrumbs');
    expect(within(crumbs).getByRole('button', { name: 'Workspace root' })).toBeInTheDocument();

    fireEvent.click(within(crumbs).getByRole('button', { name: 'Workspace root' }));

    expect(await screen.findByText('notes.txt')).toBeInTheDocument();
    expect(listedPaths.filter((path) => path === '.')).toHaveLength(2);
    expect(listedPaths).toContain('src');
  });

  it('opens the row actions from the trailing ⋯ button', async () => {
    pretendPhone();
    phoneServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    fireEvent.click(await screen.findByLabelText('Actions for notes.txt'));

    const sheet = await screen.findByTestId('ws-row-actions-sheet');
    expect(within(sheet).getByText('Rename')).toBeInTheDocument();
    expect(within(sheet).getByText('Delete')).toBeInTheDocument();
    expect(within(sheet).getByText('Download')).toBeInTheDocument();
    expect(within(sheet).getByText('Copy path')).toBeInTheDocument();
  });

  it('shows the conversation under the Chat nav item and returns to the list with <- Chats', async () => {
    pretendPhone();
    phoneServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    fireEvent.click(screen.getByRole('tab', { name: 'Chat' }));
    fireEvent.click(await screen.findByText('Roof repair'));

    const transcript = await screen.findByTestId('workspace-chat-tab');
    expect(await within(transcript).findByText('Faucet fixed.')).toBeInTheDocument();

    const chatTab = screen.getByRole('tab', { name: 'Chat' });
    const editorTab = screen.getByRole('tab', { name: 'Editor' });
    expect(chatTab).toHaveAttribute('aria-selected', 'true');
    expect(editorTab).toHaveAttribute('aria-selected', 'false');
    expect(screen.getByTestId('workspace-ide')).toHaveAttribute('data-mobile-pane', 'editor');

    fireEvent.click(screen.getByRole('button', { name: 'Back to Chats' }));

    await waitFor(() =>
      expect(screen.getByTestId('workspace-ide')).toHaveAttribute('data-mobile-pane', 'panel'),
    );
    expect(screen.getByTestId('workspace-ide')).toHaveAttribute('data-active-view', 'chat');
    expect(screen.getByRole('tab', { name: 'Chat' })).toHaveAttribute('aria-selected', 'true');
  });

  it('gives the editor a <- Files header with the filename', async () => {
    pretendPhone();
    phoneServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    fireEvent.click(await screen.findByText('notes.txt'));

    const header = await screen.findByTestId('ws-phone-editor-header');
    expect(within(header).getByRole('button', { name: 'Back to Files' })).toBeInTheDocument();
    expect(within(header).getByText('notes.txt')).toBeInTheDocument();
    expect(within(header).getByRole('button', { name: 'File actions' })).toBeInTheDocument();

    fireEvent.click(within(header).getByRole('button', { name: 'Back to Files' }));
    await waitFor(() =>
      expect(screen.getByTestId('workspace-ide')).toHaveAttribute('data-mobile-pane', 'panel'),
    );
  });
});
