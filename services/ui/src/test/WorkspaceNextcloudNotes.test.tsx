import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactElement } from 'react';
import Notes from '../pages/Notes';
import WorkspaceIDE from '../components/workspace/WorkspaceIDE';
import { api } from '../services/api';

const authState = vi.hoisted(() => ({
  user: { username: 'alice', is_admin: false, family_role: 'member' } as {
    username: string;
    is_admin?: boolean;
    family_role?: string;
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: () => authState }));
vi.mock('react-hot-toast', () => ({
  default: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));
vi.mock('../components/ui/confirmDialog', () => ({ confirmDialog: vi.fn(async () => true) }));

vi.mock('../components/workspace/WorkspaceStudio', () => ({ default: () => <div data-testid="workspace-studio-mock" /> }));
vi.mock('../components/workspace/WorkspaceSecrets', () => ({ WorkspaceSecrets: () => <div data-testid="workspace-secrets-mock" /> }));
vi.mock('../components/workspace/viewers/TerminalPane', () => ({ TerminalPane: () => <div data-testid="terminal-pane-mock" /> }));
vi.mock('../components/workspace/viewers/MarkdownViewer', () => ({ MarkdownViewer: ({ content }: { content: string }) => <div>{content}</div> }));
vi.mock('../components/workspace/viewers/MarkdownEditor', () => ({ MarkdownEditor: ({ value }: { value: string }) => <textarea aria-label="Markdown editor" value={value} readOnly /> }));
vi.mock('../components/workspace/viewers/ImageViewer', () => ({ ImageViewer: () => <div /> }));
vi.mock('../components/workspace/viewers/PdfViewer', () => ({ PdfViewer: () => <div /> }));
vi.mock('../components/workspace/viewers/DocxEditor', () => ({ DocxEditor: () => <div /> }));
vi.mock('../components/workspace/viewers/OdfViewer', () => ({ OdfViewer: () => <div /> }));
vi.mock('../components/workspace/viewers/ExcelViewer', () => ({ ExcelViewer: () => <div /> }));
vi.mock('../components/workspace/chat/WorkspaceChatTab', () => ({ default: () => <div /> }));
vi.mock('../components/workspace/chat/ChatComposer', () => ({ default: () => <div /> }));
vi.mock('../components/workspace/AiCapabilityStrip', () => ({ default: () => <div /> }));
vi.mock('../components/editor/CodeEditor', () => ({ CodeEditor: ({ value }: { value: string }) => <textarea aria-label="Code editor" value={value} readOnly /> }));

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  const actualApi = (actual.api ?? {}) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...actualApi,
      getMe: vi.fn(),
      getNotesMeta: vi.fn(),
      getPlaceReminders: vi.fn(),
      listNotes: vi.fn(),
      readNote: vi.fn(),
      writeNote: vi.fn(),
      deleteNote: vi.fn(),
      getWorkspaces: vi.fn(),
      sendNoteToWorkspace: vi.fn(),
      listNextcloud: vi.fn(),
      importFromNextcloud: vi.fn(),
      exportToNextcloud: vi.fn(),
      deleteNextcloudSource: vi.fn(),
      getNextcloudOrigins: vi.fn(),
      listWorkspaceFiles: vi.fn(),
      readWorkspaceFile: vi.fn(),
      writeWorkspaceFile: vi.fn(),
      deleteWorkspaceFile: vi.fn(),
      moveWorkspaceFile: vi.fn(),
      fetchWorkspaceFileRaw: vi.fn(),
      workspaceGitStatus: vi.fn(),
      workspaceGitLog: vi.fn(),
      getWorkspaceMissions: vi.fn(),
      workspaceLint: vi.fn(),
      syncWorkspace: vi.fn(),
    },
  };
});

import { confirmDialog } from '../components/ui/confirmDialog';

