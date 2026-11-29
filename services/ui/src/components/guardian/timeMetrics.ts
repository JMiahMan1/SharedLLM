import type { GuardianMetricDay } from '../../types/api';

function weekday(day: string): string {
  const parsed = new Date(`${day}T12:00:00`);
  return Number.isNaN(parsed.getTime()) ? day.slice(5) : parsed.toLocaleDateString(undefined, { weekday: 'short' });
}

/** The chart rows: use and granted time stacked, with the limit on the same scale. */
export function metricRows(days: GuardianMetricDay[]): Array<Record<string, string | number | null>> {
  return days.map((day) => ({
    label: weekday(day.day),
    day: day.day,
    used: day.used_min,
    extra: day.extra_min,
    limit: day.limit_min,
  }));
}
