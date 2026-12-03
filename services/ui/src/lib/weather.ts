/**
 * Weather: the forecast shape from `/api/weather`, its icons and wording, and
 * the household's weather settings (docs/WEATHER.md).
 *
 * The forecast is Open-Meteo's, cached by execution. Reminder rules live in
 * the `weather_reminders` global setting, a JSON list execution's weather
 * loop reads; `weather_location` and `weather_units` choose where and how.
 */
import {
  Cloud, CloudDrizzle, CloudFog, CloudLightning, CloudRain, CloudSnow, CloudSun, Moon, Sun,
  type LucideIcon,
} from 'lucide-react';
import { api } from '../services/api';

export type WeatherIcon = 'clear' | 'partly_cloudy' | 'cloudy' | 'fog' | 'drizzle' | 'rain' | 'sleet' | 'snow' | 'storm';

export interface MoonPhase {
  phase: string;
  illumination: number;
  age_days: number;
}

export interface WeatherHour {
  time: string;
  ts: number;
  temp: number | null;
  precip_prob: number | null;
  precip: number | null;
  snow: number | null;
  code: number | null;
  label: string;
  icon: WeatherIcon;
  wind: number | null;
  gust: number | null;
  /** Cloud cover, % (older servers leave it out). */
  cloud?: number | null;
  /** UV index for this hour. */
  uv?: number | null;
  feels_like?: number | null;
  humidity?: number | null;
  wind_dir?: number | null;
  is_day?: number | null;
  visibility?: number | null;
  dew_point?: number | null;
  surface_pressure?: number | null;
}

export interface WeatherDay {
  date: string;
  ts: number;
  high: number | null;
  low: number | null;
  precip: number | null;
  precip_prob: number | null;
  snow: number | null;
  gust: number | null;
  code: number | null;
  label: string;
  icon: WeatherIcon;
  sunrise: string | null;
  sunset: string | null;
  /** Mean cloud cover over the day, % (older servers leave it out). */
  cloud?: number | null;
  /** Mean cloud cover from 9 PM that evening to 2 AM, %; null past the hourly forecast. */
  night_cloud?: number | null;
  /** Moon phase name, illumination %, and age in days. */
  moon_phase?: string;
  moon_illumination?: number;
  moon_age_days?: number;
  uv_max?: number | null;
  wind_dir_dominant?: number | null;
  precip_hours?: number | null;
  daylight?: number | null;
  hints?: string[];
}

export interface WeatherHeadsUp {
  id: string;
  kind: WeatherReminderKind;
  title: string;
  body: string;
  starts_at: number;
}

export interface WeatherAlert {
  id: string;
  event: string;
  severity: string;
  urgency: string;
  headline: string;
  description: string;
  instruction: string;
  area: string;
  onset: number | null;
  ends: number | null;
  title: string;
  body: string;
  cancelled: boolean;
  link: string;
}

export interface WeatherResponse {
  source: string;
  location: { name: string; latitude: number | null; longitude: number | null };
  timezone: string | null;
  utc_offset_seconds: number;
  units: { system: WeatherUnits; temp: string; wind: string; precip: string; snow?: string };
  current: {
    ts: number | null;
    temp: number | null;
    feels_like: number | null;
    humidity: number | null;
    precip: number | null;
    code: number | null;
    label: string;
    icon: WeatherIcon;
    wind: number | null;
    gust: number | null;
    is_day: boolean;
    wind_dir?: number | null;
    pressure?: number | null;
    uv?: number | null;
    cloud?: number | null;
    visibility?: number | null;
    dew_point?: number | null;
    moon_phase?: string;
    moon_illumination?: number;
    moon_age_days?: number;
  };
  hourly: WeatherHour[];
  daily: WeatherDay[];
  fetched_at: number;
  stale?: boolean;
  /** True when the forecast is for the person's own place, not the household's. */
  personal?: boolean;
  heads_up?: WeatherHeadsUp[];
  hints?: string[];
  aqi?: { us_aqi?: number | null; pm2_5?: number | null } | null;
}

export interface WeatherEnergyDay {
  date: string;
  outdoor_mean: number | null;
  outdoor_min: number | null;
  outdoor_max: number | null;
  indoor_mean: number | null;
  hdd: number;
  cdd: number;
  kwh: number | null;
  power_coverage: number;
  heat_hours: number;
  cool_hours: number;
}

export interface WeatherEnergyReport {
  units: string;
  days: WeatherEnergyDay[];
  model: { baseline_kwh: number; kwh_per_degree_day: number; r2: number | null; days: number } | null;
  projection: { date: string; hdd: number; cdd: number; kwh: number | null }[];
  insights: string[];
}

const ICONS: Record<WeatherIcon, LucideIcon> = {
  clear: Sun,
  partly_cloudy: CloudSun,
  cloudy: Cloud,
  fog: CloudFog,
  drizzle: CloudDrizzle,
  rain: CloudRain,
  sleet: CloudSnow,
  snow: CloudSnow,
  storm: CloudLightning,
};

/** The icon for a condition; a clear night is a moon with phase. */
export function weatherIcon(icon: WeatherIcon | string | undefined, isDay = true, moonPhase?: MoonPhase): LucideIcon {
  if (icon === 'clear' && !isDay) {
    if (moonPhase) {
      // We'll set the moon's phase via class/style in the caller
      return Moon;
    }
    return Moon;
  }
  return ICONS[(icon as WeatherIcon)] ?? Cloud;
}

export const ICON_TONE: Record<WeatherIcon, string> = {
  clear: 'text-amber-300',
  partly_cloudy: 'text-amber-200',
  cloudy: 'text-slate-300',
  fog: 'text-slate-400',
  drizzle: 'text-sky-300',
  rain: 'text-sky-400',
  sleet: 'text-cyan-200',
  snow: 'text-cyan-100',
  storm: 'text-violet-300',
};

export const round = (value: number | null | undefined): string =>
  value == null || !Number.isFinite(value) ? '-' : String(Math.round(value));

/** Hour label in the forecast's own time zone ("3 PM"), whatever the device's zone. */
export function hourLabel(ts: number, offsetSeconds: number): string {
  const d = new Date((ts + offsetSeconds) * 1000);
  const h = d.getUTCHours();
  return `${h % 12 || 12} ${h < 12 ? 'AM' : 'PM'}`;
}

/** Weekday for a forecast date ("Tue"); "Today" for the first. */
export function dayLabel(date: string, index: number): string {
  if (index === 0) return 'Today';
  const d = new Date(`${date}T12:00:00Z`);
  return d.toLocaleDateString(undefined, { weekday: 'short', timeZone: 'UTC' });
}

// --------------------------------------------------------------------------
// Settings
// --------------------------------------------------------------------------

export const WEATHER_REMINDERS_SETTING = 'weather_reminders';
export const WEATHER_LOCATION_SETTING = 'weather_location';
export const WEATHER_UNITS_SETTING = 'weather_units';

