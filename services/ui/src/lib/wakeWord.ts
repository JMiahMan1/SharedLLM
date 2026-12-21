/**
 * A hassmic Echo's wake word sensitivity and its recent wake-ups, read from the two entities HomeHub
 * publishes for it (services/homehub/hassmic.py): the `*_wake_word_sensitivity` select (Standard, More
 * sensitive, Most sensitive) and the `*_wake_word_detections` diagnostic sensor. Pure: it reads the
 * device's entities and never invents a value.
 */
import type { HardwareEntity } from './hardware';
import type { HubEntity } from './dashboards';

export interface WakeDetection {
  /** The Echo's own stamp: a UTC time once its clock is set, else seconds since it started. */
  at: string;
  wakeWord: string;
  /** The window's mean probability that passed the cutoff, 0 to 1. */
  probability: number;
  /** The cutoff the model had when HomeHub read the line, when known. */
  cutoff: number | null;
  /** The Echo's second wake word slot. */
  second: boolean;
}

/** One model HomeHub can install for an Echo, as `available_models()` in services/homehub/hassmic.py lists it. */
export interface WakeModelOption {
  id: string;
  wake_word: string;
  /** "official" for the models HomeHub ships, "household" for the family's own wake_models folder. */
  source: 'official' | 'household';
  /** The badge the section shows for it: Official or Household. */
  label: string;
}

export interface WakeWordInfo {
  sensitivity: HubEntity | null;
  detectionsEntityId: string | null;
  models: HubEntity | null;
  warning: string;
  reason: string | null;
  note: string | null;
  detections: WakeDetection[];
}

/** HomeHub sends its own text; this is only for a hub that predates it. */
export const DEFAULT_WARNING = 'More sensitive means more accidental wake-ups, especially near a TV or radio.';

const SENSITIVITY_SUFFIX = '_wake_word_sensitivity';
const DETECTIONS_SUFFIX = '_wake_word_detections';
const MODELS_SUFFIX = '_wake_word_models';

function text(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

function find(entities: HardwareEntity[], domain: string, suffix: string): HardwareEntity | undefined {
  return entities.find((e) => e.domain === domain && e.entity_id.endsWith(suffix) && !e.disabled_by);
}

/** One raw wake-up record as HomeHub sends it (the detections sensor and the calibration API use the same shape). */
export function parseDetection(raw: unknown): WakeDetection | null {
  if (!raw || typeof raw !== 'object') return null;
  const d = raw as Record<string, unknown>;
  const at = text(d.at);
  const wakeWord = text(d.wake_word);
  if (!at || !wakeWord || typeof d.probability !== 'number' || !Number.isFinite(d.probability)) return null;
  return {
    at,
    wakeWord,
    probability: d.probability,
    cutoff: typeof d.cutoff === 'number' && Number.isFinite(d.cutoff) ? d.cutoff : null,
    second: d.second === true,
  };
}

/** The entities of the Echo's wake word, or null when the device has none (not a hassmic Echo). */
export function wakeWordInfo(entities: HardwareEntity[]): WakeWordInfo | null {
  const select = find(entities, 'select', SENSITIVITY_SUFFIX);
  const sensor = find(entities, 'sensor', DETECTIONS_SUFFIX);
  const models = find(entities, 'sensor', MODELS_SUFFIX);
  if (!select && !sensor && !models) return null;
  const attrs = select?.state?.attributes ?? {};
  const raw = sensor?.state?.attributes?.detections;
  return {
    sensitivity: select?.state ?? null,
    detectionsEntityId: sensor?.entity_id ?? null,
    models: models?.state ?? null,
    warning: text(attrs.warning) ?? DEFAULT_WARNING,
    reason: text(attrs.reason),
    note: text(attrs.note),
    detections: Array.isArray(raw) ? raw.map(parseDetection).filter((d): d is WakeDetection => d !== null) : [],
  };
}

// -- wake word calibration (services/homehub/wake_calibration.py, GET /api/homehub/wake-calibration/{entryId}) --

/** One sensitivity level HomeHub can set on an Echo, as the calibration data lists it. */
export interface CalibrationLevelOption {
  level: string;
  label: string;
}

/** What one of an Echo's wake word models runs at now, and what each sensitivity level would set it to. */
export interface CalibrationModel {
  id: string;
  name: string;
  installed: boolean;
  wanted: boolean;
  /** The pair the Echo reports for it now, when installed. */
  current: { cutoff: number | null; window: number | null } | null;
  /** The pair its own manifest publishes, when HomeHub has the manifest. */
  published: { cutoff: number; window: number } | null;
  /** level -> the pair that level would set, when the manifest is known. */
  previews: Record<string, { cutoff: number; window: number }> | null;
}

/** What a bounded calibration test heard, and what HomeHub advises about it once the test is over. */
export interface CalibrationRecommendation {
  level: string;
  changed: boolean;
  reason: string;
}

/** One bounded calibration test: running, or finished (done, stopped, failed). */
export interface CalibrationSession {
  status: 'running' | 'done' | 'stopped' | 'failed';
  seconds: number;
  interval: number;
  started_at: string;
  /** The sensitivity the Echo was at when the test began. */
  level: string | null;
  level_label: string | null;
  /** What the test heard, newest first. */
  detections: WakeDetection[];
  count: number;
  error: string | null;
  polls: number;
  /** Seconds left, while running. */
  remaining_s?: number;
  finished_at?: string | null;
  /** Present once the test ran to its deadline (done). */
  recommendation?: CalibrationRecommendation | null;
}

/** The calibration data for one Echo, as GET /api/homehub/wake-calibration/{entryId} answers it. */
export interface WakeCalibrationData {
  name: string;
  title: string;
  engine: string | null;
  sensitivity: {
    level: string | null;
    label: string | null;
    managed: boolean;
    options: CalibrationLevelOption[];
  };
  models: CalibrationModel[];
  wanted: string[];
  installed: string[];
  missing: string[];
  /** The Echo's recent wake-ups, newest first (raw records; use {@link parseDetection}). */
  detections: unknown[];
  recommendation: CalibrationRecommendation;
  test: CalibrationSession | null;
}

/** The entity ids the wake word section shows, so the sheet does not list them twice. */
export function wakeWordEntityIds(entities: HardwareEntity[]): Set<string> {
  return new Set(entities
    .filter((e) => (e.domain === 'select' && e.entity_id.endsWith(SENSITIVITY_SUFFIX))
      || (e.domain === 'sensor' && (e.entity_id.endsWith(DETECTIONS_SUFFIX) || e.entity_id.endsWith(MODELS_SUFFIX))))
    .map((e) => e.entity_id));
}

/** "18:02, 20 Nov" for a UTC stamp, "12 min after it started" for a boot-relative one. */
export function detectionTime(at: string, locale?: string): string {
  const boot = /^boot\+(\d+(?:\.\d+)?)$/.exec(at);
  if (boot) {
    const s = Math.round(Number(boot[1]));
    if (s < 120) return `${s} s after it started`;
    if (s < 7200) return `${Math.round(s / 60)} min after it started`;
    return `${Math.round(s / 3600)} h after it started`;
  }
  const when = new Date(at.replace(' ', 'T'));
  if (Number.isNaN(when.getTime())) return at;
  return when.toLocaleString(locale, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/** "0.95" with the margin over the cutoff when known: "0.95 (cutoff 0.94)". */
export function probabilityText(d: WakeDetection): string {
  const p = d.probability.toFixed(2);
  return d.cutoff == null ? p : `${p} (cutoff ${d.cutoff.toFixed(2)})`;
}
