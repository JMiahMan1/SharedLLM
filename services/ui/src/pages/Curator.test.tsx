import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import Curator from './Curator';
import { renderWithProviders } from '../test/render';
import { server } from '../test/setup';

function setupHandlers(state?: { confirmations?: Array<Record<string, unknown>> }) {
  const confirmations = state?.confirmations ?? [
    {
      id: 'cfrm_pending_1',
      tool_name: 'curator.cancel_job',
      args_json: '{"job_id":"job_test_1"}',
      status: 'pending',
      reason: 'Needs review',
      created_at: 1765000000,
    },
  ];

  const messages: Array<Record<string, unknown>> = [
    {
      id: 'msg_1',
      session_id: 'cops_test_1',
      role: 'assistant',
      content: 'Hello from operator',
      ts: 1765000001,
      meta: { resolved_model: 'model-alpha', resolved_provider: 'local', selection_reason: 'auto_rank' },
    },
  ];

  server.use(
    http.get('/api/curator-operator/session', () =>
      HttpResponse.json({ session: { id: 'cops_test_1', title: 'Curator operator', model_override: '' } }),
    ),
    http.get('/api/curator-operator/chats', () =>
      HttpResponse.json({ chats: [{ id: 'cops_test_1', title: 'Curator operator', model_override: '' }] }),
    ),
    http.get('/api/curator-operator/chats/:sessionId/messages', () =>
      HttpResponse.json({ messages }),
    ),
    http.get('/api/curator-operator/models', () =>
      HttpResponse.json({
        discovered: [
          { name: 'model-alpha', provider: 'local', privacy: 'local', context_window: 32768, tool_calling: true, health: 'ready', latency_ms: 10, source: 'local_catalog' },
          { name: 'model-beta', provider: 'local', privacy: 'local', context_window: 16384, tool_calling: true, health: 'ready', latency_ms: 20, source: 'local_catalog' },
        ],
        eligible: [
          { name: 'model-alpha', provider: 'local', privacy: 'local', context_window: 32768, tool_calling: true, health: 'ready', latency_ms: 10, source: 'local_catalog' },
          { name: 'model-beta', provider: 'local', privacy: 'local', context_window: 16384, tool_calling: true, health: 'ready', latency_ms: 20, source: 'local_catalog' },
        ],
        policy: { default_model: '', allow_remote: false },
        resolved: 'model-alpha',
        selection_reason: 'auto_rank',
      }),
    ),
    http.get('/api/curator-operator/confirmations', () => HttpResponse.json({ confirmations })),
    http.get('/api/curator-operator/tools', () => HttpResponse.json({ tools: [{ name: 'curator.list_jobs', description: 'List jobs', policy: 'read_only', args: {}, required: [] }] })),
  );

  return { messages, confirmations };
}

