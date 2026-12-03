/**
 * Range folding for the Health detail pages.
 *
 * The dashboard cards answer "how am I doing today". A detail page answers
 * "how has this been going", which means the same metric has to be folded into
 * day, week, month, quarter and year buckets. Doing that here keeps the pages
 * presentational and makes the arithmetic testable.
 *
 * Health metric samples arrive newest first, one row per reading. Water and
 * active minutes can have several readings a day, so buckets sum them; sleep
 * duration is one reading per night, so summing is harmless. Missing days are
 * kept as explicit zero buckets so the axis keeps its shape instead of
 * compressing a quiet week into a shorter one.
 */

import { localDay, shiftDay } from './healthHub';
import type { HealthMetricSample, StepRange } from '../types/api';

/** How many days each range covers. */
export const DETAIL_RANGE_DAYS: Record<StepRange, number> = {
  D: 1,
  W: 7,
  M: 30,
  '3M': 90,
  Y: 365,
};

/** Human phrase for the window, used in insights and headings. */
export const DETAIL_RANGE_LABEL: Record<StepRange, string> = {
  D: 'today',
  W: 'this week',
  M: 'this month',
  '3M': 'the last 3 months',
  Y: 'this year',
};

/** Short title-case label for a detail page header, e.g. "3 Months". */
export const DETAIL_RANGE_TITLE: Record<StepRange, string> = {
  D: 'Day',
  W: 'Week',
  M: 'Month',
  '3M': '3 Months',
  Y: 'Year',
};

export interface DetailBucket {
  /** Stable key, e.g. a day, an hour or a month. */
  key: string;
  /** Short label for the chart edge and the tooltip. */
  label: string;
  value: number;
}

/** One already-summarised day, e.g. a night's sleep or a day's calories. */
export interface DayPoint {
  day: string;
  value: number;
}

export interface DetailStats {
  total: number;
  /** Average per bucket that actually has a reading. */
  average: number;
  best: DetailBucket | null;
  activeBuckets: number;
}

/** The household-local day of a sample, falling back to its date prefix. */
export function sampleDay(sample: HealthMetricSample): string {
  const parsed = new Date(sample.recorded_at);
  if (Number.isNaN(parsed.getTime())) return sample.recorded_at.slice(0, 10);
  return localDay(parsed);
}

function sumByDay(samples: HealthMetricSample[]): Map<string, number> {
  const days = new Map<string, number>();
  for (const sample of samples) {
    const day = sampleDay(sample);
    days.set(day, (days.get(day) ?? 0) + Number(sample.value || 0));
  }
  return days;
}