export type WeatherUnits = 'imperial' | 'metric';
export type WeatherReminderKind =
  | 'rain' | 'snow' | 'freeze' | 'heat' | 'wind'
  | 'thunderstorm' | 'heavy_rain' | 'freezing_rain' | 'cold' | 'temperature_drop'
  | 'combined' | 'warning';

/** Who a household rule may name instead of picking people one by one. */
export type WeatherRecipientRole = 'parents' | 'adults' | 'kids' | 'everyone';

export const WEATHER_ROLES: Record<WeatherRecipientRole, string> = {
  parents: 'Parents',
  adults: 'Adults',
  kids: 'Kids',
  everyone: 'Everyone',
};

/** A condition reads one forecast hour (services/execution/weather.py). */
export type WeatherConditionField =
  | 'gust' | 'chance' | 'temp' | 'precip' | 'snow'
  | 'thunderstorm' | 'raining' | 'windy' | 'freezing';
export type WeatherConditionOp = '>=' | '<=' | '==' | '!=' | '>' | '<' | 'is' | 'is_not';

export interface WeatherCondition {
  field: WeatherConditionField;
  op: WeatherConditionOp;
  value: number | boolean;
}

export interface WeatherConditions {
  /** all: every item on the same hour; any: at least one. */
  match: 'all' | 'any';
  items: WeatherCondition[];
}

export interface WeatherFollowup {
  /** Hours after the event starts: "did you handle it?" */
  hours: number;
  title?: string;
  note?: string;
}

export interface WeatherLocation {
  name?: string;
  latitude: number;
  longitude: number;
}

export interface WeatherReminder {
  id: string;
  kind: WeatherReminderKind;
  title: string;
  note?: string;
  people: string[];
  /** Roles next to `people`; a rule naming neither goes to everyone. */
  roles?: WeatherRecipientRole[];
  hours?: number;
  threshold?: number;
  /** The units `threshold` was set in; the server converts when the household's differ. */
  units?: WeatherUnits;
  location?: WeatherLocation | null;
  enabled?: boolean;
  /** false: run the actions only, send no notice. */
  notify?: boolean;
  actions?: WeatherAction[];
  /** A combined rule fires on the hours that meet these. */
  conditions?: WeatherConditions;
  /** Hours before the event the notice may go (blank: as soon as it is in the window). */
  lead_time?: number;
  /** Wait until the weather has actually started. */
  when_started?: boolean;
  priority?: number;
  /** Hold this notice during quiet hours (10 PM to 7 AM) until morning. */
  quiet_hours?: boolean;
  /** Add an Acknowledge button; the follow-up stops once everyone has tapped it. */
  acknowledge?: boolean;
  followup?: WeatherFollowup;
  /** Official warning filter: NWS event name contains this text. */
  warning_event?: string;
  /** Official warning filter: minimum severity (Minor, Moderate, Severe, Extreme). */
  warning_severity?: string;
}

/** A state an action requires first (services/execution/weather_bus.py). */
export interface WeatherActionIf {
  entity_id?: string;
  state?: string;
  /** How old the reading may be, seconds; older is treated as unknown. */
  fresh_s?: number;
}

/** What else a reminder does when it starts (services/execution/weather_bus.py). */
export type WeatherAction =
  | { type: 'ha_service'; service: string; entity_id?: string; data?: Record<string, unknown>; if?: WeatherActionIf }
  | { type: 'call'; service: string; path: string; method?: 'GET' | 'POST' | 'PUT' }
  | { type: 'garden_pause'; hours?: number; reason?: string; actions?: string[] };

export interface WeatherKindInfo {
  label: string;
  title: string;
  hint: string;
  hours: number;
  /** Threshold default per unit system, and what it measures. */
  threshold: Record<WeatherUnits, number>;
  measure: 'percent' | 'temp' | 'wind' | 'precip' | 'snow' | 'count' | 'drop' | 'rate' | 'amount' | 'severity';
  thresholdLabel: string;
  /** Combined rules read their conditions instead of a threshold. */
  hideThreshold?: boolean;
}

/** Mirrors `KINDS` in services/execution/weather.py. */
export const WEATHER_KINDS: Record<WeatherReminderKind, WeatherKindInfo> = {
  rain: {
    label: 'Rain',
    title: 'Rain on the way',
    hint: 'Any hour in the window with at least this chance of rain, or measurable rain forecast.',
    hours: 12,
    threshold: { imperial: 60, metric: 60 },
    measure: 'percent',
    thresholdLabel: 'Chance',
  },
  snow: {
    label: 'Snow',
    title: 'Snow on the way',
    hint: 'At least this much snow in total across the window.',
    hours: 24,
    threshold: { imperial: 0.5, metric: 1 },
    measure: 'snow',
    thresholdLabel: 'Total',
  },
  freeze: {
    label: 'Freeze',
    title: 'Freeze coming',
    hint: 'Any hour in the window at or below this temperature (pipes, animals, plants).',
    hours: 24,
    threshold: { imperial: 32, metric: 0 },
    measure: 'temp',
    thresholdLabel: 'At or below',
  },
  heat: {
    label: 'Heat',
    title: 'Heat coming',
    hint: 'Any hour in the window at or above this temperature.',
    hours: 24,
    threshold: { imperial: 95, metric: 35 },
    measure: 'temp',
    thresholdLabel: 'At or above',
  },
  wind: {
    label: 'High wind',
    title: 'High winds coming',
    hint: 'Any hour in the window with gusts at or above this speed.',
    hours: 12,
    threshold: { imperial: 40, metric: 65 },
    measure: 'wind',
    thresholdLabel: 'Gusts',
  },
  thunderstorm: {
    label: 'Thunderstorm',
    title: 'Thunderstorms',
    hint: 'A forecast hour with thunder, lightning or hail.',
    hours: 12,
    threshold: { imperial: 1, metric: 1 },
    measure: 'count',
    thresholdLabel: '',
    hideThreshold: true,
  },
  heavy_rain: {
    label: 'Heavy rain',
    title: 'Heavy rain',
    hint: 'An hour with at least this much rain, or a very wet day.',
    hours: 12,
    threshold: { imperial: 0.2, metric: 5 },
    measure: 'rate',
    thresholdLabel: 'At least',
  },
  freezing_rain: {
    label: 'Freezing rain',
    title: 'Freezing rain',
    hint: 'Freezing rain, ice pellets or sleet in the window.',
    hours: 12,
    threshold: { imperial: 0.1, metric: 2.5 },
    measure: 'amount',
    thresholdLabel: 'At least',
  },
  cold: {
    label: 'Extreme cold',
    title: 'Extreme cold',
    hint: 'Any hour in the window at or below this temperature.',
    hours: 24,
    threshold: { imperial: 10, metric: -12 },
    measure: 'temp',
    thresholdLabel: 'At or below',
  },
  temperature_drop: {
    label: 'Big temperature drop',
    title: 'Turning much colder',
    hint: 'The temperature falls at least this much within six hours.',
    hours: 24,
    threshold: { imperial: 20, metric: 11 },
    measure: 'drop',
    thresholdLabel: 'Drop of',
  },
  combined: {
    label: 'Combined conditions',
    title: 'Weather conditions',
    hint: 'Match your own conditions, like gusts over 30 mph and a 60% chance of rain.',
    hours: 12,
    threshold: { imperial: 0, metric: 0 },
    measure: 'count',
    thresholdLabel: '',
    hideThreshold: true,
  },
  warning: {
    label: 'Official warning',
    title: 'Weather warning',
    hint: 'An active National Weather Service warning, by event type or severity.',
    hours: 24,
    threshold: { imperial: 2, metric: 2 },
    measure: 'severity',
    thresholdLabel: 'Minimum severity',
    hideThreshold: true,
  },
};

