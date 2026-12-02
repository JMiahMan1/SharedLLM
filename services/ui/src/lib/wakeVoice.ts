/** Settings > Voice > Wake word recordings, and the per-person "Help Jarvis hear me" switch. */

/** The guided recorder's styles, in the order the page offers them. */
export type WakeVoiceStyle = 'normal' | 'quiet' | 'excited' | 'far' | 'natural' | 'household';
export const WAKE_VOICE_STYLES: WakeVoiceStyle[] = ['normal', 'quiet', 'excited', 'far', 'natural', 'household'];

/** How many clips each positive style wants; household noise wants 2.5 minutes. */
export const WAKE_VOICE_TARGETS: Record<WakeVoiceStyle, number> = {
  normal: 20,
  quiet: 10,
  excited: 10,
  far: 10,
  natural: 10,
  household: 150,
};

export const WAKE_VOICE_STYLE_LABELS: Record<WakeVoiceStyle, { title: string; hint: string }> = {
  normal: { title: 'Normal', hint: 'Your everyday voice, at the table or in the kitchen.' },
  quiet: { title: 'Quiet / bedtime', hint: 'Softly, from bed or across a quiet room.' },
  excited: { title: 'Excited / loud', hint: 'Calling out over music, play or a busy room.' },
  far: { title: 'Across the room', hint: 'Stand where you usually call Jarvis from.' },
  natural: { title: 'Natural / rushed', hint: 'Say it the way you really would, even mid-thought.' },
  household: { title: 'Household sounds', hint: 'Kids talking without the wake word, TV, play noise.' },
};

/** One stored WAV and its sidecar (the gateway adds `url`). */
export interface WakeVoiceClip {
  person: string;
  label: 'positive' | 'negative';
  style: string;
  room: string;
  device: string;
  source: string;
  created_at: string;
  seconds: number;
  filename: string;
  bytes: number;
  url: string;
  transcript?: string;
  speaker?: string;
  confidence?: number | null;
}

export interface WakeVoiceSummary {
  counts: Record<string, Record<string, number>>;
  seconds: Record<string, number>;
  targets: Record<string, number>;
  retention_days: number;
  max_clips_per_person: number;
}

/** The opt-in answer for a person (their own, or a child's for a parent). */
export interface WakeVoiceSettingState {
  username: string;
  enabled: boolean;
  /** A minor's switch: set by their parents. */
  managed_by_parent: boolean;
  /** Whether the caller may change it. */
  can_change: boolean;
  retention_days: number;
  max_clips_per_person: number;
}

export function wakeVoiceSettingState(value: unknown): WakeVoiceSettingState {
  const o = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;
  const settings = (o.settings && typeof o.settings === 'object' ? o.settings : {}) as Record<string, unknown>;
  return {
    username: String(o.username ?? ''),
    enabled: settings.enabled === true,
    managed_by_parent: o.managed_by_parent === true,
    can_change: o.can_change === true,
    retention_days: typeof o.retention_days === 'number' ? o.retention_days : 30,
    max_clips_per_person: typeof o.max_clips_per_person === 'number' ? o.max_clips_per_person : 500,
  };
}

export function wakeVoiceSummary(value: unknown): WakeVoiceSummary {
  const o = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;
  const counts = (o.counts && typeof o.counts === 'object' ? o.counts : {}) as Record<string, unknown>;
  const cleanCounts: Record<string, Record<string, number>> = {};
  for (const [person, styles] of Object.entries(counts)) {
    if (!styles || typeof styles !== 'object') continue;
    cleanCounts[person] = {};
    for (const [style, count] of Object.entries(styles as Record<string, unknown>)) {
      if (typeof count === 'number') cleanCounts[person][style] = count;
    }
  }
  const targets = (o.targets && typeof o.targets === 'object' ? o.targets : {}) as Record<string, unknown>;
  const cleanTargets: Record<string, number> = {};
  for (const [key, count] of Object.entries(targets)) if (typeof count === 'number') cleanTargets[key] = count;
  return {
    counts: cleanCounts,
    seconds: (o.seconds && typeof o.seconds === 'object' ? o.seconds : {}) as Record<string, number>,
    targets: cleanTargets,
    retention_days: typeof o.retention_days === 'number' ? o.retention_days : 30,
    max_clips_per_person: typeof o.max_clips_per_person === 'number' ? o.max_clips_per_person : 500,
  };
}