function weekdayShort(day: string): string {
  const parsed = new Date(`${day}T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return day;
  return parsed.toLocaleDateString(undefined, { weekday: 'short' });
}

function monthShort(key: string): string {
  const parsed = new Date(`${key}-01T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return key;
  return parsed.toLocaleDateString(undefined, { month: 'short' });
}

/**
 * Fold readings into the buckets a chart can draw for `range`.
 *
 * `endDay` is injectable so tests and the page agree on "today" without
 * depending on the wall clock.
 */
export function buildDetailBuckets(
  samples: HealthMetricSample[],
  range: StepRange,
  endDay: string = localDay(),
): DetailBucket[] {
  const days = DETAIL_RANGE_DAYS[range];

  if (range === 'D') {
    const byHour = new Array<number>(24).fill(0);
    for (const sample of samples) {
      if (sampleDay(sample) !== endDay) continue;
      const parsed = new Date(sample.recorded_at);
      const hour = Number.isNaN(parsed.getTime()) ? 0 : parsed.getHours();
      byHour[hour] += Number(sample.value || 0);
    }
    // Future hours are not "zero activity"; they have not happened yet. Cut
    // the axis at the current hour when the range ends today.
    const now = new Date();
    const lastHour = endDay === localDay(now) ? now.getHours() : 23;
    return byHour.slice(0, lastHour + 1).map((value, hour) => ({
      key: `${endDay}T${String(hour).padStart(2, '0')}`,
      label: hour === 0 ? '12a' : hour < 12 ? `${hour}a` : hour === 12 ? '12p' : `${hour - 12}p`,
      value,
    }));
  }

  if (range === 'W' || range === 'M') {
    const byDay = sumByDay(samples);
    const start = shiftDay(endDay, -(days - 1));
    const buckets: DetailBucket[] = [];
    for (let i = 0; i < days; i += 1) {
      const day = shiftDay(start, i);
      buckets.push({
        key: day,
        label: range === 'W' ? weekdayShort(day) : day.slice(8),
        value: byDay.get(day) ?? 0,
      });
    }
    return buckets;
  }

  if (range === '3M') {
    const byDay = sumByDay(samples);
    const weeks = Math.ceil(days / 7);
    const start = shiftDay(endDay, -(weeks * 7 - 1));
    const buckets: DetailBucket[] = [];
    for (let i = 0; i < weeks; i += 1) {
      const first = shiftDay(start, i * 7);
      let value = 0;
      for (let d = 0; d < 7; d += 1) value += byDay.get(shiftDay(first, d)) ?? 0;
      buckets.push({ key: first, label: `${first.slice(5)}`, value });
    }
    return buckets;
  }

  // A year, by calendar month, oldest first. Months with no readings stay at
  // zero so a gap is visible rather than silently closed up.
  const byDay = sumByDay(samples);
  const buckets: DetailBucket[] = [];
  const end = new Date(`${endDay}T12:00:00`);
  for (let i = 11; i >= 0; i -= 1) {
    const monthDate = new Date(end.getFullYear(), end.getMonth() - i, 1);
    const key = `${monthDate.getFullYear()}-${String(monthDate.getMonth() + 1).padStart(2, '0')}`;
    let value = 0;
    for (const [day, amount] of byDay) {
      if (day.startsWith(key)) value += amount;
    }
    buckets.push({ key, label: monthShort(key), value });
  }
  return buckets;
}

/**
 * Fold a day-per-point series into chart buckets.
 *
 * Sleep, calories and active minutes are already one number per day, so they do
 * not need sample-level summing. `mode: 'average'` keeps a weekly or monthly
 * bucket in the metric's own unit (minutes of sleep, calories a day) instead of
 * adding a week of nights into a meaningless 3,150 minutes.
 */
export function buildPointBuckets(
  points: DayPoint[],
  range: StepRange,
  endDay: string = localDay(),
  mode: 'sum' | 'average' = 'sum',
): DetailBucket[] {
  const sums = new Map<string, number>();
  const counts = new Map<string, number>();
  for (const point of points) {
    const day = point.day.slice(0, 10);
    if (!Number.isFinite(point.value)) continue;
    sums.set(day, (sums.get(day) ?? 0) + point.value);
    counts.set(day, (counts.get(day) ?? 0) + 1);
  }

  const valueFor = (keys: string[]): number => {
    let total = 0;
    let count = 0;
    for (const key of keys) {
      total += sums.get(key) ?? 0;
      count += counts.get(key) ?? 0;
    }
    if (mode === 'average') return count ? total / count : 0;
    return total;
  };

  if (range === 'D') {
    return [{ key: endDay, label: 'Today', value: valueFor([endDay]) }];
  }

  if (range === 'W' || range === 'M') {
    const days = DETAIL_RANGE_DAYS[range];
    const start = shiftDay(endDay, -(days - 1));
    const buckets: DetailBucket[] = [];
    for (let i = 0; i < days; i += 1) {
      const day = shiftDay(start, i);
      buckets.push({
        key: day,
        label: range === 'W' ? weekdayShort(day) : day.slice(8),
        value: valueFor([day]),
      });
    }
    return buckets;
  }

  if (range === '3M') {
    const weeks = Math.ceil(DETAIL_RANGE_DAYS['3M'] / 7);
    const start = shiftDay(endDay, -(weeks * 7 - 1));
    const buckets: DetailBucket[] = [];
    for (let i = 0; i < weeks; i += 1) {
      const first = shiftDay(start, i * 7);
      const keys = Array.from({ length: 7 }, (_, d) => shiftDay(first, d));
      buckets.push({ key: first, label: first.slice(5), value: valueFor(keys) });
    }
    return buckets;
  }

  const buckets: DetailBucket[] = [];
  const end = new Date(`${endDay}T12:00:00`);
  for (let i = 11; i >= 0; i -= 1) {
    const monthDate = new Date(end.getFullYear(), end.getMonth() - i, 1);
    const key = `${monthDate.getFullYear()}-${String(monthDate.getMonth() + 1).padStart(2, '0')}`;
    const keys = Array.from(sums.keys()).filter((day) => day.startsWith(key));
    buckets.push({ key, label: monthShort(key), value: valueFor(keys) });
  }
  return buckets;
}

/** Total, active-bucket average and the best bucket. */
export function detailStats(buckets: DetailBucket[]): DetailStats {
  let total = 0;
  let activeBuckets = 0;
  let best: DetailBucket | null = null;
  for (const bucket of buckets) {
    total += bucket.value;
    if (bucket.value > 0) activeBuckets += 1;
    if (!best || bucket.value > best.value) best = bucket;
  }
  return {
    total,
    average: activeBuckets ? total / activeBuckets : 0,
    best: best && best.value > 0 ? best : null,
    activeBuckets,
  };
}

/** The same goal expressed per chart bucket (a week of days is seven goals). */
export function goalPerBucket(range: StepRange, dailyGoal: number): number {
  if (!Number.isFinite(dailyGoal) || dailyGoal <= 0) return 0;
  if (range === '3M') return dailyGoal * 7;
  if (range === 'Y') return dailyGoal * 30;
  return dailyGoal;
}

/**
 * A plain-language comparison against the window before.
 *
 * Returns null when either window is empty: "up 100%" from nothing is noise,
 * not an insight. The sentence names the direction, the size and the thing.
 */
export function rangeChangeInsight(
  currentTotal: number,
  previousTotal: number,
  noun: string,
  range: StepRange,
): string | null {
  if (!previousTotal || !currentTotal || previousTotal <= 0) return null;
  const change = Math.round(((currentTotal - previousTotal) / previousTotal) * 100);
  if (Math.abs(change) < 3) return `About the same ${noun} as ${previousPeriodLabel(range)}.`;
  const direction = change > 0 ? 'more' : 'less';
  return `${Math.abs(change)}% ${direction} ${noun} than ${previousPeriodLabel(range)}.`;
}

function previousPeriodLabel(range: StepRange): string {
  switch (range) {
    case 'D':
      return 'yesterday';
    case 'W':
      return 'last week';
    case 'M':
      return 'last month';
    case '3M':
      return 'the previous 3 months';
    default:
      return 'last year';
  }
}