/** A condition's wording, unit and whether it is a yes/no fact. */
export const WEATHER_CONDITION_FIELDS: Record<WeatherConditionField, {
  label: string;
  flag?: boolean;
  measure?: WeatherKindInfo['measure'];
}> = {
  gust: { label: 'Gusts', measure: 'wind' },
  chance: { label: 'Rain chance', measure: 'percent' },
  temp: { label: 'Temperature', measure: 'temp' },
  precip: { label: 'Rain amount', measure: 'precip' },
  snow: { label: 'Snow amount', measure: 'snow' },
  thunderstorm: { label: 'Thunderstorm', flag: true },
  raining: { label: 'Raining', flag: true },
  windy: { label: 'Windy', flag: true },
  freezing: { label: 'Freezing', flag: true },
};

/** The ops a condition field offers. */
export function conditionOps(field: WeatherConditionField): WeatherConditionOp[] {
  return WEATHER_CONDITION_FIELDS[field].flag ? ['is', 'is_not'] : ['>=', '<=', '>', '<', '==', '!='];
}

export function unitSuffix(measure: WeatherKindInfo['measure'], units: WeatherUnits): string {
  if (measure === 'percent') return '%';
  if (measure === 'temp' || measure === 'drop') return units === 'metric' ? '°C' : '°F';
  if (measure === 'wind') return units === 'metric' ? 'km/h' : 'mph';
  if (measure === 'count' || measure === 'severity') return '';
  // Open-Meteo gives snowfall in cm (not mm) with metric units.
  if (measure === 'snow') return units === 'metric' ? 'cm' : 'in';
  return units === 'metric' ? 'mm' : 'in';
}

/** metric = imperial * factor; mirrors `convert` in services/common/weather.py. */
const TO_METRIC: Partial<Record<WeatherKindInfo['measure'], number>> = {
  wind: 1.609344, precip: 25.4, snow: 2.54, rate: 25.4, amount: 25.4,
};

/** A threshold of `measure` from one unit system to the other, to one decimal. */
export function convertThreshold(measure: WeatherKindInfo['measure'], value: number, from: WeatherUnits, to: WeatherUnits): number {
  if (from === to) return value;
  let out: number;
  if (measure === 'temp') out = to === 'metric' ? ((value - 32) * 5) / 9 : (value * 9) / 5 + 32;
  // A drop is a difference, so it has no 32 degree offset.
  else if (measure === 'drop') out = to === 'metric' ? (value * 5) / 9 : (value * 9) / 5;
  else if (TO_METRIC[measure]) out = to === 'metric' ? value * TO_METRIC[measure]! : value / TO_METRIC[measure]!;
  else return value;
  return Math.round(out * 10) / 10;
}

/** The rule with its threshold in `units` (and saying so). */
export function inUnits(rule: WeatherReminder, units: WeatherUnits): WeatherReminder {
  if (rule.threshold === undefined || !rule.units || rule.units === units) return { ...rule, units };
  return { ...rule, threshold: convertThreshold(WEATHER_KINDS[rule.kind].measure, rule.threshold, rule.units, units), units };
}

const isKind = (value: unknown): value is WeatherReminderKind =>
  typeof value === 'string' && value in WEATHER_KINDS;

const finite = (value: unknown): number | undefined => {
  const n = typeof value === 'string' && value.trim() === '' ? NaN : Number(value);
  return Number.isFinite(n) ? n : undefined;
};

export function parseLocation(raw: unknown): WeatherLocation | null {
  let data = raw;
  if (typeof data === 'string') {
    try {
      data = data.trim() ? JSON.parse(data) : null;
    } catch {
      return null;
    }
  }
  if (!data || typeof data !== 'object') return null;
  const row = data as Record<string, unknown>;
  const latitude = finite(row.latitude);
  const longitude = finite(row.longitude);
  if (latitude === undefined || longitude === undefined) return null;
  if (Math.abs(latitude) > 90 || Math.abs(longitude) > 180) return null;
  const name = typeof row.name === 'string' && row.name.trim() ? row.name.trim().slice(0, 60) : undefined;
  return { ...(name ? { name } : {}), latitude, longitude };
}

/** A short id for a new rule (lower-case, as the server expects). */
export function newReminderId(): string {
  return Math.random().toString(36).slice(2, 10);
}

const isConditionField = (value: unknown): value is WeatherConditionField =>
  typeof value === 'string' && value in WEATHER_CONDITION_FIELDS;

const isConditionOp = (value: unknown): value is WeatherConditionOp =>
  typeof value === 'string' && ['>=', '<=', '==', '!=', '>', '<', 'is', 'is_not'].includes(value);

/** Clean conditions; malformed items are dropped, an empty set is no conditions. */
export function parseConditions(raw: unknown): WeatherConditions | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const row = raw as Record<string, unknown>;
  const items: WeatherCondition[] = [];
  if (Array.isArray(row.items)) {
    for (const item of row.items) {
      if (!item || typeof item !== 'object') continue;
      const cond = item as Record<string, unknown>;
      if (!isConditionField(cond.field)) continue;
      const flag = WEATHER_CONDITION_FIELDS[cond.field].flag === true;
      const op = isConditionOp(cond.op) ? cond.op : flag ? 'is' : '>=';
      if (flag) {
        items.push({ field: cond.field, op: op === 'is_not' || op === '!=' ? 'is_not' : 'is', value: cond.value === true });
      } else {
        const value = finite(cond.value);
        if (value === undefined) continue;
        items.push({ field: cond.field, op, value });
      }
    }
  }
  if (!items.length) return undefined;
  return { match: row.match === 'any' ? 'any' : 'all', items };
}

