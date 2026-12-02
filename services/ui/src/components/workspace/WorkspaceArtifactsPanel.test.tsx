import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import WorkspaceArtifactsPanel from './WorkspaceArtifactsPanel';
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
} as any;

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
});
