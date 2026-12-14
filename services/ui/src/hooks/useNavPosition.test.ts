import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useNavPosition } from './useNavPosition';

const mocks = vi.hoisted(() => ({
  native: false,
  nativeWatch: vi.fn(),
  nativeClear: vi.fn(),
}));

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => mocks.native },
}));

vi.mock('@capacitor/geolocation', () => ({
  Geolocation: { watchPosition: mocks.nativeWatch, clearWatch: mocks.nativeClear },
}));

const fix = {
  coords: {
    latitude: 33.42,
    longitude: -111.93,
    accuracy: 8,
    speed: 4,
    heading: 90,
    altitude: null,
    altitudeAccuracy: null,
  },
  timestamp: 1234,
} as GeolocationPosition;

describe('useNavPosition', () => {
  beforeEach(() => {
    mocks.native = false;
    mocks.nativeWatch.mockReset();
    mocks.nativeClear.mockReset();
    mocks.nativeClear.mockResolvedValue(undefined);
  });

  it('watches natively only while active and clears the native watch', async () => {
    mocks.native = true;
    let callback: ((position: GeolocationPosition | null, error?: { message: string } | null) => void) | undefined;
    mocks.nativeWatch.mockImplementation((_options, next) => {
      callback = next;
      return Promise.resolve('watch-1');
    });
    const { result, rerender } = renderHook(({ active }) => useNavPosition(active), { initialProps: { active: false } });
    expect(mocks.nativeWatch).not.toHaveBeenCalled();

    rerender({ active: true });
    await waitFor(() => expect(mocks.nativeWatch).toHaveBeenCalledWith(
      expect.objectContaining({ enableHighAccuracy: true }),
      expect.any(Function),
    ));
    act(() => callback?.(fix, null));
    expect(result.current).toEqual({
      position: { lat: 33.42, lon: -111.93, accuracy: 8, speed: 4, heading: 90, at: 1234 },
      error: null,
    });

    rerender({ active: false });
    await waitFor(() => expect(mocks.nativeClear).toHaveBeenCalledWith({ id: 'watch-1' }));
    expect(result.current.position).toBeNull();
  });

  it('uses the browser watch and reports its errors', async () => {
    let callback: PositionCallback | undefined;
    let failure: PositionErrorCallback | undefined;
    const clearWatch = vi.fn();
    const watchPosition = vi.fn((next: PositionCallback, error: PositionErrorCallback) => {
      callback = next;
      failure = error;
      return 17;
    });
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { watchPosition, clearWatch } });
    const { result, unmount } = renderHook(() => useNavPosition(true));
    act(() => callback?.(fix));
    expect(result.current.position?.lat).toBe(33.42);
    act(() => failure?.({ message: 'Permission denied' } as GeolocationPositionError));
    expect(result.current.error).toBe('Permission denied');

    unmount();
    expect(clearWatch).toHaveBeenCalledWith(17);
  });
});
