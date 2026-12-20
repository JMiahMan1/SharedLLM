/**
 * Recurrence helpers for alarms/reminders.
 *
 * The server stores `expires_at` as the next fire instant (UTC ISO string) and
 * advances it after each firing. The UI still needs to compute the true next
 * occurrence defensively so a repeating alarm never renders as a stale/past
 * "0:00" or "expired" item when the client is ahead of the next poll / across a
 * DST boundary. All calendar-based rules advance in LOCAL wall-clock time so a
 * "7:30 AM daily" alarm stays at 7:30 AM across DST transitions; interval rules
 * ("every 2 hours") advance by fixed duration.
 */

export type RecurrenceKind =
  | 'daily'
  | 'weekdays'
  | 'weekends'
  | 'weekly'
  | 'biweekly'
  | 'monthly'
  | 'yearly'
  | 'interval';

export interface ParsedRecurrence {
  kind: RecurrenceKind;
  /** For interval rules: milliseconds to step. */
  intervalMs?: number;
  /** Human label, e.g. "Daily", "Every 2 hours". */
  label: string;
}

const EVERY_RE = /every\s+(\d+)\s*(minute|min|hour|hr|day|week)s?/i;

function capFirst(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function plural(n: number, unit: string): string {
  return `${n} ${unit}${n === 1 ? '' : 's'}`;
}

export function parseRecurrence(rule: string | null | undefined): ParsedRecurrence | null {
  const raw = (rule ?? '').trim();
  if (!raw) return null;
  const lc = raw.toLowerCase();

  const every = lc.match(EVERY_RE);
  if (every) {
    const n = Math.max(1, parseInt(every[1], 10));
    const unit = every[2];
    const msMap: Record<string, number> = {
      minute: 60_000,
      min: 60_000,
      hour: 3_600_000,
      hr: 3_600_000,
      day: 86_400_000,
      week: 7 * 86_400_000,
    };
    const unitLabel: Record<string, string> = {
      minute: 'minute',
      min: 'minute',
      hour: 'hour',
      hr: 'hour',
      day: 'day',
      week: 'week',
    };
    const intervalMs = msMap[unit];
    if (intervalMs) {
      return { kind: 'interval', intervalMs: n * intervalMs, label: `Every ${plural(n, unitLabel[unit])}` };
    }
  }

  if (lc.includes('weekday')) return { kind: 'weekdays', label: 'Weekdays' };
  if (lc.includes('weekend')) return { kind: 'weekends', label: 'Weekends' };
  if (lc.includes('biweek') || lc.includes('bi-week')) return { kind: 'biweekly', label: 'Every 2 weeks' };
  if (lc.includes('yearly') || lc.includes('annual')) return { kind: 'yearly', label: 'Yearly' };
  if (lc.includes('monthly') || lc.includes('month')) return { kind: 'monthly', label: 'Monthly' };
  if (lc.includes('weekly') || lc.includes('week')) return { kind: 'weekly', label: 'Weekly' };
  if (lc.includes('hourly') || /\bhour\b/.test(lc)) return { kind: 'interval', intervalMs: 3_600_000, label: 'Hourly' };
  if (lc.includes('daily') || lc.includes('day')) return { kind: 'daily', label: 'Daily' };

  // Unknown but present: treat as repeating (server falls back to daily) and
  // surface the raw rule as a readable label so we never hide the cadence.
  return { kind: 'daily', label: capFirst(raw) };
}

export function isRepeating(recurrence: string | null | undefined): boolean {
  return Boolean((recurrence ?? '').trim());
}

export function describeRecurrence(rule: string | null | undefined): string | null {
  const parsed = parseRecurrence(rule);
  return parsed ? parsed.label : null;
}

function isWeekday(d: Date): boolean {
  const day = d.getDay();
  return day >= 1 && day <= 5;
}

function isWeekend(d: Date): boolean {
  const day = d.getDay();
  return day === 0 || day === 6;
}

function addLocalDays(base: Date, days: number): Date {
  const next = new Date(base.getTime());
  next.setDate(next.getDate() + days);
  return next;
}

function addLocalMonths(base: Date, months: number): Date {
  const next = new Date(base.getTime());
  const dayOfMonth = next.getDate();
  next.setDate(1);
  next.setMonth(next.getMonth() + months);
  // Clamp to last day of target month (e.g. Jan 31 + 1 month -> Feb 28/29).
  const lastDay = new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate();
  next.setDate(Math.min(dayOfMonth, lastDay));
  return next;
}

function addLocalYears(base: Date, years: number): Date {
  const next = new Date(base.getTime());
  const month = next.getMonth();
  const day = next.getDate();
  next.setFullYear(next.getFullYear() + years);
  // Handle Feb 29 -> non-leap year.
  if (next.getMonth() !== month) {
    next.setDate(0); // last day of previous month
  } else {
    const lastDay = new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate();
    next.setDate(Math.min(day, lastDay));
  }
  return next;
}

function stepOnce(prev: Date, parsed: ParsedRecurrence): Date {
  switch (parsed.kind) {
    case 'daily':
      return addLocalDays(prev, 1);
    case 'weekly':
      return addLocalDays(prev, 7);
    case 'biweekly':
      return addLocalDays(prev, 14);
    case 'weekdays': {
      let next = addLocalDays(prev, 1);
      while (!isWeekday(next)) next = addLocalDays(next, 1);
      return next;
    }
    case 'weekends': {
      let next = addLocalDays(prev, 1);
      while (!isWeekend(next)) next = addLocalDays(next, 1);
      return next;
    }
    case 'monthly':
      return addLocalMonths(prev, 1);
    case 'yearly':
      return addLocalYears(prev, 1);
    case 'interval':
      return new Date(prev.getTime() + (parsed.intervalMs ?? 86_400_000));
    default:
      return addLocalDays(prev, 1);
  }
}

/**
 * Compute the next future occurrence of a recurring alarm.
 *
 * @param anchor - The scheduled/expires instant (the alarm's wall-clock anchor).
 * @param rule - Recurrence rule string.
 * @param now - Current time (defaults to Date.now()).
 * @returns The next occurrence at/after now, or null for non-repeating/invalid.
 */
export function nextOccurrence(anchor: Date, rule: string | null | undefined, now: Date = new Date()): Date | null {
  const parsed = parseRecurrence(rule);
  if (!parsed) return null;
  if (Number.isNaN(anchor.getTime())) return null;

  const nowMs = now.getTime();
  // Already in the future: this is the next occurrence.
  if (anchor.getTime() > nowMs) return anchor;

  // Advance from the anchor until strictly in the future. Cap iterations to
  // avoid an infinite loop on a bogus rule/anchor.
  let cursor = new Date(anchor.getTime());
  for (let i = 0; i < 2000; i += 1) {
    const next = stepOnce(cursor, parsed);
    // Guard against non-advancing rules (should not happen).
    if (next.getTime() <= cursor.getTime()) {
      return new Date(nowMs + (parsed.intervalMs ?? 86_400_000));
    }
    cursor = next;
    if (cursor.getTime() > nowMs) return cursor;
  }

  // Extreme fallback: push to a sane future point.
  return new Date(nowMs + (parsed.intervalMs ?? 86_400_000));
}

function startOfLocalDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

function dayDiff(from: Date, to: Date): number {
  const msPerDay = 86_400_000;
  return Math.round((startOfLocalDay(to).getTime() - startOfLocalDay(from).getTime()) / msPerDay);
}

export function formatClockTime(date: Date, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit' }).format(date);
}

export function formatWeekday(date: Date, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(date);
}

/**
 * Human-friendly occurrence label like "Today, 6:30 AM", "Tomorrow, 6:30 AM",
 * "Mon, 6:30 AM".
 */
export function formatOccurrence(date: Date, now: Date = new Date(), locale?: string): string {
  const time = formatClockTime(date, locale);
  const diff = dayDiff(now, date);
  if (diff === 0) return `Today, ${time}`;
  if (diff === 1) return `Tomorrow, ${time}`;
  if (diff === -1) return `Yesterday, ${time}`;
  if (diff > 1 && diff < 7) return `${formatWeekday(date, locale)}, ${time}`;
  const datePart = new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric' }).format(date);
  return `${datePart}, ${time}`;
}

/**
 * Relative countdown label. Returns null when not useful (past, or very far away
 * where the absolute label is clearer).
 */
export function formatRelative(date: Date, now: Date = new Date()): string | null {
  const diffMs = date.getTime() - now.getTime();
  if (diffMs <= 0) return null;
  const totalMinutes = Math.floor(diffMs / 60_000);
  const totalSeconds = Math.floor(diffMs / 1000);
  if (totalMinutes < 1) return totalSeconds <= 30 ? 'in under a minute' : 'in 1 min';
  if (totalMinutes < 60) return `in ${totalMinutes} min`;
  const hours = Math.floor(totalMinutes / 60);
  const mins = totalMinutes % 60;
  if (hours < 24) return mins > 0 ? `in ${hours}h ${mins}m` : `in ${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) {
    const remHours = hours % 24;
    return remHours > 0 ? `in ${days}d ${remHours}h` : `in ${days}d`;
  }
  return null;
}

export interface DisplayOccurrence {
  next: Date | null;
  /** True when the source anchor was in the past and we rolled forward. */
  rolledForward: boolean;
  recurrenceLabel: string | null;
}

/**
 * Resolve the display occurrence for a timer/alarm record.
 * For repeating items, rolls a past anchor forward to the next real occurrence.
 * For one-shot items, returns the anchor as-is (even if past) so callers can
 * decide how to render missed/expired states.
 */
export function resolveDisplayOccurrence(
  expiresAt: string | null | undefined,
  recurrence: string | null | undefined,
  now: Date = new Date(),
): DisplayOccurrence {
  const recurrenceLabel = describeRecurrence(recurrence);
  if (!expiresAt) return { next: null, rolledForward: false, recurrenceLabel };
  const anchor = new Date(expiresAt);
  if (Number.isNaN(anchor.getTime())) return { next: null, rolledForward: false, recurrenceLabel };

  if (isRepeating(recurrence)) {
    const next = nextOccurrence(anchor, recurrence, now);
    if (!next) return { next: anchor, rolledForward: false, recurrenceLabel };
    return { next, rolledForward: next.getTime() !== anchor.getTime(), recurrenceLabel };
  }
  return { next: anchor, rolledForward: false, recurrenceLabel: null };
}

export function formatNextOccurrenceLabel(
  expiresAt: string | null | undefined,
  recurrence: string | null | undefined,
  now: Date = new Date(),
  locale?: string,
): { primary: string; secondary: string | null; relative: string | null; next: Date | null } {
  const { next, recurrenceLabel } = resolveDisplayOccurrence(expiresAt, recurrence, now);
  if (!next) return { primary: 'Time not set', secondary: recurrenceLabel, relative: null, next: null };
  const primary = formatOccurrence(next, now, locale);
  const relative = formatRelative(next, now);
  return { primary, secondary: recurrenceLabel ? `Repeats ${recurrenceLabel.toLowerCase()}` : null, relative, next };
}