function wrap(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const sampleWorkspace = {
  id: 'ws-1',
  display_name: 'Workspace One',
  local_path: '/tmp/ws-1',
  sync_mode: 'local_git_authoritative',
  scope: 'shared',
  capabilities: [],
  auto_pull_enabled: false,
  auto_backup_enabled: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  authState.user = { username: 'alice', is_admin: false, family_role: 'member' };

  vi.mocked(api.getMe).mockResolvedValue({ username: 'alice', is_admin: false, family_role: 'member' } as never);
  vi.mocked(api.getNotesMeta).mockResolvedValue({ status: 'SUCCESS', detail: { meta: { notes: {} } } } as never);
  vi.mocked(api.getPlaceReminders).mockResolvedValue({ reminders: [] } as never);
  vi.mocked(api.listNotes).mockResolvedValue({
    status: 'SUCCESS',
    detail: { notes: [{ title: 'Note A', path: 'Notes/Note A.md', size: 12, modified: '2026-01-01T00:00:00Z' }] },
  } as never);
  vi.mocked(api.getWorkspaces).mockResolvedValue([sampleWorkspace] as never);
  vi.mocked(api.sendNoteToWorkspace).mockResolvedValue({ status: 'SUCCESS', dest_path: 'notes/note-a.md' } as never);

  vi.mocked(api.listWorkspaceFiles).mockResolvedValue({ entries: [], path: '.' } as never);
  vi.mocked(api.getNextcloudOrigins).mockResolvedValue({ status: 'SUCCESS', origins: {} } as never);
  vi.mocked(api.workspaceGitStatus).mockResolvedValue({ is_git_repo: false } as never);
  vi.mocked(api.workspaceGitLog).mockResolvedValue({ entries: [] } as never);
  vi.mocked(api.getWorkspaceMissions).mockResolvedValue([] as never);
  vi.mocked(api.listNextcloud).mockResolvedValue({ status: 'SUCCESS', path: '/', entries: [] } as never);
  vi.mocked(api.importFromNextcloud).mockResolvedValue({ status: 'SUCCESS' } as never);
  vi.mocked(api.exportToNextcloud).mockResolvedValue({ status: 'SUCCESS' } as never);
  vi.mocked(api.deleteNextcloudSource).mockResolvedValue({ status: 'SUCCESS' } as never);
  vi.mocked(api.readWorkspaceFile).mockResolvedValue({ content: 'hello' } as never);
  vi.mocked(api.writeNote).mockResolvedValue({ status: 'SUCCESS' } as never);
  vi.mocked(api.deleteNote).mockResolvedValue({ status: 'SUCCESS' } as never);
});

