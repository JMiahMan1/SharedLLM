/**
 * Settings > Alarms: how long this person snoozes, and the music their alarm
 * wakes them with.
 *
 * The numbers match Execution's own bounds (`services/common/alarm.py`), so the
 * form can refuse a bad value before the backend does. `music` is only a
 * fallback: an alarm whose content names a playlist/artist/song of its own uses
 * that instead.
 */

/** Execution's SNOOZE_MIN_MINUTES / SNOOZE_MAX_MINUTES. */
export const SNOOZE_MIN_MINUTES = 1;
export const SNOOZE_MAX_MINUTES = 120;
/** Execution's SNOOZE_DEFAULT_MINUTES, also what a person sees before choosing. */
export const SNOOZE_DEFAULT_MINUTES = 9;

export interface AlarmMusic {
  playlist?: string;
  artist?: string;
  query?: string;
}

export interface AlarmSettings {
  default_snooze_minutes: number;
  music: AlarmMusic;
  /** Present when the settings belong to someone else (a minor, set by their parents). */
  username?: string;
  managed_by_parent?: boolean;
  can_change?: boolean;
}

const MUSIC_KEYS = ['playlist', 'artist', 'query'] as const;

/** Whether `minutes` is a length Execution will accept. */
export function validSnoozeMinutes(minutes: number): boolean {
  return Number.isInteger(minutes) && minutes >= SNOOZE_MIN_MINUTES && minutes <= SNOOZE_MAX_MINUTES;
}

/** Read one settings answer: never throws, and never invents a length outside the bounds. */
export function alarmSettings(value: unknown): AlarmSettings {
  const o = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;
  const settings = (o.settings && typeof o.settings === 'object' ? o.settings : o) as Record<string, unknown>;
  const raw = settings.default_snooze_minutes;
  const minutes = typeof raw === 'number' && validSnoozeMinutes(raw) ? raw : SNOOZE_DEFAULT_MINUTES;
  const musicRaw = (settings.music && typeof settings.music === 'object' ? settings.music : {}) as Record<string, unknown>;
  const music: AlarmMusic = {};
  for (const key of MUSIC_KEYS) {
    const part = musicRaw[key];
    if (typeof part === 'string' && part.trim()) music[key] = part.trim();
  }
  const out: AlarmSettings = { default_snooze_minutes: minutes, music };
  if (typeof o.username === 'string') out.username = o.username;
  if (typeof o.managed_by_parent === 'boolean') out.managed_by_parent = o.managed_by_parent;
  if (typeof o.can_change === 'boolean') out.can_change = o.can_change;
  return out;
}

/** The one-line answer for the ringing screen: "Snooze 9 min". */
export function snoozeLabel(minutes: number | null | undefined): string {
  const value = typeof minutes === 'number' && validSnoozeMinutes(minutes) ? minutes : SNOOZE_DEFAULT_MINUTES;
  return `Snooze ${value} min`;
}
