import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import WakeVoiceRetrainPanel from './WakeVoiceRetrainPanel';

const api = vi.hoisted(() => ({
  getFamily: vi.fn(),
  getWakeVoiceRetrainSatellites: vi.fn(),
  startWakeVoiceRetrain: vi.fn(),
  getWakeVoiceRetrainSession: vi.fn(),
  cancelWakeVoiceRetrain: vi.fn(),
}));

vi.mock('../../services/api', () => ({ api }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn(), __esModule: true } }));

function draw() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><WakeVoiceRetrainPanel /></QueryClientProvider>);
}

const SAT = {
  entry_id: 'sat-1',
  title: 'Kitchen Satellite',
  name: 'kitchen',
  area: 'Kitchen',
  connected: true,
  features: ['start_conversation', 'announce'],
  eligible: true,
  reason: '',
  session: null,
};

describe('WakeVoiceRetrainPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getFamily.mockResolvedValue([{ username: 'robin', display_name: 'Robin', is_minor: false }]);
    api.getWakeVoiceRetrainSatellites.mockResolvedValue([SAT]);
    api.getWakeVoiceRetrainSession.mockResolvedValue(null);
    api.startWakeVoiceRetrain.mockResolvedValue({
      session_id: 's1', satellite: 'sat-1', satellite_name: 'Kitchen Satellite', person: 'robin',
      requested_by: 'mom', state: 'capturing', detail: '', style: 'normal', takes_done: 0, takes_total: 10, takes: [],
    });
    api.cancelWakeVoiceRetrain.mockResolvedValue({
      session_id: 's1', satellite: 'sat-1', satellite_name: 'Kitchen Satellite', person: 'robin',
      requested_by: 'mom', state: 'cancelled', detail: 'cancelled from the settings page', style: '', takes_done: 2, takes_total: 10, takes: [],
    });
  });

  it('renders satellites and starts a session', async () => {
    draw();
    expect(await screen.findByTestId('wake-voice-retrain')).toBeInTheDocument();
    expect(await screen.findByRole('option', { name: /Kitchen Satellite/ })).toBeInTheDocument();
    const start = screen.getByTestId('wake-voice-retrain-start');
    await waitFor(() => expect(start).not.toBeDisabled());
    fireEvent.click(start);
    await waitFor(() => expect(api.startWakeVoiceRetrain).toHaveBeenCalledWith('sat-1', 'robin'));
  });

  it('shows progress and cancel for an active session', async () => {
    api.getWakeVoiceRetrainSession.mockResolvedValue({
      session_id: 's1', satellite: 'sat-1', satellite_name: 'Kitchen Satellite', person: 'robin',
      requested_by: 'mom', state: 'capturing', detail: '', style: 'normal', takes_done: 3, takes_total: 10,
      takes: [{ style: 'normal', index: 1, ok: true, seconds: 1.2 }],
    });
    draw();
    expect(await screen.findByTestId('wake-voice-retrain-progress')).toHaveTextContent('3 / 10 takes');
    const cancel = await screen.findByTestId('wake-voice-retrain-cancel');
    fireEvent.click(cancel);
    await waitFor(() => expect(api.cancelWakeVoiceRetrain).toHaveBeenCalledWith('sat-1'));
  });

  it('explains when no eligible satellite is available and shows fallback', async () => {
    api.getWakeVoiceRetrainSatellites.mockResolvedValue([{ ...SAT, eligible: false, reason: 'it is not connected' }]);
    draw();
    expect(await screen.findByTestId('wake-voice-retrain-ineligible')).toHaveTextContent('not connected');
    expect(screen.getByTestId('wake-voice-retrain-start')).toBeDisabled();
  });

  it('shows fallback when there are no satellites at all', async () => {
    api.getWakeVoiceRetrainSatellites.mockResolvedValue([]);
    draw();
    expect(await screen.findByTestId('wake-voice-retrain-empty')).toHaveTextContent('browser recorder above');
  });

  it('surfaces start errors', async () => {
    const toast = (await import('react-hot-toast')).default as any;
    api.startWakeVoiceRetrain.mockRejectedValue(new Error('boom'));
    draw();
    const start = await screen.findByTestId('wake-voice-retrain-start');
    await waitFor(() => expect(start).not.toBeDisabled());
    fireEvent.click(start);
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
  });
});
