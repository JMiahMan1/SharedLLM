import { useEffect, useState, useCallback } from 'react';
import { storageGet, storageSet } from '../../../lib/storage';

/** Keys used in localStorage / Capacitor Preferences. */
const STORAGE_KEYS = {
  altitude: 'preservation.altitude_ft',
  unitSystem: 'preservation.unit_system', // 'imperial' | 'metric'
} as const;

export type UnitSystem = 'imperial' | 'metric';

/**
 * Safely read a stored value, returning a default if storage is blocked/unavailable.
 * Never throws -- failures are logged and the default is returned.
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

/**
 * Hook for reading/writing the user's preferred altitude (feet).
 * Defaults to 0 ft.
 */
export function usePreservationAltitude(): [number, (ft: number) => Promise<void>] {
  const [altitude, setAltitudeState] = useState<number>(0);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let mounted = true;
    safeGet(STORAGE_KEYS.altitude, '0').then((value) => {
      if (mounted) {
        const parsed = Math.max(0, Math.min(10000, parseInt(value, 10) || 0));
        setAltitudeState(parsed);
        setLoaded(true);
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  const setAltitude = useCallback(async (ft: number) => {
    const clamped = Math.max(0, Math.min(10000, Math.round(ft)));
    setAltitudeState(clamped);
    await safeSet(STORAGE_KEYS.altitude, String(clamped));
  }, []);

  return [loaded ? altitude : 0, setAltitude];
}

/**
 * Hook for reading/writing the user's preferred unit system.
 * Defaults to 'imperial' (cups, pounds, oz, ft).
 */
export function usePreservationUnits(): [UnitSystem, (system: UnitSystem) => Promise<void>] {
  const [units, setUnitsState] = useState<UnitSystem>('imperial');
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let mounted = true;
    safeGet(STORAGE_KEYS.unitSystem, 'imperial').then((value) => {
      if (mounted) {
        const parsed = value === 'metric' ? 'metric' : 'imperial';
        setUnitsState(parsed);
        setLoaded(true);
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  const setUnits = useCallback(async (system: UnitSystem) => {
    setUnitsState(system);
    await safeSet(STORAGE_KEYS.unitSystem, system);
  }, []);

  return [loaded ? units : 'imperial', setUnits];
}

/** Convert grams to ounces. */
export function gramsToOz(g: number): number {
  return g / 28.3495;
}

/** Convert ounces to grams. */
export function ozToGrams(oz: number): number {
  return oz * 28.3495;
}

/** Convert grams to pounds + ounces string (e.g., "2 lb 3.5 oz"). */
export function gramsToLbOz(g: number): string {
  const totalOz = gramsToOz(g);
  const lb = Math.floor(totalOz / 16);
  const oz = totalOz % 16;
  if (lb > 0) {
    return `${lb} lb ${oz.toFixed(1)} oz`;
  }
  return `${oz.toFixed(1)} oz`;
}

/** Convert pounds to grams. */
export function lbToGrams(lb: number): number {
  return lb * 453.592;
}

/** Format a weight for display based on unit system. */
export function formatWeight(value: number, unitSystem: UnitSystem, inputUnit: 'g' | 'lb' | 'oz' = 'g'): string {
  if (unitSystem === 'metric') {
    return `${value.toFixed(inputUnit === 'g' ? 0 : 1)} g`;
  }
  if (inputUnit === 'g') {
    return gramsToLbOz(value);
  }
  if (inputUnit === 'oz') {
    const lb = Math.floor(value / 16);
    const oz = value % 16;
    if (lb > 0) return `${lb} lb ${oz.toFixed(1)} oz`;
    return `${oz.toFixed(1)} oz`;
  }
  // inputUnit === 'lb'
  const wholeLb = Math.floor(value);
  const oz = (value - wholeLb) * 16;
  if (oz > 0) return `${wholeLb} lb ${oz.toFixed(1)} oz`;
  return `${wholeLb} lb`;
}

/** Parse a weight string in the current unit system to grams. */
export function parseWeightToGrams(value: string, unitSystem: UnitSystem): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;

  if (unitSystem === 'metric') {
    const num = parseFloat(trimmed.replace(/[^\d.]/g, ''));
    return isNaN(num) ? null : num;
  }

  // Imperial: could be "2 lb 3.5 oz", "3.5 oz", "2.5 lb", or just a number (assume lb)
  const lbMatch = trimmed.match(/(\d+(?:\.\d+)?)\s*lb/i);
  const ozMatch = trimmed.match(/(\d+(?:\.\d+)?)\s*oz/i);
  const plainMatch = trimmed.match(/^(\d+(?:\.\d+)?)$/);

  if (lbMatch || ozMatch) {
    const lb = lbMatch ? parseFloat(lbMatch[1]) : 0;
    const oz = ozMatch ? parseFloat(ozMatch[1]) : 0;
    return lbToGrams(lb) + ozToGrams(oz);
  }

  if (plainMatch) {
    // Bare number: assume pounds
    return lbToGrams(parseFloat(plainMatch[1]));
  }

  return null;
}