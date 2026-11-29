import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import RavenLiveTrace from '../components/settings/RavenLiveTrace';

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
      expect(screen.getByText('full')).toBeInTheDocument();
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
      expect(screen.getByText(/Failed to fetch logs/)).toBeInTheDocument();
    });
  });

  it('shows access denied on 403/404', async () => {
    (api.getMissionLogs as unknown as ReturnType<typeof vi.fn>).mockRejectedValue({
      response: { status: 403 },
    });
    (api.getRavenMission as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      status: 'completed',
      result: 'done',
    });

    render(<RavenLiveTrace isOpen={true} onClose={() => {}} missionId={42} />);

    await waitFor(() => {
      expect(screen.getByText(/Access denied/)).toBeInTheDocument();
    });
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
      expect(screen.queryByText('full')).not.toBeInTheDocument();
      expect(screen.queryByText('live')).not.toBeInTheDocument();
      expect(screen.queryByText('summary')).not.toBeInTheDocument();
    });
  });
});