/** Trim, lower-case people, drop blanks and defaults so the service's own apply. */
export function cleanReminder(rule: WeatherReminder): WeatherReminder {
  const out: WeatherReminder = {
    id: rule.id.trim().toLowerCase() || newReminderId(),
    kind: rule.kind,
    title: rule.title.trim().slice(0, 80) || WEATHER_KINDS[rule.kind].title,
    people: [...new Set((rule.people ?? []).map((p) => p.trim().toLowerCase()).filter(Boolean))],
  };
  const roles = [...new Set((rule.roles ?? []).filter((r): r is WeatherRecipientRole => r in WEATHER_ROLES))];
  if (roles.length) out.roles = roles;
  const note = rule.note?.trim();
  if (note) out.note = note.slice(0, 200);
  const hours = finite(rule.hours);
  if (hours !== undefined && hours > 0) out.hours = Math.min(48, Math.round(hours));
  const threshold = finite(rule.threshold);
  if (threshold !== undefined) out.threshold = threshold;
  if (rule.units === 'imperial' || rule.units === 'metric') out.units = rule.units;
  const location = rule.location ? parseLocation(rule.location) : null;
  if (location) out.location = location;
  if (rule.enabled === false) out.enabled = false;
  if (rule.notify === false) out.notify = false;
  const actions = parseActions(rule.actions);
  if (actions.length) out.actions = actions;
  const conditions = parseConditions(rule.conditions);
  if (conditions) out.conditions = conditions;
  const lead = finite(rule.lead_time);
  if (lead !== undefined) out.lead_time = Math.max(0, Math.min(48, Math.round(lead)));
  if (rule.when_started === true) out.when_started = true;
  const priority = finite(rule.priority);
  if (priority !== undefined) out.priority = Math.max(1, Math.min(5, Math.round(priority)));
  if (rule.quiet_hours === true) out.quiet_hours = true;
  if (rule.acknowledge === true) out.acknowledge = true;
  if (rule.followup) {
    const followHours = finite(rule.followup.hours);
    out.followup = {
      hours: followHours === undefined ? 3 : Math.max(0.25, Math.min(72, followHours)),
      ...(rule.followup.title?.trim() ? { title: rule.followup.title.trim().slice(0, 80) } : {}),
      ...(rule.followup.note?.trim() ? { note: rule.followup.note.trim().slice(0, 200) } : {}),
    };
  }
  const warningEvent = rule.warning_event?.trim();
  if (warningEvent) out.warning_event = warningEvent.slice(0, 120);
  const warningSeverity = rule.warning_severity?.trim();
  if (warningSeverity) out.warning_severity = warningSeverity.slice(0, 20);
  return out;
}

const HA_SERVICE = /^[a-z_]+\.[a-z0-9_]+$/;
const SERVICE_PATH = /^\/[A-Za-z0-9._~/%-]{0,200}$/;

/** Clean actions; mirrors `parse_actions` on the server. */
export function parseActions(raw: unknown): WeatherAction[] {
  if (!Array.isArray(raw)) return [];
  const out: WeatherAction[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    if (row.type === 'ha_service') {
      const service = String(row.service ?? '').trim().toLowerCase();
      const entity = String(row.entity_id ?? '').trim();
      if (!HA_SERVICE.test(service) || (entity && !entity.includes('.'))) continue;
      const action: WeatherAction = { type: 'ha_service', service };
      if (entity) action.entity_id = entity;
      if (row.data && typeof row.data === 'object' && !Array.isArray(row.data)) action.data = row.data as Record<string, unknown>;
      const cond = (row.if ?? row.if_state) as Record<string, unknown> | undefined;
      if (cond && typeof cond === 'object') {
        const condEntity = String(cond.entity_id ?? '').trim();
        const condState = String(cond.state ?? '').trim().toLowerCase();
        const fresh = finite(cond.fresh_s);
        const actionIf: WeatherActionIf = {
          ...(condEntity && condEntity.includes('.') ? { entity_id: condEntity } : {}),
          ...(condState ? { state: condState } : {}),
          ...(fresh !== undefined ? { fresh_s: Math.max(60, fresh) } : {}),
        };
        if (actionIf.entity_id || actionIf.state || actionIf.fresh_s !== undefined) action.if = actionIf;
      }
      out.push(action);
    } else if (row.type === 'garden_pause') {
      const hours = finite(row.hours);
      const action: WeatherAction = {
        type: 'garden_pause',
        hours: hours === undefined ? 24 : Math.max(0.25, Math.min(168, hours)),
      };
      const reason = String(row.reason ?? '').trim();
      if (reason) action.reason = reason.slice(0, 200);
      if (Array.isArray(row.actions)) {
        const acts = [...new Set(row.actions.map((a) => String(a).trim().toLowerCase()).filter(Boolean))];
        if (acts.length) action.actions = acts.slice(0, 8);
      }
      out.push(action);
    } else if (row.type === 'call') {
      const service = String(row.service ?? '').trim().toLowerCase();
      const path = String(row.path ?? '').trim();
      const method = String(row.method ?? 'POST').toUpperCase();
      if (!service || !SERVICE_PATH.test(path) || path.includes('..') || !['GET', 'POST', 'PUT'].includes(method)) continue;
      out.push({ type: 'call', service, path, method: method as 'GET' | 'POST' | 'PUT' });
    }
  }
  return out;
}

export function parseReminders(raw: string | undefined | null): WeatherReminder[] {
  let data: unknown;
  try {
    data = JSON.parse(raw || '[]');
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  const out: WeatherReminder[] = [];
  const seen = new Set<string>();
  for (const item of data) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    if (!isKind(row.kind)) continue;
    const rule = cleanReminder({
      id: typeof row.id === 'string' ? row.id : '',
      kind: row.kind,
      title: typeof row.title === 'string' ? row.title : '',
      note: typeof row.note === 'string' ? row.note : undefined,
      people: Array.isArray(row.people) ? row.people.map(String) : [],
      roles: Array.isArray(row.roles) ? row.roles.map(String).filter((r): r is WeatherRecipientRole => r in WEATHER_ROLES) : [],
      hours: finite(row.hours),
      threshold: finite(row.threshold),
      units: row.units === 'metric' || row.units === 'imperial' ? row.units : undefined,
      location: parseLocation(row.location),
      enabled: row.enabled !== false,
      notify: row.notify !== false,
      actions: parseActions(row.actions),
      conditions: parseConditions(row.conditions),
      lead_time: finite(row.lead_time),
      when_started: row.when_started === true,
      priority: finite(row.priority),
      quiet_hours: row.quiet_hours === true,
      acknowledge: row.acknowledge === true,
      followup: row.followup && typeof row.followup === 'object'
        ? {
          hours: finite((row.followup as Record<string, unknown>).hours) ?? 3,
          ...(typeof (row.followup as Record<string, unknown>).title === 'string' ? { title: (row.followup as Record<string, unknown>).title as string } : {}),
          ...(typeof (row.followup as Record<string, unknown>).note === 'string' ? { note: (row.followup as Record<string, unknown>).note as string } : {}),
        }
        : undefined,
      warning_event: typeof row.warning_event === 'string' ? row.warning_event : typeof row.event_type === 'string' ? row.event_type : undefined,
      warning_severity: typeof row.warning_severity === 'string' ? row.warning_severity : typeof row.min_severity === 'string' ? row.min_severity : undefined,
    });
    if (seen.has(rule.id)) continue;
    seen.add(rule.id);
    out.push(rule);
  }
  return out;
}

