import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import Workspaces from '../pages/Workspaces';
import WorkspaceIDE from '../components/workspace/WorkspaceIDE';
import type { Workspace } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

// The IDE's file tree renders PdfViewer for PDFs; its pdfjs worker URL is
// irrelevant to these navigation tests and happy-dom refuses the `?url` asset.
vi.mock('../components/workspace/viewers/PdfViewer', () => ({ PdfViewer: () => null }));

const listOf = (...workspaces: Record<string, unknown>[]) =>
  http.get('/api/workspaces', () => HttpResponse.json({ status: 'SUCCESS', workspaces }));

/** The artifact banner scans every workspace; answer with an empty listing. */
const noArtifacts = () =>
  http.post('/api/workspaces/files/list', () =>
    HttpResponse.json({ status: 'SUCCESS', relative_path: '.', entries: [], truncated: false }),
  );

const storageSummary = () =>
  http.get('/api/workspaces/storage/summary', () =>
    HttpResponse.json({
      status: 'SUCCESS',
      workspaces: [
        { workspace_id: 'code', display_name: 'Code', owner_user: 'default', quota_mb: 100, used_bytes: 2048, file_count: 2, artifact_count: 2 },
        { workspace_id: 'sermons', display_name: 'Sermons', owner_user: 'default', quota_mb: null, used_bytes: 1024, file_count: 1, artifact_count: 1 },
      ],
      users: [],
    }),
  );

const gitWs = {
  id: 'code',
  display_name: 'Code',
  local_path: 'code',
  scope: 'user',
  sync_mode: 'git',
  auto_pull_enabled: true,
  git_remote: 'origin',
  default_branch: 'main',
  repo_url: 'https://example.com/code.git',
  excludes: ['node_modules', '.env'],
};

const nextcloudWs = {
  id: 'sermons',
  display_name: 'Sermons',
  local_path: 'sermons',
  scope: 'user',
  sync_mode: 'nextcloud',
  nextcloud_path: '/Documents/Sermons',
  auto_pull_enabled: true,
};

const ideWorkspace: Workspace = {
  id: 'ws-1',
  display_name: 'Test Workspace',
  local_path: '/tmp/ws-1',
  sync_mode: 'git',
  scope: 'isolated',
  capabilities: [],
  auto_pull_enabled: false,
};

/** File routes and chat/mission reads the IDE makes when it opens. */
const ideServer = () =>
  server.use(
    http.post('/api/workspaces/files/list', () =>
      HttpResponse.json({
        status: 'SUCCESS',
        relative_path: '.',
        entries: [{ name: 'notes.txt', path: 'notes.txt', is_dir: false, size: 5 }],
        truncated: false,
      }),
    ),
    http.post('/api/workspaces/files/read', () =>
      HttpResponse.json({ status: 'SUCCESS', relative_path: 'notes.txt', content: 'hello' }),
    ),
    http.get('/api/workspaces/:id/raven/missions', () => HttpResponse.json([])),
    http.get('/api/workspaces/:id/chats', () => HttpResponse.json({ chats: [] })),
  );

describe('Workspaces page on mobile', () => {
  it('filters the workspace list from the search box', async () => {
    server.use(listOf(gitWs, nextcloudWs), noArtifacts(), storageSummary());
    renderWithProviders(<Workspaces />);

    const search = await screen.findByPlaceholderText('Search workspaces...');
    expect(await screen.findByText('Code')).toBeInTheDocument();
    expect(screen.getByText('Sermons')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'sermons' } });
    await waitFor(() => expect(screen.queryByText('Code')).not.toBeInTheDocument());
    expect(screen.getByText('Sermons')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'nothing-matches' } });
    expect(await screen.findByText('No workspaces match your search.')).toBeInTheDocument();
    expect(screen.queryByText('Code')).not.toBeInTheDocument();
    expect(screen.queryByText('Sermons')).not.toBeInTheDocument();
  });

  it('shows per-workspace artifact summary and artifacts action', async () => {
    server.use(listOf(gitWs), noArtifacts(), storageSummary());
    renderWithProviders(<Workspaces />);

    expect(await screen.findByRole('button', { name: 'Open artifacts for Code' })).toBeInTheDocument();
    expect(await screen.findByText(/2 artifacts/i)).toBeInTheDocument();
    expect(screen.getByText(/100 MB quota/i)).toBeInTheDocument();
  });

  it('hides per-workspace details and the push webhook behind one toggle', async () => {
    server.use(listOf(gitWs), noArtifacts(), storageSummary());
    renderWithProviders(<Workspaces />);

    const toggle = await screen.findByRole('button', { name: /Details & Webhook/ });
    const details = screen.getByTestId('workspace-details-code');
    const webhook = screen.getByTestId('workspace-webhook-code');

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(details.className).toContain('hidden');
    expect(webhook.className).toContain('hidden');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(details.className).not.toContain('hidden');
    expect(webhook.className).not.toContain('hidden');
    expect(screen.getByText('Push Webhook')).toBeInTheDocument();
    expect(screen.getByText('https://example.com/code.git')).toBeInTheDocument();
    expect(screen.getByText('node_modules')).toBeInTheDocument();
  });

  it('gives each workspace a prominent Open Workspace button and keeps its sync action', async () => {
    server.use(listOf(gitWs), noArtifacts());
    renderWithProviders(<Workspaces />);

    const open = await screen.findByRole('button', { name: 'Open Code' });
    expect(within(open).getByText('Open Workspace')).toBeInTheDocument();
    expect(open.className).toContain('pointer-coarse:min-h-11');
    expect(open.className).toContain('bg-indigo-600');
    expect(screen.getByRole('button', { name: 'Pull Now' })).toBeInTheDocument();
  });
});

describe('WorkspaceIDE mobile navigation', () => {
  it('shows every view in the bottom navigation bar', async () => {
    ideServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    const files = await screen.findByRole('tab', { name: 'Files' });
    expect(files).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tablist', { name: 'Workspace views' })).toBeInTheDocument();
    for (const name of ['Files', 'Editor', 'Chat', 'Git', 'Terminal']) {
      expect(screen.getByRole('tab', { name })).toBeInTheDocument();
    }

    fireEvent.click(screen.getByRole('tab', { name: 'Git' }));
    expect(screen.getByRole('tab', { name: 'Git' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Changes' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Chat' }));
    expect(screen.getByRole('tab', { name: 'Chat' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText('Chats')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    expect(screen.getByRole('tab', { name: 'Files' })).toHaveAttribute('aria-selected', 'true');
  });

  it('switches to the editor when a file opens and returns to Files on demand', async () => {
    ideServer();
    renderWithProviders(<WorkspaceIDE workspace={ideWorkspace} onClose={() => {}} />);

    fireEvent.click(await screen.findByText('notes.txt'));

    const editor = screen.getByRole('tab', { name: 'Editor' });
    await waitFor(() => expect(editor).toHaveAttribute('aria-selected', 'true'));
    expect(await screen.findByRole('button', { name: 'Back to Files' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Back to Files' }));
    expect(screen.getByRole('tab', { name: 'Files' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByRole('button', { name: 'Back to Files' })).not.toBeInTheDocument();
  });
});
