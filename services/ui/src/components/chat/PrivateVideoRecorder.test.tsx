import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import PrivateVideoRecorder from './PrivateVideoRecorder';

const platform = vi.hoisted(() => ({ native: false }));
const requestMicrophone = vi.hoisted(() => vi.fn(async () => ({ granted: true })));

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    isNativePlatform: () => platform.native,
    getPlatform: () => (platform.native ? 'android' : 'web'),
  },
  registerPlugin: () => ({}),
}));

vi.mock('../../plugins/jarvisAssist', () => ({
  JarvisAssist: {
    requestMicrophone,
  },
}));

function makeStream(hasAudio: boolean): MediaStream {
  const videoTrack = { stop: vi.fn(), kind: 'video' } as unknown as MediaStreamTrack;
  const audioTrack = { stop: vi.fn(), kind: 'audio' } as unknown as MediaStreamTrack;
  return {
    getTracks: () => (hasAudio ? [videoTrack, audioTrack] : [videoTrack]),
    getAudioTracks: () => (hasAudio ? [audioTrack] : []),
    getVideoTracks: () => [videoTrack],
  } as unknown as MediaStream;
}

class MockMediaRecorder {
  static isTypeSupported = vi.fn(() => true);
  state: 'inactive' | 'recording' = 'inactive';
  mimeType = 'video/webm;codecs=vp8,opus';
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;

  start() {
    this.state = 'recording';
  }

  stop() {
    this.state = 'inactive';
    this.ondataavailable?.({ data: new Blob([new Uint8Array([1, 2, 3])], { type: 'video/webm' }) });
    this.onstop?.();
  }
}

const originalMediaRecorder = window.MediaRecorder;

function setGetUserMedia(getUserMedia: MediaDevices['getUserMedia']) {
  vi.spyOn(navigator.mediaDevices, 'getUserMedia').mockImplementation(getUserMedia);
}

beforeEach(() => {
  platform.native = false;
  requestMicrophone.mockReset();
  requestMicrophone.mockResolvedValue({ granted: true });
  (window as unknown as { MediaRecorder: unknown }).MediaRecorder = MockMediaRecorder;
  Object.defineProperty(HTMLMediaElement.prototype, 'srcObject', { configurable: true, writable: true, value: null });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('maybe');
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});

afterEach(() => {
  (window as unknown as { MediaRecorder: unknown }).MediaRecorder = originalMediaRecorder;
  vi.restoreAllMocks();
});

describe('PrivateVideoRecorder', () => {
  it('shows a clear warning when microphone is refused and records hasAudio: false', async () => {
    const getUserMedia = vi.fn(async (constraints: MediaStreamConstraints) => {
      if (constraints.audio) throw new DOMException('Permission denied', 'NotAllowedError');
      return makeStream(false);
    });
    setGetUserMedia(getUserMedia as unknown as MediaDevices['getUserMedia']);

    const onSend = vi.fn<(payload: unknown) => Promise<void>>(async () => undefined);
    render(<PrivateVideoRecorder onSend={onSend} onClose={vi.fn()} />);

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const warning = screen.getByTestId('private-recorder-no-sound');
    expect(warning.textContent).toContain('Microphone is off: this video will have no sound');
    expect(screen.getByTestId('private-recorder-retry-mic')).toBeTruthy();

    fireEvent.click(screen.getByTestId('private-recorder-record'));
    fireEvent.click(screen.getByTestId('private-recorder-stop'));

    expect(screen.getByTestId('private-recorder-no-sound-badge').textContent).toContain('No sound');
    await act(async () => {
      fireEvent.click(screen.getByTestId('private-recorder-send'));
    });

    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0][0]).toMatchObject({ hasAudio: false });
  });

  it('shows no warning and records hasAudio: true when audio track is present', async () => {
    const getUserMedia = vi.fn(async () => makeStream(true));
    setGetUserMedia(getUserMedia as unknown as MediaDevices['getUserMedia']);

    const onSend = vi.fn<(payload: unknown) => Promise<void>>(async () => undefined);
    render(<PrivateVideoRecorder onSend={onSend} onClose={vi.fn()} />);

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.queryByTestId('private-recorder-no-sound')).toBeNull();

    fireEvent.click(screen.getByTestId('private-recorder-record'));
    fireEvent.click(screen.getByTestId('private-recorder-stop'));

    expect(screen.queryByTestId('private-recorder-no-sound-badge')).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByTestId('private-recorder-send'));
    });

    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0][0]).toMatchObject({ hasAudio: true });
  });

  it('requests RECORD_AUDIO via Capacitor before calling getUserMedia on Android', async () => {
    platform.native = true;
    const order: string[] = [];
    requestMicrophone.mockImplementation(async () => {
      order.push('requestMicrophone');
      return { granted: true };
    });
    const getUserMedia = vi.fn(async () => {
      order.push('getUserMedia');
      return makeStream(true);
    });
    setGetUserMedia(getUserMedia as unknown as MediaDevices['getUserMedia']);

    render(<PrivateVideoRecorder onSend={vi.fn()} onClose={vi.fn()} />);

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(order).toEqual(['requestMicrophone', 'getUserMedia']);
  });
});
