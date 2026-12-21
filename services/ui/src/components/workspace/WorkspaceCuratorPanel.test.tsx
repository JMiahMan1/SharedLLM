import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import WorkspaceCuratorPanel from './WorkspaceCuratorPanel';
import type { Workspace } from '../../services/api';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

const devWorkspace = {
  id: 'ws_dev_1',
  display_name: 'Dev Workspace',
  local_path: 'ws_dev_1',
  sync_mode: 'local_git_authoritative',
  scope: 'user',
  capabilities: ['read', 'write'],
  auto_pull_enabled: false,
  privacy: 'dev',
} as Workspace;

function setupHandlers() {
  const links = [
    { job_id: 'job_test_1', workspace_id: 'ws_dev_1', last_sync_status: 'synced', last_synced_at: '2026-01-01T00:00:00Z' },
  ];
  let todoContent = '# TODO\n\n- [ ] First task\n- [x] Done task\n\n## Notes\n\nInitial note\n';

  server.use(
    http.get('/api/curator-workspace/links', () => HttpResponse.json({ workspace_id: 'ws_dev_1', links })),
    http.get('/api/curator-workspace/artifacts', () =>
      HttpResponse.json({
        workspace_id: 'ws_dev_1',
        job_id: 'job_test_1',
        artifacts: {
          run: {
            job_id: 'job_test_1',
            workspace_id: 'ws_dev_1',
            state: 'running',
            resolved_provider: 'local',
            resolved_model: 'model-alpha',
            branch: 'feature/test',
          },
          todo: todoContent,
          progress: '# Progress\n\n- started\n',
          paths: { todo_md: 'curator/run-job_test_1/TODO.md' },
        },
      }),
    ),
    http.post('/api/curator-workspace/links', async ({ request }) => {
      const body = (await request.json()) as { workspace_id: string; job_id: string };
      return HttpResponse.json({ link: { job_id: body.job_id, workspace_id: body.workspace_id, last_sync_status: 'not_synced' }, created: true, sync: { status: 'ok' } });
    }),
    http.post('/api/curator-workspace/sync', async ({ request }) => {
      const body = (await request.json()) as { workspace_id: string; job_id?: string };
      return HttpResponse.json({ workspace_id: body.workspace_id, results: [{ job_id: body.job_id || 'job_test_1', status: 'ok' }] });
    }),
    http.post('/api/workspaces/files/write', async ({ request }) => {
      const body = (await request.json()) as { relative_path: string; content: string };
      if (body.relative_path.includes('TODO.md')) todoContent = body.content;
      return HttpResponse.json({ status: 'SUCCESS' });
    }),
    http.get('/api/curator-operator/session', () =>
      HttpResponse.json({ session: { id: 'cops_test_1', title: 'Curator operator' } }),
    ),
    http.post('/api/curator-operator/chats/:sessionId/messages', async ({ request, params }) => {
      const body = (await request.json()) as { content: string; delivery: string };
      return HttpResponse.json({ message: { id: 'msg_1', session_id: params.sessionId, role: 'user', content: body.content, delivery: body.delivery } });
    }),
  );

  return { getTodo: () => todoContent };
}

describe('WorkspaceCuratorPanel', () => {
  it('renders linked runs and artifacts for a dev workspace', async () => {
    setupHandlers();
    renderWithProviders(<WorkspaceCuratorPanel workspace={devWorkspace} isAdmin />);

    expect(await screen.findByText('Curator runs')).toBeInTheDocument();
    expect(await screen.findByText('job_test_1')).toBeInTheDocument();
    expect(await screen.findByText('running')).toBeInTheDocument();
    expect(screen.getAllByText(/model-alpha/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/local/).length).toBeGreaterThan(0);
    expect(await screen.findByText('First task')).toBeInTheDocument();
  });

  it('links and syncs runs using admin controls', async () => {
    setupHandlers();
    let linkedBody: Record<string, unknown> | null = null;
    let syncBody: Record<string, unknown> | null = null;

    server.use(
      http.post('/api/curator-workspace/links', async ({ request }) => {
        linkedBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ link: { job_id: 'job_test_2', workspace_id: 'ws_dev_1' }, created: true, sync: { status: 'ok' } });
      }),
      http.post('/api/curator-workspace/sync', async ({ request }) => {
        syncBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ workspace_id: 'ws_dev_1', results: [] });
      }),
    );

    renderWithProviders(<WorkspaceCuratorPanel workspace={devWorkspace} isAdmin />);
    await screen.findByText('job_test_1');

    fireEvent.change(screen.getByPlaceholderText('Curator job ID to link'), { target: { value: 'job_test_2' } });
    fireEvent.click(screen.getByRole('button', { name: /Link job/i }));
    await waitFor(() => expect(linkedBody).not.toBeNull());
    expect(linkedBody).toMatchObject({ workspace_id: 'ws_dev_1', job_id: 'job_test_2' });

    fireEvent.click(screen.getAllByRole('button', { name: /^Sync$/i })[0]);
    await waitFor(() => expect(syncBody).not.toBeNull());
    expect(syncBody).toMatchObject({ workspace_id: 'ws_dev_1' });
  });

  it('edits TODO and sends update back to operator session', async () => {
    const state = setupHandlers();
    let sentMessage: { content?: string; delivery?: string } | null = null;
    let sentSession = '';

    server.use(
      http.post('/api/curator-operator/chats/:sessionId/messages', async ({ request, params }) => {
        sentSession = String(params.sessionId);
        sentMessage = (await request.json()) as { content?: string; delivery?: string };
        return HttpResponse.json({ message: { id: 'msg_1', session_id: params.sessionId, role: 'user', content: sentMessage.content, delivery: sentMessage.delivery } });
      }),
    );

    renderWithProviders(<WorkspaceCuratorPanel workspace={devWorkspace} isAdmin />);
    await screen.findByText('First task');

    const checkbox = screen.getAllByRole('checkbox')[0];
    fireEvent.click(checkbox);

    fireEvent.click(screen.getByRole('button', { name: /Save TODO/i }));
    await waitFor(() => expect(state.getTodo()).toContain('- [x] First task'));

    fireEvent.change(screen.getByPlaceholderText('What changed, what needs review, or what the operator should know'), {
      target: { value: 'Please review the updated checklist.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Send update to operator/i }));

    await waitFor(() => expect(sentMessage).not.toBeNull());
    expect(sentSession).toBe('cops_test_1');
    const sent = sentMessage as unknown as { content?: string; delivery?: string };
    expect(sent.delivery).toBe('queue');
    expect(String(sent.content || '')).toContain('Workspace TODO update');
    expect(String(sent.content || '')).toContain('job_test_1');
    expect(String(sent.content || '')).toContain('Please review the updated checklist.');
  });

  it('hides admin controls for non-admin users and respects dev gating', async () => {
    setupHandlers();
    renderWithProviders(<WorkspaceCuratorPanel workspace={devWorkspace} isAdmin={false} />);
    expect(await screen.findByText('job_test_1')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText('Curator job ID to link')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Send update to operator/i })).not.toBeInTheDocument();
  });

  it('shows dev-only gating message for non-dev workspace', async () => {
    setupHandlers();
    renderWithProviders(<WorkspaceCuratorPanel workspace={{ ...devWorkspace, privacy: 'private' }} isAdmin />);
    expect(await screen.findByText(/available only for dev-privacy workspaces/i)).toBeInTheDocument();
  });
});
