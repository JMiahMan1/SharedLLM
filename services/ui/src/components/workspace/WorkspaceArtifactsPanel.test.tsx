import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import WorkspaceArtifactsPanel from './WorkspaceArtifactsPanel';
import type { Workspace } from '../../services/api';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

vi.mock('../ui/confirmDialog', () => ({ confirmDialog: vi.fn(async () => true) }));

const workspace = {
  id: 'ws1',
  display_name: 'WS1',
  local_path: 'ws1',
  sync_mode: 'git',
  scope: 'user',
  capabilities: ['read', 'write'],
  auto_pull_enabled: false,
  owner_user: 'alice',
  quota_mb: 100,
} as Workspace;

describe('WorkspaceArtifactsPanel', () => {
  it('renders summary, filters, and actions', async () => {
    server.use(
      http.post('/api/workspaces/files/list', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          entries: [
            { name: 'report.pdf', path: 'docs/report.pdf', is_dir: false, size: 2048, mtime: 1700000000 },
            { name: 'photo.png', path: 'images/photo.png', is_dir: false, size: 4096, mtime: 1700000100 },
          ],
        }),
      ),
      http.get('/api/workspaces/storage/summary', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          workspaces: [{ workspace_id: 'ws1', display_name: 'WS1', owner_user: 'alice', quota_mb: 100, used_bytes: 6144, file_count: 2, artifact_count: 2 }],
          users: [{ username: 'alice', workspace_count: 1, used_bytes: 6144, quota_mb: 200 }],
        }),
      ),
    );

    renderWithProviders(<WorkspaceArtifactsPanel workspace={workspace} isAdmin onOpenFile={() => {}} />);

    expect(await screen.findByText('report.pdf')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Artifacts' })).toBeInTheDocument();
    expect(screen.getByText('photo.png')).toBeInTheDocument();
    expect(screen.getAllByText(/100 MB/i).length).toBeGreaterThan(0);

    fireEvent.change(screen.getByPlaceholderText('Search artifacts...'), { target: { value: 'report' } });
    await waitFor(() => expect(screen.queryByText('photo.png')).not.toBeInTheDocument());
    expect(screen.getByText('report.pdf')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Images' }));
    await waitFor(() => expect(screen.queryByText('report.pdf')).not.toBeInTheDocument());
  });

  it('previews and bulk-deletes selected files', async () => {
    const deleted: string[] = [];
    server.use(
      http.post('/api/workspaces/files/list', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          entries: [
            { name: 'report.pdf', path: 'docs/report.pdf', is_dir: false, size: 2048, mtime: 1700000000 },
            { name: 'photo.png', path: 'images/photo.png', is_dir: false, size: 4096, mtime: 1700000100 },
          ],
        }),
      ),
      http.get('/api/workspaces/storage/summary', () =>
        HttpResponse.json({ status: 'SUCCESS', workspaces: [], users: [] }),
      ),
      http.post('/api/workspaces/files/raw', () =>
        HttpResponse.text('pdf-bytes', { headers: { 'Content-Type': 'application/pdf' } }),
      ),
      http.post('/api/workspaces/files/delete', async ({ request }) => {
        const body = (await request.json()) as { relative_path: string };
        deleted.push(body.relative_path);
        return HttpResponse.json({ status: 'SUCCESS' });
      }),
    );

    renderWithProviders(<WorkspaceArtifactsPanel workspace={workspace} isAdmin={false} onOpenFile={() => {}} />);

    const row = (await screen.findByText('report.pdf')).closest('.rounded-xl') as HTMLElement;
    fireEvent.click(within(row).getByRole('button', { name: 'Preview' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    // Drawn page by page: a built-in frame stays empty on phones.
    expect(await screen.findByTestId('pdf-pages')).toBeInTheDocument();
    expect(document.querySelector('iframe')).toBeNull();

    fireEvent.click(screen.getByLabelText('Select docs/report.pdf'));
    fireEvent.click(screen.getByLabelText('Select images/photo.png'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));

    await waitFor(() => expect(deleted.sort()).toEqual(['docs/report.pdf', 'images/photo.png']));
  });

  it('only admins can remove all files', async () => {
    const purged: string[] = [];
    server.use(
      http.post('/api/workspaces/files/list', () =>
        HttpResponse.json({ status: 'SUCCESS', entries: [] }),
      ),
      http.get('/api/workspaces/storage/summary', () =>
        HttpResponse.json({ status: 'SUCCESS', workspaces: [], users: [] }),
      ),
      http.post('/api/workspaces/ws1/purge-files', ({ request }) => {
        purged.push(request.url);
        return HttpResponse.json({
          workspace_id: 'ws1',
          deleted_files: 0,
          deleted_dirs: 0,
          freed_bytes: 0,
          used_bytes: 0,
        });
      }),
    );

    const { unmount } = renderWithProviders(
      <WorkspaceArtifactsPanel workspace={workspace} isAdmin={false} onOpenFile={() => {}} />,
    );
    await screen.findByText('No artifacts found.');
    expect(screen.queryByRole('button', { name: 'Remove all files' })).not.toBeInTheDocument();
    unmount();

    renderWithProviders(<WorkspaceArtifactsPanel workspace={workspace} isAdmin onOpenFile={() => {}} />);
    await screen.findByText('No artifacts found.');
    fireEvent.click(screen.getByRole('button', { name: 'Remove all files' }));
    await waitFor(() => expect(purged).toHaveLength(1));
  });

  it('asks for what the server allows, and says when not everything fits', async () => {
    const asked: Record<string, unknown>[] = [];
    server.use(
      http.post('/api/workspaces/files/list', async ({ request }) => {
        asked.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', truncated: true, entries: [{ name: 'old.txt', path: 'old.txt', is_dir: false, size: 1, mtime: 1 }, { name: 'new.txt', path: 'a/new.txt', is_dir: false, size: 1, mtime: 2 }] });
      }),
      http.get('/api/workspaces/storage/summary', () => HttpResponse.json({ status: 'SUCCESS', workspaces: [], users: [] })),
    );
    renderWithProviders(<WorkspaceArtifactsPanel workspace={workspace} isAdmin onOpenFile={() => {}} />);
    expect(await screen.findByText(/holds more files than fit here/)).toBeInTheDocument();
    expect(asked[0]).toMatchObject({ recursive: true, max_entries: 2000, include_dirs: false });
    expect(screen.getAllByText(/^(old|new)\.txt$/).map((el) => el.textContent)).toEqual(['new.txt', 'old.txt']);
  });
});
