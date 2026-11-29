import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import JarvisLab from './JarvisLab';
import RavenAuditLog from '../components/settings/RavenAuditLog';
import { renderWithProviders } from '../test/render';
import { server } from '../test/setup';

const realMatchMedia = window.matchMedia;

// jsdom ships no matchMedia, and the launch box reads `(pointer: coarse)`.
afterEach(() => {
  window.matchMedia = realMatchMedia;
});

const mission = (over: Record<string, unknown>) => ({
  id: 7, mission_type: 'user_task', priority: 1, status: 'completed', progress: 100,
  created_at: '2026-10-15T10:00:00Z', proposed_mission: 'Tidy the workspace', ...over,
});

// The list row carries no log; the full mission (by id) does.
const LOG = JSON.stringify([
  { type: 'action', data: 'WorkspaceShellRequest', timestamp: 1792100000 },
  { type: 'action_payload', data: '{"cmd":"ls"}', timestamp: 1792100001 },
  { type: 'result_success', data: 'listed 3 files', timestamp: 1792100002 },
]);

describe('JarvisLab page', () => {
  it('runs the smoke test and shows raw output', async () => {
    renderWithProviders(<JarvisLab />);

    fireEvent.click(screen.getByText('Tests'));
    fireEvent.click(await screen.findByText('Run Smoke Test'));

    expect(await screen.findByText(/PASS: health/)).toBeInTheDocument();
  });

  it('filters by the statuses missions really have, including queued', async () => {
    server.use(http.get('/api/raven/missions', () => HttpResponse.json([
      mission({ id: 1, status: 'queued', proposed_mission: 'Waiting job' }),
      mission({ id: 2, status: 'completed', proposed_mission: 'Done job' }),
    ])));
    renderWithProviders(<JarvisLab />);

    expect(await screen.findByText('Done job')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /queued \(1\)/ }));
    expect(screen.getByText('Waiting job')).toBeInTheDocument();
    expect(screen.queryByText('Done job')).not.toBeInTheDocument();
  });

  it('opens a mission and shows its log loaded by id', async () => {
    server.use(
      http.get('/api/raven/missions', () => HttpResponse.json([mission({})])),
      http.get('/api/raven/missions/:id', () => HttpResponse.json(mission({ output_log: LOG, result: 'All tidy' }))),
    );
    renderWithProviders(<JarvisLab />);

    fireEvent.click(await screen.findByRole('button', { name: /inspect & refine/i }));
    const dialog = await screen.findByRole('dialog', { name: 'Mission #7' });
    expect(await within(dialog).findByText('listed 3 files')).toBeInTheDocument();
    expect(within(dialog).getByText('All tidy')).toBeInTheDocument();
    // The summary timeline leaves tool payloads out.
    expect(within(dialog).queryByText('{"cmd":"ls"}')).not.toBeInTheDocument();
  });

  it('offers Resume for a paused mission and Cancel rather than Delete for a queued one', async () => {
    server.use(http.get('/api/raven/missions', () => HttpResponse.json([
      mission({ id: 3, status: 'paused', proposed_mission: 'Paused job' }),
      mission({ id: 4, status: 'queued', proposed_mission: 'Waiting job' }),
    ])));
    renderWithProviders(<JarvisLab />);

    fireEvent.click(await screen.findByText('Paused job'));

    // Paused: the way forward is Resume (Stop ends it); not Pause - a paused
    // mission is not mid-flight - and not Delete - it is a live state.
    expect(screen.getByRole('button', { name: /resume/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /stop/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument();

    fireEvent.click(await screen.findByText('Waiting job'));

    // Queued: Cancel (which cleans the queued job up), never Delete.
    expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it('adds a newline on Enter under a coarse pointer instead of dispatching', async () => {
    window.matchMedia = vi.fn().mockReturnValue({
      matches: true,
      media: '(pointer: coarse)',
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }) as unknown as typeof window.matchMedia;

    renderWithProviders(<JarvisLab />);

    const box = screen.getByLabelText('Mission') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'First line' } });
    box.setSelectionRange(10, 10);
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(box.value).toBe('First line\n');
  });

  it('dispatches the mission and opens its live trace', async () => {
    let posted: { query?: string } | null = null;
    server.use(
      http.post('/api/raven/missions', async ({ request }) => {
        posted = (await request.json()) as { query?: string };
        return HttpResponse.json({
          status: 'SUCCESS',
          mission: { id: 9, mission_type: 'user_task', status: 'queued', progress: 0, created_at: '2026-05-15T00:00:00Z', proposed_mission: 'test' },
        });
      }),
      http.get('/api/raven/missions/:id', () => HttpResponse.json({ id: 9, status: 'queued', output_log: '[]' })),
      http.get('/api/raven/missions/:id/logs', () => HttpResponse.json({ logs: [] })),
    );
    renderWithProviders(<JarvisLab />);

    fireEvent.change(screen.getByLabelText('Mission'), { target: { value: 'Check the geo service' } });
    fireEvent.click(screen.getByRole('button', { name: /dispatch/i }));

    await waitFor(() => expect(posted).toMatchObject({ query: 'Check the geo service' }));
    expect(await screen.findByText(/Mission #9 \(live\)/)).toBeInTheDocument();
  });

  it('narrows the mission list with the search box', async () => {
    server.use(http.get('/api/raven/missions', () => HttpResponse.json([
      mission({ id: 1, status: 'completed', proposed_mission: 'Tidy the workspace' }),
      mission({ id: 2, status: 'completed', proposed_mission: 'Audit the dependencies' }),
    ])));
    renderWithProviders(<JarvisLab />);
    expect(await screen.findByText('Tidy the workspace')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Search missions'), { target: { value: 'Audit' } });

    expect(screen.getByText('Audit the dependencies')).toBeInTheDocument();
    expect(screen.queryByText('Tidy the workspace')).not.toBeInTheDocument();
  });

  it('opens the mission named by ?mission= in the detail', async () => {
    server.use(
      http.get('/api/raven/missions', () => HttpResponse.json([mission({ id: 5, status: 'completed', proposed_mission: 'Deep job' })])),
      http.get('/api/raven/missions/:id', () => HttpResponse.json(mission({ id: 5, status: 'completed', proposed_mission: 'Deep job', output_log: LOG }))),
    );
    renderWithProviders(<JarvisLab />, { route: '/lab?tab=missions&mission=5' });

    const dialog = await screen.findByRole('dialog', { name: 'Mission #5' });
    expect(await within(dialog).findByText('listed 3 files')).toBeInTheDocument();
  });

  it('hides the refine box while the mission is executing', async () => {
    server.use(
      http.get('/api/raven/missions', () => HttpResponse.json([mission({ id: 8, status: 'executing', proposed_mission: 'Running job' })])),
      http.get('/api/raven/missions/:id', () => HttpResponse.json(mission({ id: 8, status: 'executing', proposed_mission: 'Running job', output_log: '[]' }))),
    );
    renderWithProviders(<JarvisLab />);

    fireEvent.click(await screen.findByRole('button', { name: /inspect/i }));
    const dialog = await screen.findByRole('dialog', { name: 'Mission #8' });

    expect(await within(dialog).findByText('Refine is available once the mission finishes or is stopped.')).toBeInTheDocument();
    expect(within(dialog).queryByLabelText('Follow-up instructions')).toBeNull();
  });
});

describe('RavenAuditLog', () => {
  it('shows the selected mission\'s full log, fetched by id', async () => {
    server.use(
      http.get('/api/admin/raven/queue', () => HttpResponse.json([mission({ output_log: null })])),
      http.get('/api/raven/missions/:id', () => HttpResponse.json(mission({ output_log: LOG }))),
    );
    renderWithProviders(<RavenAuditLog isOpen onClose={() => {}} />);

    fireEvent.click(await screen.findByText(/#7/));
    await waitFor(() => expect(screen.getByText('listed 3 files')).toBeInTheDocument());
    expect(screen.getByText('{"cmd":"ls"}')).toBeInTheDocument();
  });
});
