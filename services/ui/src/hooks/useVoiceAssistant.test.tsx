import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useVoiceAssistant } from './useVoiceAssistant';

const stopTrack = vi.fn();
const closeContext = vi.fn(async () => undefined);
const stream = {
  getTracks: () => [{ stop: stopTrack }],
} as unknown as MediaStream;

const recognitions: FakeSpeechRecognition[] = [];

class FakeSpeechRecognition {
  continuous = false;
  interimResults = false;
  lang = '';
  onstart: (() => void) | null = null;
  onresult: ((event: SpeechRecognitionEvent) => void) | null = null;
  onerror: ((event: SpeechRecognitionErrorEvent) => void) | null = null;
  onend: (() => void) | null = null;

  constructor() {
    recognitions.push(this);
  }

  start() {
    this.onstart?.();
  }

  stop() {
    this.onend?.();
  }

  emit(transcripts: string[], resultIndex: number) {
    const results = transcripts.map((transcript) => [{ transcript }]);
    this.onresult?.({ resultIndex, results } as unknown as SpeechRecognitionEvent);
  }
}

beforeEach(() => {
  recognitions.length = 0;
  stopTrack.mockReset();
  closeContext.mockClear();
  (window.navigator as unknown as { mediaDevices: unknown }).mediaDevices = {
    getUserMedia: vi.fn(async () => stream),
  };
  vi.stubGlobal('AudioContext', class {
    close = closeContext;

    createAnalyser() {
      return {
        fftSize: 256,
        frequencyBinCount: 128,
        getByteFrequencyData: (data: Uint8Array) => data.fill(0),
      };
    }

    createMediaStreamSource() {
      return { connect: vi.fn() };
    }
  });
  vi.stubGlobal('requestAnimationFrame', vi.fn(() => 1));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('useVoiceAssistant microphone cleanup', () => {
  it('stops every capture track when audio visualization stops', async () => {
    const { result, unmount } = renderHook(() => useVoiceAssistant());
    await act(async () => {
      await result.current.startAudioVisualization(() => undefined);
    });

    act(() => result.current.stopAudioVisualization());

    expect(stopTrack).toHaveBeenCalledTimes(1);
    expect(closeContext).toHaveBeenCalledTimes(1);
    unmount();
  });

  it('stops a microphone that finishes opening after visualization was stopped', async () => {
    let resolveStream!: (value: MediaStream) => void;
    const pending = new Promise<MediaStream>((resolve) => {
      resolveStream = resolve;
    });
    vi.mocked(window.navigator.mediaDevices.getUserMedia).mockReturnValueOnce(pending);
    const { result, unmount } = renderHook(() => useVoiceAssistant());
    let opening = Promise.resolve();
    act(() => {
      opening = result.current.startAudioVisualization(() => undefined);
    });

    act(() => result.current.stopAudioVisualization());
    await act(async () => {
      resolveStream(stream);
      await opening;
    });

    expect(stopTrack).toHaveBeenCalledTimes(1);
    expect(closeContext).not.toHaveBeenCalled();
    unmount();
  });
});

describe('continuous speech recognition', () => {
  it('keeps earlier finalized phrases when a later phrase changes', async () => {
    vi.stubGlobal('SpeechRecognition', FakeSpeechRecognition);
    const { result } = renderHook(() => useVoiceAssistant());
    await act(async () => {
      result.current.activate();
      await Promise.resolve();
    });

    act(() => recognitions[0]!.emit(['hello '], 0));
    expect(result.current.state.transcript).toBe('hello ');

    act(() => recognitions[0]!.emit(['hello ', 'world'], 1));
    expect(result.current.state.transcript).toBe('hello world');

    act(() => result.current.deactivate());
  });
});
