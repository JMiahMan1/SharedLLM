import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const recorder = vi.hoisted(() => ({
  state: { recording: false, secondsLeft: 0, start: vi.fn(), stop: vi.fn() },
  handlers: { onRecorded: vi.fn(), onError: vi.fn() } as {
    onRecorded: (blob: Blob) => void;
    onError: (reason: string) => void;
  },
}));
vi.mock('../../hooks/useAudioRecorder', () => ({
  useAudioRecorder: (handlers: { onRecorded: (blob: Blob) => void; onError: (reason: string) => void }) => {
    recorder.handlers = handlers;
    return recorder.state;
  },
}));
const api = vi.hoisted(() => ({
  getFamily: vi.fn(),
  getWakeVoiceSummary: vi.fn(),
  listWakeVoiceClips: vi.fn(),
  addWakeVoiceRecording: vi.fn(),
  deleteWakeVoicePerson: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api }));
vi.mock('../../lib/audioWav', () => ({
  blobToWav16kMono: vi.fn(async () => new Blob(['wav'], { type: 'audio/wav' })),
  blobToBase64: vi.fn(async () => 'AAAA'),
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import WakeVoiceRecorderPanel from './WakeVoiceRecorderPanel';

const summary = {
  counts: { robin: { normal: 3, quiet: 1 } },
  seconds: { household: 12 },
  targets: { normal: 20, quiet: 10, excited: 10, far: 10, natural: 10, household_seconds: 150 },
  retention_days: 30,
  max_clips_per_person: 500,
};

const draw = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <WakeVoiceRecorderPanel />
    </QueryClientProvider>,
  );

describe('WakeVoiceRecorderPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    recorder.state = { recording: false, secondsLeft: 0, start: vi.fn(), stop: vi.fn() };
    api.getFamily.mockResolvedValue([
      { username: 'robin', display_name: 'Robin', family_role: 'child', is_minor: true, is_admin: false },
      { username: 'casey', display_name: 'Casey', family_role: 'adult_child', is_minor: false, is_admin: false },
    ]);
    api.getWakeVoiceSummary.mockResolvedValue(summary);
    api.listWakeVoiceClips.mockResolvedValue([]);
    api.addWakeVoiceRecording.mockResolvedValue({ clips: [] });
    URL.createObjectURL = vi.fn(() => 'blob:take');
    URL.revokeObjectURL = vi.fn();
  });

  it('picks a person, shows the running count against the target, and records 2.5 s', async () => {
    draw();
    const person = await screen.findByTestId('wake-voice-person');
    await waitFor(() => expect(person).toHaveValue('robin'));
    expect(screen.getByTestId('wake-voice-count')).toHaveTextContent('3 / 20');
    expect(screen.getByTestId('wake-voice-prompt')).toHaveTextContent('Say: Hey Jarvis');
    await userEvent.click(screen.getByTestId('wake-voice-record'));
    expect(recorder.state.start).toHaveBeenCalledWith(2.5);
  });

  it('changes style and reads that style\'s count', async () => {
    draw();
    await screen.findByTestId('wake-voice-style');
    await userEvent.selectOptions(screen.getByTestId('wake-voice-style'), 'quiet');
    await waitFor(() => expect(screen.getByTestId('wake-voice-count')).toHaveTextContent('1 / 10'));
  });

  it('household mode records 60 s and counts its seconds', async () => {
    draw();
    await userEvent.selectOptions(await screen.findByTestId('wake-voice-style'), 'household');
    expect(screen.getByTestId('wake-voice-count')).toHaveTextContent('12 s of 150 s');
    await userEvent.click(screen.getByTestId('wake-voice-record'));
    expect(recorder.state.start).toHaveBeenCalledWith(60);
  });

  it('a take can be played, kept (as 16 kHz WAV) or discarded', async () => {
    draw();
    await screen.findByTestId('wake-voice-record');
    await act(async () => {
      recorder.handlers.onRecorded(new Blob(['take'], { type: 'audio/webm' }));
    });
    expect(await screen.findByTestId('wake-voice-playback')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('wake-voice-keep'));
    await waitFor(() => expect(api.addWakeVoiceRecording).toHaveBeenCalledWith({
      person: 'robin', style: 'normal', audio_b64: 'AAAA', room: '', device: 'browser',
    }));
    await waitFor(() => expect(screen.queryByTestId('wake-voice-take')).not.toBeInTheDocument());
  });

  it('discarding a take never uploads it', async () => {
    draw();
    await screen.findByTestId('wake-voice-record');
    await act(async () => {
      recorder.handlers.onRecorded(new Blob(['take'], { type: 'audio/webm' }));
    });
    await userEvent.click(await screen.findByTestId('wake-voice-discard'));
    expect(api.addWakeVoiceRecording).not.toHaveBeenCalled();
    expect(screen.queryByTestId('wake-voice-take')).not.toBeInTheDocument();
  });
});
