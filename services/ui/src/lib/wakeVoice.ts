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

/** A guided retraining take (metadata only - no audio, no transcript). */
export interface WakeVoiceRetrainTake {
  style: string;
  index: number;
  ok: boolean;
  seconds: number;
}

export type WakeVoiceRetrainState = 'capturing' | 'complete' | 'cancelled' | 'failed';

export interface WakeVoiceRetrainSession {
  session_id: string;
  satellite: string;
  satellite_name: string;
  person: string;
  requested_by: string;
  state: WakeVoiceRetrainState | string;
  detail: string;
  style: string;
  takes_done: number;
  takes_total: number;
  takes: WakeVoiceRetrainTake[];
}

export interface WakeVoiceRetrainSatellite {
  entry_id: string;
  title: string;
  name: string;
  area: string | null;
  connected: boolean;
  features: string[];
  eligible: boolean;
  reason: string;
  session: WakeVoiceRetrainSession | null;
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

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

export function wakeVoiceRetrainSession(value: unknown): WakeVoiceRetrainSession | null {
  if (!value || typeof value !== 'object') return null;
  const o = value as Record<string, unknown>;
  const id = asString(o.session_id);
  if (!id) return null;
  const takesRaw = Array.isArray(o.takes) ? o.takes : [];
  const takes: WakeVoiceRetrainTake[] = takesRaw
    .filter((t) => t && typeof t === 'object')
    .map((t) => {
      const r = t as Record<string, unknown>;
      return {
        style: asString(r.style),
        index: asNumber(r.index),
        ok: r.ok === true,
        seconds: asNumber(r.seconds),
      };
    });
  return {
    session_id: id,
    satellite: asString(o.satellite),
    satellite_name: asString(o.satellite_name),
    person: asString(o.person),
    requested_by: asString(o.requested_by),
    state: asString(o.state) || 'failed',
    detail: asString(o.detail),
    style: asString(o.style),
    takes_done: asNumber(o.takes_done),
    takes_total: asNumber(o.takes_total),
    takes,
  };
}

export function wakeVoiceRetrainSatellites(value: unknown): WakeVoiceRetrainSatellite[] {
  const o = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;
  const list = Array.isArray(o.satellites) ? o.satellites : [];
  return list
    .filter((s) => s && typeof s === 'object')
    .map((s) => {
      const r = s as Record<string, unknown>;
      const features = Array.isArray(r.features) ? r.features.filter((f): f is string => typeof f === 'string') : [];
      return {
        entry_id: asString(r.entry_id),
        title: asString(r.title),
        name: asString(r.name),
        area: typeof r.area === 'string' ? r.area : null,
        connected: r.connected === true,
        features,
        eligible: r.eligible === true,
        reason: asString(r.reason),
        session: wakeVoiceRetrainSession(r.session),
      };
    })
    .filter((s) => s.entry_id);
}
