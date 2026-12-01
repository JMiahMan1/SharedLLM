import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkspaceLiveMissionPanel from '../components/workspace/WorkspaceLiveMissionPanel';

vi.mock('../services/api', () => ({
  api: {
    getWorkspaceMissions: vi.fn(),
    getRavenMission: vi.fn(),
    pauseRavenMission: vi.fn(),
    resumeRavenMission: vi.fn(),
    cancelRavenMission: vi.fn(),
    steerRavenMission: vi.fn(),
  },
}));

const { api } = await import('../services/api');

beforeEach(() => {
  vi.clearAllMocks();
  (api.getWorkspaceMissions as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([
    { id: 7, mission_type: 'user_task', status: 'executing', progress: 42, proposed_mission: 'Do work', output_log: JSON.stringify([{ type: 'system', data: 'step one' }]), sections_total: 3, sections_answered: 1 },
  ]);
  (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
    id: 7,
    mission_type: 'user_task',
    status: 'executing',
    progress: 42,
    proposed_mission: 'Do work',
    output_log: JSON.stringify([{ type: 'system', data: 'step one' }]),
    sections_total: 3,
    sections_answered: 1,
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('WorkspaceLiveMissionPanel', () => {
  it('displays active mission steps/progress and Pause/Stop controls', async () => {
    render(<WorkspaceLiveMissionPanel workspaceId="ws-1" />);
    await waitFor(() => {
      expect(screen.getByText(/step one/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Sections: 1 \/ 3/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Pause/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Stop/i })).toBeInTheDocument();
  });

  it('submitting guidance calls steerRavenMission and clears input / shows feedback', async () => {
    const user = userEvent.setup();
    (api.steerRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({ status: 'SUCCESS', message: 'ok' });
    render(<WorkspaceLiveMissionPanel workspaceId="ws-1" />);
    await waitFor(() => {
      expect(screen.getByTestId('steer-input')).toBeInTheDocument();
    });
    const input = screen.getByTestId('steer-input') as HTMLInputElement;
    await user.type(input, 'focus tests');
    expect(input.value).toBe('focus tests');
    await user.click(screen.getByTestId('steer-submit'));
    await waitFor(() => {
      expect(api.steerRavenMission).toHaveBeenCalledWith(7, 'focus tests');
    });
    await waitFor(() => {
      expect(input.value).toBe('');
    });
    await waitFor(() => {
      expect(screen.getByTestId('steer-feedback')).toHaveTextContent('Guidance sent');
    });
  });

  it('is disabled/hidden on completed missions', async () => {
    (api.getWorkspaceMissions as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([
      { id: 7, mission_type: 'user_task', status: 'completed', progress: 100, proposed_mission: 'Do work', output_log: '[]' },
    ]);
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      id: 7,
      mission_type: 'user_task',
      status: 'completed',
      progress: 100,
      proposed_mission: 'Do work',
      output_log: '[]',
    });
    render(<WorkspaceLiveMissionPanel workspaceId="ws-1" />);
    await waitFor(() => {
      expect(screen.getByText('Mission finished.')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('steer-input')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Pause/i })).not.toBeInTheDocument();
  });
});
