import { Snowflake, Sun, Thermometer, Umbrella, Wind, type LucideIcon } from 'lucide-react';
import {
  parseLocalIsoTs,
  type MoonPhase,
  type WeatherDay,
  type WeatherResponse,
} from '../../lib/weather';
import type { StripItem } from './types';

export function prefers24Hour(): boolean {
  try {
    const resolved = new Intl.DateTimeFormat(undefined, { hour: 'numeric' }).resolvedOptions();
    return resolved.hourCycle === 'h23' || resolved.hourCycle === 'h24';
  } catch {
    return false;
  }
}

/** "12m ago" or "3h ago" for a cached forecast. */
export function formatAge(fetchedAtSec: number): string {
  const mins = Math.max(1, Math.round((Date.now() / 1000 - fetchedAtSec) / 60));
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  return `${hrs}h ago`;
}

export function formatVisibility(meters: number | null | undefined, system: string): string {
  if (meters == null || !Number.isFinite(meters)) return '-';
  if (system === 'metric') {
    const km = meters / 1000;
    return km >= 10 ? `${Math.round(km)} km` : `${km.toFixed(1)} km`;
  }
  const mi = meters / 1609.344;
  return mi >= 10 ? `${Math.round(mi)} mi` : `${mi.toFixed(1)} mi`;
}

export function moonForDay(day: WeatherDay | null | undefined): MoonPhase | undefined {
  if (!day?.moon_phase) return undefined;
  return {
    phase: day.moon_phase,
    illumination: day.moon_illumination ?? 50,
    age_days: day.moon_age_days ?? 0,
  };
}

export function moonForForecast(data: WeatherResponse): MoonPhase | undefined {
  const today = moonForDay(data.daily[0]);
  if (today) return today;
  if (!data.current.moon_phase) return undefined;
  return {
    phase: data.current.moon_phase,
    illumination: data.current.moon_illumination ?? 50,
    age_days: data.current.moon_age_days ?? 0,
  };
}

/** Which icon belongs on a planning hint ("Rain likely", "Best outdoor window"). */
export function hintIcon(hint: string): LucideIcon {
  const text = hint.toLowerCase();
  if (text.includes('snow') || text.includes('freeze') || text.includes('ice')) return Snowflake;
  if (text.includes('rain') || text.includes('precip') || text.includes('umbrella')) return Umbrella;
  if (text.includes('wind') || text.includes('breeze') || text.includes('gust')) return Wind;
  if (text.includes('jacket') || text.includes('heat')) return Thermometer;
  return Sun;
}

/** The next 24 hours with sunrise and sunset inserted in their real place. */
export function buildStripItems(data: WeatherResponse, nowTs: number): StripItem[] {
  const next24 = data.hourly.slice(0, 24);
  const start = next24[0]?.ts ?? nowTs;
  const end = (next24[next24.length - 1]?.ts ?? nowTs) + 3600;
  const items: StripItem[] = next24.map((hour) => ({ kind: 'hour', ts: hour.ts, hour }));
  for (const day of data.daily.slice(0, 2)) {
    const sunrise = parseLocalIsoTs(day.sunrise, data.utc_offset_seconds || 0);
    if (sunrise != null && sunrise >= start && sunrise <= end) {
      items.push({ kind: 'sun', ts: sunrise, event: 'sunrise' });
    }
    const sunset = parseLocalIsoTs(day.sunset, data.utc_offset_seconds || 0);
    if (sunset != null && sunset >= start && sunset <= end) {
      items.push({ kind: 'sun', ts: sunset, event: 'sunset' });
    }
  }
  items.sort((a, b) => a.ts - b.ts);
  return items;
}

/** "Saturday, November 3" for a forecast date, read without a time zone shift. */
export function dayFullLabel(date: string): string {
  const d = new Date(`${date}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return date;
  return d.toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

/** "9h 12m" of daylight. */
export function formatDaylight(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return '-';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.round((seconds % 3600) / 60);
  return `${hours}h ${minutes}m`;
}