describe('Curator page', () => {
  it('renders operator chat, model selector, and confirmations', async () => {
    setupHandlers();
    renderWithProviders(<Curator />);

    expect(await screen.findByText('Curator Operator')).toBeInTheDocument();
    expect(await screen.findByText('Hello from operator')).toBeInTheDocument();
    expect(screen.getByText('Live model selector')).toBeInTheDocument();
    expect((await screen.findAllByText('model-alpha')).length).toBeGreaterThan(0);
    expect(screen.getByText('model-beta')).toBeInTheDocument();
    expect(screen.getByText('Confirmations')).toBeInTheDocument();
    expect(await screen.findByText('curator.cancel_job')).toBeInTheDocument();
    expect(screen.getByText('Approve')).toBeInTheDocument();
    expect(screen.getByText('Reject')).toBeInTheDocument();
  });

  it('sends a message through the messages endpoint then runs a turn', async () => {
    setupHandlers();
    let postedMessage: Record<string, unknown> | null = null;
    let turnBody: Record<string, unknown> | null = null;

    server.use(
      http.post('/api/curator-operator/chats/:sessionId/messages', async ({ request }) => {
        postedMessage = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          message: { id: 'msg_2', session_id: 'cops_test_1', role: 'user', content: postedMessage.content, delivery: postedMessage.delivery, ts: 1765000002 },
        });
      }),
      http.post('/api/curator-operator/turn', async ({ request }) => {
        turnBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          message: { id: 'msg_3', session_id: 'cops_test_1', role: 'assistant', content: 'ack', ts: 1765000003, meta: {} },
          resolved_model: 'model-alpha',
          resolved_provider: 'local',
          selection_reason: 'auto_rank',
          fallbacks: [],
        });
      }),
    );

    renderWithProviders(<Curator />);
    await screen.findByText('Hello from operator');

    fireEvent.change(screen.getByPlaceholderText('Describe what you want the Curator Operator to do...'), {
      target: { value: 'Check job status' },
    });
    fireEvent.change(screen.getByDisplayValue('Queue'), { target: { value: 'steer' } });
    fireEvent.click(screen.getByRole('button', { name: /Send message/i }));

    await waitFor(() => expect(postedMessage).not.toBeNull());
    expect(postedMessage as unknown as Record<string, unknown>).toMatchObject({ content: 'Check job status', delivery: 'steer' });
    await waitFor(() => expect(turnBody).not.toBeNull());
    expect(turnBody as unknown as Record<string, unknown>).toMatchObject({ session_id: 'cops_test_1', prompt: '' });
  });

  it('updates model override from the live selector', async () => {
    setupHandlers();
    let overrideBody: Record<string, unknown> | null = null;
    server.use(
      http.post('/api/curator-operator/models/override', async ({ request }) => {
        overrideBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ session: { id: 'cops_test_1', model_override: 'model-beta', provider_override: 'local' } });
      }),
    );

    renderWithProviders(<Curator />);
    const modelButton = await screen.findByRole('button', { name: /model-beta/i });
    fireEvent.click(modelButton);

    await waitFor(() => expect(overrideBody).not.toBeNull());
    expect(overrideBody as unknown as Record<string, unknown>).toMatchObject({ session_id: 'cops_test_1', model: 'model-beta', provider: 'local' });
  });

  it('records confirmation decisions', async () => {
    setupHandlers();
    let decisionBody: Record<string, unknown> | null = null;
    let decisionId = '';
    server.use(
      http.post('/api/curator-operator/confirmations/:id/decision', async ({ request, params }) => {
        decisionId = String(params.id);
        decisionBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          confirmation: { id: params.id, tool_name: 'curator.cancel_job', status: 'approved', args_json: '{"job_id":"job_test_1"}' },
        });
      }),
    );

    renderWithProviders(<Curator />);
    expect(await screen.findByText('curator.cancel_job')).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText('Why you approved or rejected this action'), {
      target: { value: 'Looks safe' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));

    await waitFor(() => expect(decisionBody).not.toBeNull());
    expect(decisionId).toBe('cfrm_pending_1');
    expect(decisionBody as unknown as Record<string, unknown>).toMatchObject({ decision: 'approved', note: 'Looks safe' });
  });

  it('loads job details for the per-job drawer', async () => {
    setupHandlers();
    server.use(
      http.post('/api/curator-operator/tools/:toolName', async ({ params, request }) => {
        const name = String(params.toolName);
        const body = (await request.json()) as { args?: Record<string, unknown> };
        if (name === 'curator.list_jobs') {
          return HttpResponse.json({ ok: true, status: 'ok', tool: name, policy: 'read_only', data: { jobs: [{ job_id: 'job_test_1', state: 'running', worktree: 'wt-test' }] } });
        }
        if (name === 'curator.inspect_job') {
          return HttpResponse.json({ ok: true, status: 'ok', tool: name, policy: 'read_only', data: { job: { job_id: body.args?.job_id, state: 'running', review_status: 'pending', resolved_model: 'model-alpha', resolved_provider: 'local' } } });
        }
        if (name === 'curator.read_events') {
          return HttpResponse.json({ ok: true, status: 'ok', tool: name, policy: 'read_only', data: { events: [{ sequence: 1, type: 'job_started', summary: 'started' }] } });
        }
        if (name === 'curator.read_progress') {
          return HttpResponse.json({ ok: true, status: 'ok', tool: name, policy: 'read_only', data: { job: { job_id: body.args?.job_id, state: 'running', review_verdict: 'not_requested' } } });
        }
        return HttpResponse.json({ ok: false, status: 'error', tool: name, policy: 'read_only', data: {} }, { status: 400 });
      }),
    );

    renderWithProviders(<Curator />);
    await screen.findByText('Per-job view');
    fireEvent.change(screen.getByPlaceholderText('Job ID'), { target: { value: 'job_test_1' } });
    fireEvent.click(screen.getByRole('button', { name: /Load job/i }));

    expect(await screen.findByText('job_started')).toBeInTheDocument();
    expect(screen.getByText('started')).toBeInTheDocument();
    expect(screen.getAllByText(/job_test_1/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/running/).length).toBeGreaterThan(0);
  });
});
