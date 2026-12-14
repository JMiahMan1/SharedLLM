import { useEffect, useState } from 'react';
import { Capacitor } from '@capacitor/core';
import { Geolocation } from '@capacitor/geolocation';

export interface NavPosition {
  lat: number;
  lon: number;
  accuracy: number;
  speed: number | null;
  heading: number | null;
  at: number;
}

interface NavPositionState {
  position: NavPosition | null;
  error: string | null;
}

/** High-accuracy fixes belong to navigation only, so no watch outlives it. */
export function useNavPosition(active: boolean): NavPositionState {
  const [position, setPosition] = useState<NavPosition | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let nativeWatch: string | null = null;
    let browserWatch: number | null = null;

    const update = (next: {
      coords: { latitude: number; longitude: number; accuracy: number; speed?: number | null; heading?: number | null };
      timestamp: number;
    }) => {
      if (stopped) return;
      setPosition({
        lat: next.coords.latitude,
        lon: next.coords.longitude,
        accuracy: next.coords.accuracy,
        speed: next.coords.speed ?? null,
        heading: next.coords.heading ?? null,
        at: next.timestamp,
      });
      setError(null);
    };
    const fail = (message: string) => {
      if (!stopped) setError(message);
    };
    const options: PositionOptions = { enableHighAccuracy: true, timeout: 20_000, maximumAge: 0 };

    if (Capacitor.isNativePlatform()) {
      void Geolocation.watchPosition(options, (next, watchError) => {
        if (next) update(next);
        if (watchError) fail(watchError.message);
      }).then((id) => {
        if (stopped) void Geolocation.clearWatch({ id });
        else nativeWatch = id;
      }).catch((watchError: unknown) => {
        fail(watchError instanceof Error ? watchError.message : 'Could not watch your location.');
      });
    } else if (navigator.geolocation) {
      browserWatch = navigator.geolocation.watchPosition(update, (watchError) => fail(watchError.message), options);
    } else {
      fail('Location is not available on this device.');
    }

    return () => {
      stopped = true;
      if (nativeWatch !== null) void Geolocation.clearWatch({ id: nativeWatch });
      if (browserWatch !== null) navigator.geolocation.clearWatch(browserWatch);
    };
  }, [active]);

  return { position: active ? position : null, error: active ? error : null };
}
