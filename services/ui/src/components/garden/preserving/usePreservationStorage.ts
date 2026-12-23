import { useEffect, useState, useCallback } from 'react';
import { storageGet, storageSet } from '../../../lib/storage';

/** Keys used in localStorage / Capacitor Preferences. */
const STORAGE_KEYS = {
  altitude: 'preservation.altitude_ft',
} as const;

/**
 * Safely read a stored value, returning a default if storage is blocked/unavailable.
 * Never throws; failures are logged and the default is returned.
 */
async function safeGet(key: string, defaultValue: string): Promise<string> {
  try {
    const value = await storageGet(key);
    return value ?? defaultValue;
  } catch (err) {
    console.warn(`[preservation storage] Failed to read ${key}:`, err);
    return defaultValue;
  }
}

/**
 * Safely write a value, swallowing errors if storage is blocked/unavailable.
 * Never throws.
 */
async function safeSet(key: string, value: string): Promise<void> {
  try {
    await storageSet(key, value);
  } catch (err) {
    console.warn(`[preservation storage] Failed to write ${key}:`, err);
  }
}

/** The altitude in feet kept on this device; null until someone entered it. Never a made-up 0. */
export function useDeviceAltitude(): [number | null, (ft: number) => Promise<void>] {
  const [altitude, setAltitude] = useState<number | null>(null);
  useEffect(() => {
    let mounted = true;
    void safeGet(STORAGE_KEYS.altitude, '').then((value) => {
      if (mounted && /^\d+$/.test(value)) setAltitude(Number(value));
    });
    return () => { mounted = false; };
  }, []);
  const save = useCallback(async (ft: number) => {
    setAltitude(ft);
    await safeSet(STORAGE_KEYS.altitude, String(ft));
  }, []);
  return [altitude, save];
}
