import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { server } from './setup';
import RavenOpsPanel from '../components/settings/RavenOpsPanel';
import { renderWithProviders } from './render';
import { confirmDialog } from '../components/ui/confirmDialog';

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

// Destructive answers draw the app's own dialog now; tests answer it.
vi.mock('../components/ui/confirmDialog', () => ({ confirmDialog: vi.fn(async () => true) }));
const confirmMock = vi.mocked(confirmDialog);

describe('RavenOpsPanel', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/admin/fix-plans', () => HttpResponse.json({ plans: [] })),
    );
  });
  it('creates a fix plan (plan-first, no execution) from the mission brief', async () => {
    let posted: unknown = null;
    server.use(
      http.post('/api/admin/fix-plans', async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json({
          status: 'planned',
          plan: { id: 'afp_test1', status: 'awaiting_confirmation', title: 'Fix', brief: 'Check why the geo service restarts', plan: {}, discussion: [], created_at: 1, updated_at: 1 },
        });
      }),
      http.get('/api/admin/fix-plans', () => HttpResponse.json({ plans: [] })),
    );
    const user = userEvent.setup();
    renderWithProviders(<RavenOpsPanel />);

    await user.type(await screen.findByLabelText('Mission brief'), 'Check why the geo service restarts');
    await user.click(screen.getByRole('button', { name: /create fix plan/i }));

    await waitFor(() => expect(posted).toMatchObject({ brief: 'Check why the geo service restarts' }));
  });

  it('asks before dismissing a proposed fix', async () => {
    server.use(http.get('/api/admin/raven/queue', () => HttpResponse.json([
      { id: 11, mission_type: 'admin_fix', status: 'pending', progress: 0, proposed_mission: 'Fix the geo service', error_summary: 'it keeps restarting', created_at: '2026-05-15T00:00:00Z', priority: 1 },
    ])));
    renderWithProviders(<RavenOpsPanel />);

    fireEvent.click(await screen.findByRole('button', { name: /dismiss/i }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
    expect(confirmMock).toHaveBeenCalledWith(expect.objectContaining({ title: 'Dismiss this mission?', danger: true }));
  });

  it('shows no fake controls (search test, load bar, cleanup interval, compliance claim)', async () => {
    renderWithProviders(<RavenOpsPanel />);
    await screen.findByText('Raven Mission Control');

    expect(screen.queryByText(/SearXNG/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Inference Load/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Cleanup Interval/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Sentinel Compliance/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Manual Correction/i)).not.toBeInTheDocument();
  });

  it('offers the featured voices by name, ahead of the full list', async () => {
    server.use(
      http.get('/api/admin/raven/tts/voices', () => HttpResponse.json({
        status: 'SUCCESS',
        voices: ['af_heart', 'bm_george', 'piper:en_US-test-medium'],
        featured: [
          { id: 'bm_fable,bm_lewis,bm_george', name: 'Parable Party announcer' },
          { id: 'piper:en_US-test-medium', name: 'en_US-test-medium (Piper)' },
        ],
      })),
    );
    renderWithProviders(<RavenOpsPanel />);
    const announcer = await screen.findByRole('option', { name: 'Parable Party announcer' });
    expect(announcer).toHaveValue('bm_fable,bm_lewis,bm_george');
    expect(screen.getByRole('option', { name: 'en_US-test-medium (Piper)' })).toHaveValue('piper:en_US-test-medium');
    // A featured voice is listed once, under Featured, not again under All voices.
    expect(screen.queryByRole('option', { name: 'piper:en_US-test-medium' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'bm_george' })).toBeInTheDocument();
  });

  it('cancel copy is accurate for a plan that has not started any work', async () => {
    server.use(
      http.get('/api/admin/fix-plans', () => HttpResponse.json({ plans: [
        { id: 'afp_u1', status: 'awaiting_confirmation', title: 'Fix map', brief: 'Check the map crash', plan: {}, discussion: [], created_at: 1, updated_at: 1 },
      ] })),
      http.post('/api/admin/fix-plans/afp_u1/cancel', () => HttpResponse.json({
        status: 'cancelled',
        plan: { id: 'afp_u1', status: 'cancelled', title: 'Fix map', brief: 'Check the map crash', plan: {}, discussion: [], created_at: 1, updated_at: 1 },
        stopped_mission_id: null,
      })),
    );
    const user = userEvent.setup();
    renderWithProviders(<RavenOpsPanel />);

    await user.click(await screen.findByText('afp_u1'));
    await user.click(await screen.findByRole('button', { name: /cancel plan/i }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    const dialog = confirmMock.mock.calls.at(-1)?.[0] as { title: string; body: string; danger: boolean };
    expect(dialog.title).toBe('Cancel this plan?');
    // Nothing was dispatched, so the copy must not promise to stop a mission.
    expect(dialog.body).toContain('No work has been started from it');
    expect(dialog.body).not.toContain('stop mission');
    expect(dialog.danger).toBe(true);
  });

  it('cancel copy is accurate for a dispatched plan and warns the mission stops too', async () => {
    server.use(
      http.get('/api/admin/fix-plans', () => HttpResponse.json({ plans: [
        {
          id: 'afp_q1', status: 'queued', title: 'Fix geo', brief: 'Check the geo restarts', plan: {}, discussion: [], created_at: 1, updated_at: 1,
          execution: { state: 'queued', mission_id: 42 },
        },
      ] })),
      http.post('/api/admin/fix-plans/afp_q1/cancel', () => HttpResponse.json({
        status: 'cancelled',
        plan: { id: 'afp_q1', status: 'cancelled', title: 'Fix geo', brief: 'Check the geo restarts', plan: {}, discussion: [], created_at: 1, updated_at: 1, execution: { state: 'queued', mission_id: 42 } },
        stopped_mission_id: 42,
      })),
    );
    const user = userEvent.setup();
    renderWithProviders(<RavenOpsPanel />);

    await user.click(await screen.findByText('afp_q1'));
    await user.click(await screen.findByRole('button', { name: /cancel plan/i }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    const dialog = confirmMock.mock.calls.at(-1)?.[0] as { title: string; body: string; danger: boolean };
    // A queued/running plan's cancel really stops its mission; the copy says so.
    expect(dialog.body).toContain('also stop mission #42');
    expect(dialog.body).not.toContain('No work has been started');
    expect(dialog.danger).toBe(true);
  });

  it('cancel copy treats a dispatching claim without mission_id as dispatched', async () => {
    server.use(
      http.get('/api/admin/fix-plans', () => HttpResponse.json({ plans: [
        {
          id: 'afp_d1', status: 'approved', title: 'Fix map', brief: 'Check the map crash', plan: {}, discussion: [], created_at: 1, updated_at: 1,
          execution: { state: 'dispatching' },
        },
      ] })),
      http.post('/api/admin/fix-plans/afp_d1/cancel', () => HttpResponse.json({
        status: 'cancelled',
        plan: { id: 'afp_d1', status: 'cancelled', title: 'Fix map', brief: 'Check the map crash', plan: {}, discussion: [], created_at: 1, updated_at: 1, execution: { state: 'dispatching' } },
        stopped_mission_id: null,
      })),
    );
    const user = userEvent.setup();
    renderWithProviders(<RavenOpsPanel />);

    await user.click(await screen.findByText('afp_d1'));
    await user.click(await screen.findByRole('button', { name: /cancel plan/i }));

    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    const dialog = confirmMock.mock.calls.at(-1)?.[0] as { title: string; body: string; danger: boolean };
    // The backend treats a dispatching claim as dispatched even before a
    // mission_id exists, so the copy must warn that work may be starting.
    expect(dialog.body).toContain('Work may already be starting');
    expect(dialog.body).not.toContain('No work has been started');
    expect(dialog.danger).toBe(true);
  });
});