describe('Workspace Nextcloud notes transfers', () => {
  it('sends a note to a workspace copy without deleting the original note', async () => {
    wrap(<Notes />);

    const sendButton = await screen.findByTestId('note-send-to-workspace-Notes/Note A.md');
    fireEvent.click(sendButton);

    const modal = await screen.findByTestId('send-note-to-workspace-modal');
    await waitFor(() => expect(api.getWorkspaces).toHaveBeenCalled());

    fireEvent.change(within(modal).getByTestId('workspace-transfer-target'), { target: { value: 'ws-1' } });
    fireEvent.change(within(modal).getByTestId('send-note-dest-path'), { target: { value: 'notes/note-a.md' } });
    fireEvent.click(within(modal).getByTestId('send-note-to-workspace-submit'));

    await waitFor(() => {
      expect(api.sendNoteToWorkspace).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: 'ws-1',
          title: 'Note A',
          path: 'Notes/Note A.md',
          dest_path: 'notes/note-a.md',
        }),
      );
    });
    expect(api.deleteNote).not.toHaveBeenCalled();
  });

  it('pulls selected notes into the workspace without deleting the source notes', async () => {
    vi.mocked(api.listNotes).mockResolvedValue({
      status: 'SUCCESS',
      detail: {
        notes: [
          { title: 'Alpha', path: 'Notes/Alpha.md', size: 1, modified: '2026-01-01T00:00:00Z' },
          { title: 'Beta', path: 'Notes/Beta.md', size: 1, modified: '2026-01-01T00:00:00Z' },
        ],
      },
    } as never);

    wrap(<WorkspaceIDE workspace={sampleWorkspace as never} onClose={() => {}} />);

    fireEvent.click(await screen.findByTestId('ws-pull-notes-btn'));
    const modal = await screen.findByTestId('pull-notes-modal');
    await waitFor(() => expect(api.listNotes).toHaveBeenCalled());

    fireEvent.change(within(modal).getByTestId('pull-notes-search'), { target: { value: 'Beta' } });
    fireEvent.click(within(modal).getByTestId('pull-note-Notes/Beta.md'));
    fireEvent.click(within(modal).getByTestId('pull-notes-submit'));

    await waitFor(() => {
      expect(api.sendNoteToWorkspace).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: 'ws-1',
          title: 'Beta',
          path: 'Notes/Beta.md',
        }),
      );
    });
    expect(api.sendNoteToWorkspace).toHaveBeenCalledTimes(1);
    expect(api.deleteNote).not.toHaveBeenCalled();
  });

  it('imports a selected Nextcloud file after browsing into a folder', async () => {
    vi.mocked(api.listNextcloud).mockImplementation(async (_workspaceId: string, path = '/') => {
      if (path === '/') {
        return {
          status: 'SUCCESS',
          path: '/',
          entries: [{ name: 'Docs', path: '/Docs', is_dir: true }],
        } as never;
      }
      return {
        status: 'SUCCESS',
        path: '/Docs',
        entries: [{ name: 'report.txt', path: '/Docs/report.txt', is_dir: false }],
      } as never;
    });

    wrap(<WorkspaceIDE workspace={sampleWorkspace as never} onClose={() => {}} />);

    fireEvent.click(await screen.findByTestId('ws-import-nextcloud-btn'));
    const modal = await screen.findByTestId('import-from-nextcloud-modal');

    await screen.findByTestId('nextcloud-entry-Docs');
    fireEvent.click(within(modal).getByTestId('nextcloud-entry-Docs'));
    await screen.findByTestId('nextcloud-entry-report.txt');
    fireEvent.click(within(modal).getByTestId('nextcloud-copy-report.txt'));

    await waitFor(() => {
      expect(api.importFromNextcloud).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: 'ws-1',
          remote_path: '/Docs/report.txt',
        }),
      );
    });
  });

  it('shows an explicit overwrite confirmation before retrying Nextcloud export on 409', async () => {
    vi.mocked(api.listWorkspaceFiles).mockResolvedValue({
      entries: [{ name: 'report.txt', path: 'report.txt', is_dir: false, size: 10, mtime: '2026-01-01T00:00:00Z' }],
      path: '.',
    } as never);
    vi.mocked(api.exportToNextcloud)
      .mockRejectedValueOnce({ isAxiosError: true, response: { status: 409, data: { message: 'exists' } } })
      .mockResolvedValueOnce({ status: 'SUCCESS' } as never);

    wrap(<WorkspaceIDE workspace={sampleWorkspace as never} onClose={() => {}} />);

    await screen.findByText('report.txt');
    fireEvent.contextMenu(screen.getByText('report.txt'));
    fireEvent.click(screen.getByText('Send to Nextcloud'));

    const modal = await screen.findByTestId('send-to-nextcloud-modal');
    fireEvent.click(within(modal).getByTestId('send-to-nextcloud-submit'));

    await waitFor(() => {
      expect(api.exportToNextcloud).toHaveBeenCalledWith(
        expect.objectContaining({ workspace_id: 'ws-1', workspace_path: 'report.txt', overwrite: false }),
      );
    });

    await screen.findByTestId('send-to-nextcloud-conflict');
    fireEvent.click(within(modal).getByTestId('send-to-nextcloud-overwrite'));

    await waitFor(() => {
      expect(api.exportToNextcloud).toHaveBeenLastCalledWith(
        expect.objectContaining({ workspace_id: 'ws-1', workspace_path: 'report.txt', overwrite: true }),
      );
    });
  });

  it('requires explicit confirmation before overwriting or removing imported origins', async () => {
    vi.mocked(api.listWorkspaceFiles).mockResolvedValue({
      entries: [
        { name: 'from-nextcloud.txt', path: 'from-nextcloud.txt', is_dir: false, size: 10, mtime: '2026-01-01T00:00:00Z' },
        { name: 'from-note.md', path: 'from-note.md', is_dir: false, size: 10, mtime: '2026-01-01T00:00:00Z' },
      ],
      path: '.',
    } as never);
    vi.mocked(api.getNextcloudOrigins).mockResolvedValue({
      status: 'SUCCESS',
      origins: {
        'from-nextcloud.txt': { source_kind: 'nextcloud', source_path: '/Docs/from-nextcloud.txt' },
        'from-note.md': { source_kind: 'note', source_path: 'Notes/from-note.md' },
      },
    } as never);
    vi.mocked(api.readWorkspaceFile).mockResolvedValue({ content: 'updated note' } as never);

    wrap(<WorkspaceIDE workspace={sampleWorkspace as never} onClose={() => {}} />);

    await screen.findByText('from-nextcloud.txt');

    // Overwrite nextcloud origin
    vi.mocked(confirmDialog).mockResolvedValueOnce(true);
    fireEvent.contextMenu(screen.getByText('from-nextcloud.txt'));
    fireEvent.click(screen.getByText('Overwrite source'));
    await waitFor(() => {
      expect(confirmDialog).toHaveBeenCalled();
      expect(api.exportToNextcloud).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: 'ws-1',
          workspace_path: 'from-nextcloud.txt',
          remote_path: '/Docs/from-nextcloud.txt',
          overwrite: true,
        }),
      );
    });

    // Remove nextcloud origin
    vi.mocked(confirmDialog).mockResolvedValueOnce(true);
    fireEvent.contextMenu(screen.getByText('from-nextcloud.txt'));
    fireEvent.click(screen.getByText('Remove source'));
    await waitFor(() => {
      expect(api.deleteNextcloudSource).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: 'ws-1',
          workspace_path: 'from-nextcloud.txt',
          remote_path: '/Docs/from-nextcloud.txt',
          confirm: true,
        }),
      );
    });

    // Note origin overwrite/remove
    vi.mocked(confirmDialog).mockResolvedValueOnce(true);
    fireEvent.contextMenu(screen.getByText('from-note.md'));
    fireEvent.click(screen.getByText('Overwrite source'));
    await waitFor(() => {
      expect(api.writeNote).toHaveBeenCalledWith(
        expect.objectContaining({
          path: 'Notes/from-note.md',
          content: 'updated note',
        }),
      );
    });

    vi.mocked(confirmDialog).mockResolvedValueOnce(true);
    fireEvent.contextMenu(screen.getByText('from-note.md'));
    fireEvent.click(screen.getByText('Remove source'));
    await waitFor(() => {
      expect(api.deleteNote).toHaveBeenCalledWith('from-note', 'nextcloud', 'Notes/from-note.md');
    });
  });
});