export function upsertReminder(list: WeatherReminder[], rule: WeatherReminder): WeatherReminder[] {
  const clean = cleanReminder(rule);
  const index = list.findIndex((r) => r.id === clean.id);
  if (index < 0) return [...list, clean];
  return list.map((r, i) => (i === index ? clean : r));
}

export function removeReminder(list: WeatherReminder[], id: string): WeatherReminder[] {
  return list.filter((r) => r.id !== id);
}

export interface WeatherNotifications {
  /** Storms, heavy rain, snow, wind, heat, cold and big temperature drops. */
  storms: boolean;
  /** Official US National Weather Service warnings. */
  warnings: boolean;
  /** One morning outlook a day, at `outlook_time`. */
  outlook: boolean;
  /** The household's admin reminders that name this person. */
  reminders: boolean;
}

/** A person's own weather preference; null fields follow the household default. */
export interface MyWeatherPrefs {
  location: WeatherLocation | null;
  units: WeatherUnits | null;
  /** Follow where their phone is (falling back to `location`, then the household's). */
  follow?: boolean;
  /** Read only: they follow their phone and it reported recently enough to use. */
  live?: boolean;
  notifications?: WeatherNotifications;
  /** Local "HH:MM" for the morning outlook. */
  outlook_time?: string;
  /** Their own reminders: only ever notify them, and never run actions. */
  reminders?: PersonalWeatherReminder[];
}

/** A personal reminder: a note to oneself, not a household automation. */
export interface PersonalWeatherReminder {
  id: string;
  kind: WeatherReminderKind;
  title: string;
  note?: string;
  hours?: number;
  threshold?: number;
  lead_time?: number;
  when_started?: boolean;
  priority?: number;
  quiet_hours?: boolean;
  acknowledge?: boolean;
  followup?: WeatherFollowup;
  conditions?: WeatherConditions;
  warning_event?: string;
  warning_severity?: string;
}

export interface WeatherSettings {
  reminders: WeatherReminder[];
  location: WeatherLocation | null;
  units: WeatherUnits;
}

export async function loadWeatherSettings(): Promise<WeatherSettings> {
  const settings = await api.getSettings();
  const value = (key: string) => settings.find((s) => s.key === key)?.value;
  const units: WeatherUnits = value(WEATHER_UNITS_SETTING) === 'metric' ? 'metric' : 'imperial';
  return {
    // Shown and edited in the household's units, whatever they were set in.
    reminders: parseReminders(value(WEATHER_REMINDERS_SETTING)).map((r) => inUnits(r, units)),
    location: parseLocation(value(WEATHER_LOCATION_SETTING)),
    units,
  };
}

/** Saves the rules, each stamped with the units its threshold is in. */
export async function saveWeatherReminders(list: WeatherReminder[], units: WeatherUnits): Promise<void> {
  await api.updateSetting(WEATHER_REMINDERS_SETTING, JSON.stringify(list.map((r) => cleanReminder(inUnits(r, units)))));
}

/**
 * Saves the forecast place and units. Changing the units converts the saved
 * reminders' thresholds too, so a 32 °F freeze becomes 0 °C, not 32 °C.
 */
export async function saveWeatherPlace(
  location: WeatherLocation | null,
  units: WeatherUnits,
  reminders: WeatherReminder[] = [],
  previousUnits: WeatherUnits = units,
): Promise<void> {
  await api.updateSetting(WEATHER_LOCATION_SETTING, location ? JSON.stringify(location) : '');
  if (units !== previousUnits && reminders.length) {
    const converted = reminders.map((r) => inUnits({ ...r, units: r.units ?? previousUnits }, units));
    await api.updateSetting(WEATHER_REMINDERS_SETTING, JSON.stringify(converted.map(cleanReminder)));
  }
  await api.updateSetting(WEATHER_UNITS_SETTING, units);
}

// --------------------------------------------------------------------------
// Integrations: sensors tracked against the weather, and hooks to services
// --------------------------------------------------------------------------

export const WEATHER_METRICS_SETTING = 'weather_metrics';
export const WEATHER_HOOKS_SETTING = 'weather_hooks';

export type WeatherMetricMode = 'power' | 'counter' | 'mean' | 'on_time';
export type WeatherEvent = 'forecast.updated' | 'condition.changed' | 'alert.started' | 'day.completed';

export const METRIC_MODES: Record<WeatherMetricMode, { label: string; hint: string }> = {
  power: { label: 'Power (W to kWh)', hint: 'A power sensor in watts; the day is its energy in kWh.' },
  counter: { label: 'Meter (daily increase)', hint: 'A total that only goes up, like a water or gas meter.' },
  mean: { label: 'Reading (daily average)', hint: 'Any number, like barn humidity or a tank level.' },
  on_time: { label: 'Time on (hours)', hint: 'Hours a pump, fan or heater is on or running.' },
};

export const WEATHER_EVENTS: Record<WeatherEvent, string> = {
  'forecast.updated': 'Forecast refreshed',
  'condition.changed': 'Conditions changed (e.g. rain started)',
  'alert.started': 'A weather reminder started',
  'day.completed': 'A day finished (its weather and metrics)',
};

export interface WeatherSensorMetric {
  name: string;
  label: string;
  entity_id: string;
  mode: WeatherMetricMode;
  unit?: string;
  attribute?: string;
  enabled?: boolean;
}

export interface WeatherHook {
  id: string;
  events: WeatherEvent[];
  service: string;
  path: string;
  method?: 'GET' | 'POST' | 'PUT';
  filter?: { kinds?: string[]; rules?: string[] };
  enabled?: boolean;
}

export interface WeatherMetricInfo {
  name: string;
  label: string;
  unit: string;
  agg: string;
  source: 'builtin' | 'ha' | 'pushed';
}

export interface WeatherIntegrations {
  events: WeatherEvent[];
  services: string[];
  metric_modes: WeatherMetricMode[];
  metric_aggs: string[];
  kinds: WeatherReminderKind[];
  stream: string;
  metrics: WeatherMetricInfo[];
}

export interface WeatherMetricAnalysis {
  name: string;
  label: string;
  unit: string;
  source: string;
  days: number;
  mean: number | null;
  fit: { baseline: number; per_degree_day: number; r2: number | null; days: number } | null;
  r_temperature: number | null;
  r_precip: number | null;
  wet_mean: number | null;
  dry_mean: number | null;
  projection: { date: string; value: number }[];
  insights: string[];
}

