import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useVoiceAssistant } from './useVoiceAssistant';

const stopTrack = vi.fn();
const closeContext = vi.fn(async () => undefined);
const stream = {
  getTracks: () => [{ stop: stopTrack }],
} as unknown as MediaStream;

beforeEach(() => {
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
});
