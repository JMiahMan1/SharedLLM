import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import RavenMissionDetail from './RavenMissionDetail';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

vi.mock('../ui/confirmDialog', () => ({ confirmDialog: vi.fn(async () => true) }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

const mission = (over: Record<string, unknown>) => ({
  id: 21,
  mission_type: 'user_task',
  priority: 1,
  status: 'completed',
  progress: 100,
  created_at: '2026-05-15T10:00:00Z',
  proposed_mission: 'Tidy the workspace',
  ...over,
});

describe('RavenMissionDetail', () => {
  it('fetches no workspace file until Preview is pressed', async () => {
    const rawCalls: string[] = [];
    server.use(
      http.get('/api/raven/missions/:id', () => HttpResponse.json(mission({ id: 21, status: 'completed', workspace_id: 'ws1' }))),
      http.post('/api/workspaces/files/list', () => HttpResponse.json({
        status: 'SUCCESS',
        entries: [
          { path: 'notes/a.txt', name: 'a.txt', is_dir: false, size: 10 },
          { path: 'img/pixel.png', name: 'pixel.png', is_dir: false, size: 1024 },
        ],
      })),
      http.post('/api/workspaces/files/raw', async ({ request }) => {
        const body = (await request.json().catch(() => null)) as { relative_path?: string } | null;
        rawCalls.push(body?.relative_path ?? '');
        return new HttpResponse(new Blob(['x'], { type: 'image/png' }), { headers: { 'Content-Type': 'image/png' } });
      }),
    );
    renderWithProviders(<RavenMissionDetail missionId={21} onClose={() => {}} />);

    // The small image auto-previews; the text file is only fetched on Preview.
    await waitFor(() => expect(rawCalls).toEqual(['img/pixel.png']));
    expect(screen.getByText('pixel.png')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', { name: /preview/i })[0]);
    await waitFor(() => expect(rawCalls).toContain('notes/a.txt'));
  });
});