export interface WeatherCorrelations {
  units: string;
  today: string;
  metrics: WeatherMetricAnalysis[];
  insights: string[];
}

/** A metric name the server accepts, from a label ("Solar panels" -> "solar_panels"). */
export function metricName(label: string): string {
  const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
  return /^[a-z]/.test(slug) ? slug : `m_${slug}`.slice(0, 40);
}

const isMode = (v: unknown): v is WeatherMetricMode => typeof v === 'string' && v in METRIC_MODES;
const isEvent = (v: unknown): v is WeatherEvent => typeof v === 'string' && v in WEATHER_EVENTS;

export function parseSensorMetrics(raw: string | undefined | null): WeatherSensorMetric[] {
  let data: unknown;
  try {
    data = JSON.parse(raw || '[]');
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  const out: WeatherSensorMetric[] = [];
  for (const item of data) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    const name = String(row.name ?? '');
    const entity = String(row.entity_id ?? '').trim();
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(name) || !entity.includes('.') || !isMode(row.mode)) continue;
    out.push({
      name,
      label: String(row.label ?? '') || name,
      entity_id: entity,
      mode: row.mode,
      ...(row.unit ? { unit: String(row.unit) } : {}),
      ...(row.attribute ? { attribute: String(row.attribute) } : {}),
      ...(row.enabled === false ? { enabled: false } : {}),
    });
  }
  return out;
}

export function parseHooks(raw: string | undefined | null): WeatherHook[] {
  let data: unknown;
  try {
    data = JSON.parse(raw || '[]');
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  const out: WeatherHook[] = [];
  for (const item of data) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    const events = Array.isArray(row.events) ? row.events.filter(isEvent) : [];
    const path = String(row.path ?? '');
    if (!events.length || !row.service || !SERVICE_PATH.test(path)) continue;
    const filter = (row.filter && typeof row.filter === 'object' ? row.filter : {}) as Record<string, unknown>;
    out.push({
      id: String(row.id ?? '') || newReminderId(),
      events,
      service: String(row.service),
      path,
      method: (['GET', 'PUT'].includes(String(row.method)) ? row.method : 'POST') as WeatherHook['method'],
      filter: {
        kinds: Array.isArray(filter.kinds) ? filter.kinds.map(String) : [],
        rules: Array.isArray(filter.rules) ? filter.rules.map(String) : [],
      },
      ...(row.enabled === false ? { enabled: false } : {}),
    });
  }
  return out;
}

export interface WeatherIntegrationSettings {
  metrics: WeatherSensorMetric[];
  hooks: WeatherHook[];
}

export async function loadIntegrationSettings(): Promise<WeatherIntegrationSettings> {
  const settings = await api.getSettings();
  const value = (key: string) => settings.find((s) => s.key === key)?.value;
  return {
    metrics: parseSensorMetrics(value(WEATHER_METRICS_SETTING)),
    hooks: parseHooks(value(WEATHER_HOOKS_SETTING)),
  };
}

export async function saveSensorMetrics(list: WeatherSensorMetric[]): Promise<void> {
  await api.updateSetting(WEATHER_METRICS_SETTING, JSON.stringify(list));
}

export async function saveHooks(list: WeatherHook[]): Promise<void> {
  await api.updateSetting(WEATHER_HOOKS_SETTING, JSON.stringify(list));
}

/** Planning hints for one day of the forecast, today being day 0. */
export function planningHints(forecast: WeatherResponse, dayIndex = 0): string[] {
  const daily = forecast.daily || [];
  if (!daily.length) return [];
  const day = daily[dayIndex] || daily[0];
  if (!day) return [];
  if (day.hints && day.hints.length > 0) return day.hints;
  if (dayIndex === 0 && forecast.hints && forecast.hints.length > 0) return forecast.hints;

  const isMetric = forecast.units?.system === 'metric';
  const unit = forecast.units?.temp || (isMetric ? '°C' : '°F');
  const offset = forecast.utc_offset_seconds || 0;
  const start = day.ts || 0;
  const end = start + 86400;
  const hours = (forecast.hourly || []).filter((h) => !start || (h.ts >= start && h.ts < end));
  const hints: string[] = [];

  const wet = hours.filter((h) => (h.precip_prob || 0) >= 50 || (h.precip || 0) > 0);
  if (wet.length > 0) {
    const first = wet[0];
    const last = wet[wet.length - 1];
    if (first.ts === last.ts) {
      const prob = last.precip_prob;
      hints.push(`Rain likely ${hourLabel(first.ts, offset)}${prob != null ? ` (${Math.round(prob)}%)` : ''}.`);
    } else {
      hints.push(`Rain likely ${hourLabel(first.ts, offset)}-${hourLabel(last.ts + 3600, offset)}.`);
    }
  }

  const mildLow = isMetric ? 7 : 45;
  const mildHigh = isMetric ? 29 : 85;
  const windMax = isMetric ? 19 : 12;
  const uvHigh = 8;
  const best = hours.filter(
    (h) =>
      (h.precip_prob || 0) < 50 &&
      (h.precip || 0) <= 0 &&
      h.is_day !== 0 &&
      h.temp != null &&
      h.temp >= mildLow &&
      h.temp <= mildHigh &&
      (h.wind || 0) <= windMax &&
      (h.uv || 0) < uvHigh,
  );
  if (best.length >= 2) {
    hints.push(`Best outdoor window ${hourLabel(best[0].ts, offset)}-${hourLabel(best[best.length - 1].ts + 3600, offset)}.`);
  }

  const uvWindow = hours.filter((h) => (h.uv || 0) >= uvHigh);
  if (uvWindow.length > 0) {
    hints.push(`High UV ${hourLabel(uvWindow[0].ts, offset)}-${hourLabel(uvWindow[uvWindow.length - 1].ts + 3600, offset)}.`);
  }

  const low = day.low;
  if (low != null && low <= (isMetric ? 0 : 32)) {
    hints.push(dayIndex === 0 ? 'Freeze tonight.' : `Freeze (${Math.round(low)}${unit}).`);
  } else if (low != null && low <= (isMetric ? 7 : 45)) {
    const feelsVals = hours.map((h) => h.feels_like).filter((v): v is number => v != null);
    const feels = feelsVals.length ? Math.min(...feelsVals) : low;
    hints.push(
      dayIndex === 0
        ? `Bring a jacket tonight (feels like ${Math.round(feels)}${unit}).`
        : `Bring a jacket (low ${Math.round(low)}${unit}).`,
    );
  }

  return hints;
}

/** Parse an Open-Meteo local wall-clock ISO string ("2026-11-03T06:11") into epoch seconds. */
export function parseLocalIsoTs(iso: string | null | undefined, offsetSeconds: number): number | null {
  if (!iso) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
  if (!m) return null;
  const utcMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  return Math.floor(utcMs / 1000) - offsetSeconds;
}

