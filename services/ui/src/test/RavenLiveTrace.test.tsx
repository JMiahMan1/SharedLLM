import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import RavenLiveTrace from '../components/settings/RavenLiveTrace';
import { FakeWebSocket } from '../test/fakes/FakeWebSocket';

vi.mock('../services/api', () => ({
  api: {
    getMissionLogs: vi.fn(),
    getRavenMission: vi.fn(),
  },
}));

vi.mock('../lib/storage', () => ({
  storageGetSync: vi.fn(() => 'test-token'),
}));

vi.mock('../lib/serverUrl', () => ({
  gatewaySocketUrl: vi.fn((path: string) => `ws://test${path}`),
}));

const { api } = await import('../services/api');

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('WebSocket', FakeWebSocket);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('RavenLiveTrace', () => {
  it('shows the source label when logs have a source', async () => {
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      logs: [{ type: 'system', data: 'hello' }],
      source: 'full',
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: 'done',
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.getByText('Full record')).toBeInTheDocument();
    });
  });

  it('shows an amber error line on fetch failure', async () => {
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockRejectedValue({
      response: { status: 500 },
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: 'done',
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.getByText(/Can't reach the server/)).toBeInTheDocument();
    });
  });

  it('shows the missing-mission message on 403/404', async () => {
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockRejectedValue({
      response: { status: 404 },
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: 'done',
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.getByText('This mission no longer exists or isn\'t yours.')).toBeInTheDocument();
    });
  });

  it('finishing a mission does not call onStop', async () => {
    const onStop = vi.fn();
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      logs: [],
      source: 'full',
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: 'done',
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} onStop={onStop} />);

    await waitFor(() => {
      expect(screen.getByText('Full record')).toBeInTheDocument();
    });

    vi.useFakeTimers();
    // Advance past the first poll; no further polls fire because the mission is finished.
    vi.advanceTimersByTime(5000);

    expect(onStop).not.toHaveBeenCalled();
  });

  it('a 404 from getRavenMission shows the message and stops polling', async () => {
    // Both calls reject with 404 so the error message persists after the
    // WebSocket close fallback triggers fetchHttpLogs().
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockRejectedValue({
      response: { status: 404 },
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockRejectedValue({
      response: { status: 404 },
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.getByText('This mission no longer exists or isn\'t yours.')).toBeInTheDocument();
    });

    vi.useFakeTimers();
    // Advance 10 s — no further calls should happen after the 404 stops the poll.
    vi.advanceTimersByTime(10000);

    expect(api.getRavenMission).toHaveBeenCalledTimes(1);
  });

  it('shows no source label when source is undefined', async () => {
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      logs: [],
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: null,
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.queryByText('Full record')).not.toBeInTheDocument();
      expect(screen.queryByText('Live')).not.toBeInTheDocument();
      expect(screen.queryByText('Summary only (full record not saved)')).not.toBeInTheDocument();
    });
  });
});