/** Format epoch seconds in the forecast's timezone, respecting 12h/24h preference. */
export function formatClock(ts: number, offsetSeconds: number, use24h = false): string {
  const d = new Date((ts + offsetSeconds) * 1000);
  const h = d.getUTCHours();
  const min = d.getUTCMinutes();
  if (use24h) {
    return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}`;
  }
  const suffix = h < 12 ? 'AM' : 'PM';
  const h12 = h % 12 || 12;
  return min === 0 ? `${h12} ${suffix}` : `${h12}:${String(min).padStart(2, '0')} ${suffix}`;
}

export function windCardinal(deg: number | null | undefined): string {
  if (deg == null || !Number.isFinite(deg)) return '';
  const dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return dirs[Math.round((((deg % 360) + 360) % 360) / 45) % 8];
}

export function uvLevel(uv: number | null | undefined): { label: string; tone: string } {
  if (uv == null || !Number.isFinite(uv)) return { label: '-', tone: 'text-slate-400' };
  if (uv < 3) return { label: 'Low', tone: 'text-emerald-300' };
  if (uv < 6) return { label: 'Moderate', tone: 'text-amber-300' };
  if (uv < 8) return { label: 'High', tone: 'text-orange-300' };
  if (uv < 11) return { label: 'Very High', tone: 'text-rose-300' };
  return { label: 'Extreme', tone: 'text-fuchsia-300' };
}

/** Subtle glass-friendly sky gradient for time of day (dawn/day/dusk/night) and condition. */
export function skyGradient(
  icon: WeatherIcon,
  isDay: boolean,
  sunriseIso?: string | null,
  sunsetIso?: string | null,
  nowTs?: number | null,
  offsetSeconds = 0,
): string {
  const sunriseTs = parseLocalIsoTs(sunriseIso, offsetSeconds);
  const sunsetTs = parseLocalIsoTs(sunsetIso, offsetSeconds);
  const t = nowTs ?? Math.floor(Date.now() / 1000);

  let phase: 'dawn' | 'day' | 'dusk' | 'night' = isDay ? 'day' : 'night';
  if (sunriseTs && Math.abs(t - sunriseTs) <= 3600) phase = 'dawn';
  else if (sunsetTs && Math.abs(t - sunsetTs) <= 3600) phase = 'dusk';

  if (icon === 'storm') return 'from-slate-900/95 via-violet-950/70 to-slate-950/95';
  if (icon === 'rain' || icon === 'drizzle' || icon === 'sleet') {
    return phase === 'night'
      ? 'from-slate-950/95 via-slate-900/90 to-sky-950/70'
      : 'from-slate-800/90 via-sky-950/70 to-slate-900/95';
  }
  if (icon === 'snow') {
    return phase === 'night'
      ? 'from-slate-950/95 via-slate-900/85 to-cyan-950/60'
      : 'from-slate-800/80 via-cyan-950/50 to-slate-900/90';
  }
  if (icon === 'cloudy' || icon === 'fog') {
    return phase === 'night'
      ? 'from-slate-950/95 via-slate-900/90 to-slate-950/95'
      : 'from-slate-800/85 via-slate-800/75 to-slate-900/95';
  }
  if (phase === 'dawn') return 'from-indigo-950/90 via-rose-950/50 to-amber-950/40';
  if (phase === 'dusk') return 'from-slate-950/90 via-amber-950/55 to-indigo-950/80';
  if (phase === 'night') return 'from-slate-950/95 via-indigo-950/75 to-slate-950/95';
  return 'from-sky-900/80 via-indigo-950/60 to-slate-900/95';
}

export type ScenePhase = 'night' | 'dawn' | 'day' | 'dusk';
export type ScenePrecipitationKind = 'none' | 'drizzle' | 'rain' | 'sleet' | 'snow';

export interface ScenePalette {
  top: string;
  mid: string;
  bottom: string;
  horizonGlow: string;
}

export interface WeatherSceneDescriptor {
  phase: ScenePhase;
  /** 0..1 weight near sunrise/sunset for smooth dawn/dusk transitions. */
  twilightWeight: number;
  sky: ScenePalette;
  celestial: {
    body: 'sun' | 'moon';
    /** 0..1 progress along the sky arc (0 = rise, 0.5 = zenith, 1 = set). */
    position: number;
    moon: MoonPhase;
  };
  stars: {
    visible: boolean;
    /** 0..1 opacity based on darkness and sky clarity. */
    opacity: number;
  };
  clouds: {
    /** 0..1 cloud coverage. */
    cover: number;
    count: number;
    opacity: number;
    /** 0..1 normalized drift speed from wind. */
    driftSpeed: number;
    stormy: boolean;
  };
  precipitation: {
    kind: ScenePrecipitationKind;
    /** 0..1 intensity. */
    intensity: number;
  };
  thunder: {
    active: boolean;
    intensity: number;
  };
  fog: {
    active: boolean;
    opacity: number;
  };
}

function clamp01(n: number): number {
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(1, n));
}

function defaultCloudCover(icon: WeatherIcon): number {
  switch (icon) {
    case 'clear': return 0.05;
    case 'partly_cloudy': return 0.45;
    case 'fog': return 0.7;
    case 'cloudy':
    case 'drizzle':
    case 'rain':
    case 'sleet':
    case 'snow':
      return 0.85;
    case 'storm':
      return 0.95;
  }
}

function scenePaletteFor(phase: ScenePhase, icon: WeatherIcon, fogActive: boolean): ScenePalette {
  if (icon === 'storm') {
    return { top: '#0b1020', mid: '#1e1b3a', bottom: '#0f172a', horizonGlow: '#4c1d95' };
  }
  if (icon === 'rain' || icon === 'drizzle' || icon === 'sleet') {
    return phase === 'night'
      ? { top: '#080e1a', mid: '#132033', bottom: '#0c1624', horizonGlow: '#1e3a5f' }
      : { top: '#1a293d', mid: '#233c54', bottom: '#152436', horizonGlow: '#385e7a' };
  }
  if (icon === 'snow') {
    return phase === 'night'
      ? { top: '#0a111f', mid: '#18283b', bottom: '#111d2b', horizonGlow: '#294861' }
      : { top: '#24364a', mid: '#385169', bottom: '#1e3040', horizonGlow: '#6b8fa8' };
  }
  if (fogActive || icon === 'cloudy') {
    return phase === 'night'
      ? { top: '#0c111b', mid: '#18202c', bottom: '#101620', horizonGlow: '#2b3648' }
      : { top: '#25303d', mid: '#3a4857', bottom: '#232c38', horizonGlow: '#64748b' };
  }
  if (phase === 'dawn') {
    return { top: '#161b3a', mid: '#4c2c4d', bottom: '#7c3f38', horizonGlow: '#f59e0b' };
  }
  if (phase === 'dusk') {
    return { top: '#111633', mid: '#45274a', bottom: '#6e323c', horizonGlow: '#fb923c' };
  }
  if (phase === 'night') {
    return { top: '#060a17', mid: '#0f1833', bottom: '#162344', horizonGlow: '#1e3a8a' };
  }
  return { top: '#0c3b66', mid: '#15548a', bottom: '#1e6aa3', horizonGlow: '#38bdf8' };
}

/**
 * Derive a structured, deterministic scene descriptor from a forecast and timestamp.
 * Pure helper shared by the web `WeatherScene` component and the Android widget.
 */
export function sceneFor(forecast: WeatherResponse, now?: number): WeatherSceneDescriptor {
  const current = forecast.current;
  const today = forecast.daily[0];
  const tomorrow = forecast.daily[1];
  const offset = forecast.utc_offset_seconds || 0;
  const t = now ?? current.ts ?? forecast.fetched_at ?? Math.floor(Date.now() / 1000);

  const sunriseTs = parseLocalIsoTs(today?.sunrise, offset);
  const sunsetTs = parseLocalIsoTs(today?.sunset, offset);
  const nextSunriseTs = parseLocalIsoTs(tomorrow?.sunrise, offset) ?? (sunriseTs != null ? sunriseTs + 86400 : null);

  const twilightWindow = 3600; // ±60 min around sunrise/sunset
  const isDayBySun = sunriseTs != null && sunsetTs != null && sunsetTs > sunriseTs
    ? t >= sunriseTs && t <= sunsetTs
    : Boolean(current.is_day);

  let phase: ScenePhase = isDayBySun ? 'day' : 'night';
  let twilightWeight = 0;
  if (sunriseTs != null && Math.abs(t - sunriseTs) <= twilightWindow) {
    phase = 'dawn';
    twilightWeight = clamp01(1 - Math.abs(t - sunriseTs) / twilightWindow);
  } else if (sunsetTs != null && Math.abs(t - sunsetTs) <= twilightWindow) {
    phase = 'dusk';
    twilightWeight = clamp01(1 - Math.abs(t - sunsetTs) / twilightWindow);
  }

  let arcPosition = 0.5;
  if (isDayBySun) {
    if (sunriseTs != null && sunsetTs != null && sunsetTs > sunriseTs) {
      arcPosition = clamp01((t - sunriseTs) / (sunsetTs - sunriseTs));
    }
  } else if (sunsetTs != null && sunriseTs != null) {
    if (t >= sunsetTs && nextSunriseTs != null && nextSunriseTs > sunsetTs) {
      arcPosition = clamp01((t - sunsetTs) / (nextSunriseTs - sunsetTs));
    } else {
      const prevSunsetTs = sunsetTs - 86400;
      if (sunriseTs > prevSunsetTs) {
        arcPosition = clamp01((t - prevSunsetTs) / (sunriseTs - prevSunsetTs));
      }
    }
  }

  const moon: MoonPhase = {
    phase: today?.moon_phase ?? current.moon_phase ?? 'First Quarter',
    illumination: today?.moon_illumination ?? current.moon_illumination ?? 50,
    age_days: today?.moon_age_days ?? current.moon_age_days ?? 7,
  };

  const rawCloud = current.cloud ?? today?.cloud;
  const cover = rawCloud != null && Number.isFinite(rawCloud)
    ? clamp01(rawCloud / 100)
    : defaultCloudCover(current.icon);

  const windMax = forecast.units?.system === 'metric' ? 45 : 30;
  const driftSpeed = clamp01(Math.max(0.15, (current.wind ?? 5) / windMax));

  const stormy = current.icon === 'storm' || (current.code != null && [95, 96, 99].includes(current.code));
  const cloudCount = cover <= 0.08 ? 0 : Math.min(6, Math.max(1, Math.round(cover * 6)));
  const cloudOpacity = cover <= 0.08 ? 0 : Number((0.28 + cover * 0.62).toFixed(2));

  let precipKind: ScenePrecipitationKind = 'none';
  if (current.icon === 'drizzle') precipKind = 'drizzle';
  else if (current.icon === 'rain' || current.icon === 'storm') precipKind = 'rain';
  else if (current.icon === 'sleet') precipKind = 'sleet';
  else if (current.icon === 'snow') precipKind = 'snow';
  else if ((current.precip ?? 0) > 0) precipKind = 'rain';

  const precipAmount = current.precip ?? forecast.hourly[0]?.precip ?? 0;
  const precipNorm = forecast.units?.system === 'metric' ? precipAmount / 6 : precipAmount / 0.25;
  let precipIntensity = 0;
  if (precipKind === 'drizzle') precipIntensity = clamp01(Math.max(0.28, precipNorm));
  else if (precipKind === 'rain') precipIntensity = clamp01(Math.max(stormy ? 0.78 : 0.45, precipNorm));
  else if (precipKind === 'sleet') precipIntensity = clamp01(Math.max(0.5, precipNorm));
  else if (precipKind === 'snow') precipIntensity = clamp01(Math.max(0.45, precipNorm));

  const fogActive = current.icon === 'fog' || (current.visibility != null && current.visibility < 2000);
  const fogOpacity = !fogActive
    ? 0
    : current.icon === 'fog'
      ? 0.75
      : clamp01(1 - (current.visibility ?? 1000) / 2000) * 0.75 + 0.15;

  const starsVisible = (phase === 'night' || ((phase === 'dawn' || phase === 'dusk') && twilightWeight < 0.65))
    && cover < 0.75
    && !stormy
    && !fogActive;
  const starDarkness = phase === 'night' ? 1 : clamp01(1 - twilightWeight * 1.4);
  const starsOpacity = starsVisible ? Number((starDarkness * clamp01(1 - cover * 1.1)).toFixed(2)) : 0;

  return {
    phase,
    twilightWeight: Number(twilightWeight.toFixed(2)),
    sky: scenePaletteFor(phase, current.icon, fogActive),
    celestial: {
      body: isDayBySun ? 'sun' : 'moon',
      position: Number(arcPosition.toFixed(3)),
      moon,
    },
    stars: {
      visible: starsVisible,
      opacity: starsOpacity,
    },
    clouds: {
      cover: Number(cover.toFixed(2)),
      count: cloudCount,
      opacity: cloudOpacity,
      driftSpeed: Number(driftSpeed.toFixed(2)),
      stormy,
    },
    precipitation: {
      kind: precipKind,
      intensity: Number(precipIntensity.toFixed(2)),
    },
    thunder: {
      active: stormy,
      intensity: stormy ? 0.85 : 0,
    },
    fog: {
      active: fogActive,
      opacity: Number(fogOpacity.toFixed(2)),
    },
  };
}

