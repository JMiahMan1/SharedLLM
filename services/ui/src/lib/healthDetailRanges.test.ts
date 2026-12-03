import { describe, expect, it } from 'vitest';
import {
  buildDetailBuckets,
  detailStats,
  goalPerBucket,
  rangeChangeInsight,
  sampleDay,
} from './healthDetailRanges';
import type { HealthMetricSample } from '../types/api';

function sample(recorded_at: string, value: number): HealthMetricSample {
  return {
    id: 1,
    user_id: 'alex',
    metric: 'water',
    value,
    unit: 'ml',
    recorded_at,
    source: 'manual',
    external_id: null,
    metadata: {},
  };
}

describe('health detail range folding', () => {
  it('sums several readings on the same day into one bucket', () => {
    const buckets = buildDetailBuckets(
      [sample('2026-10-22T08:00:00', 250), sample('2026-10-22T12:00:00', 500)],
      'W',
      '2026-10-22',
    );
    expect(buckets).toHaveLength(7);
    expect(buckets[buckets.length - 1]).toMatchObject({ key: '2026-10-22', value: 750 });
  });

  it('keeps a quiet day as an explicit zero instead of closing the axis', () => {
    const buckets = buildDetailBuckets([sample('2026-10-22T08:00:00', 250)], 'W', '2026-10-22');
    expect(buckets).toHaveLength(7);
    expect(buckets.slice(0, 6).every((bucket) => bucket.value === 0)).toBe(true);
  });

  it('cuts the day axis at the current hour rather than drawing future hours', () => {
    const buckets = buildDetailBuckets(
      [sample(`${new Date().toISOString().slice(0, 10)}T00:05:00`, 100)],
      'D',
    );
    const nowHour = new Date().getHours();
    expect(buckets).toHaveLength(nowHour + 1);
  });

  it('folds a quarter into weeks and a year into calendar months', () => {
    const quarter = buildDetailBuckets([sample('2026-10-22T08:00:00', 100)], '3M', '2026-10-22');
    expect(quarter).toHaveLength(13);
    expect(quarter[quarter.length - 1].value).toBe(100);

    const year = buildDetailBuckets([sample('2026-10-22T08:00:00', 100)], 'Y', '2026-10-22');
    expect(year).toHaveLength(12);
    expect(year[year.length - 1]).toMatchObject({ key: '2026-10', value: 100 });
  });

  it('reports total, average over active buckets and the best bucket', () => {
    const stats = detailStats([
      { key: 'a', label: 'Mon', value: 0 },
      { key: 'b', label: 'Tue', value: 200 },
      { key: 'c', label: 'Wed', value: 400 },
    ]);
    expect(stats.total).toBe(600);
    expect(stats.average).toBe(300);
    expect(stats.activeBuckets).toBe(2);
    expect(stats.best).toMatchObject({ key: 'c', value: 400 });
  });

  it('scales the goal to the bucket length', () => {
    expect(goalPerBucket('D', 2400)).toBe(2400);
    expect(goalPerBucket('W', 2400)).toBe(2400);
    expect(goalPerBucket('3M', 2400)).toBe(16_800);
    expect(goalPerBucket('Y', 2400)).toBe(72_000);
    expect(goalPerBucket('W', 0)).toBe(0);
  });

  it('phrases a change against the previous window, and stays quiet without one', () => {
    expect(rangeChangeInsight(1120, 1000, 'water', 'W')).toBe('12% more water than last week.');
    expect(rangeChangeInsight(800, 1000, 'water', 'W')).toBe('20% less water than last week.');
    expect(rangeChangeInsight(1000, 1000, 'water', 'M')).toBe('About the same water as last month.');
    expect(rangeChangeInsight(1000, 0, 'water', 'W')).toBeNull();
    expect(rangeChangeInsight(0, 1000, 'water', 'W')).toBeNull();
  });

  it('falls back to the date prefix when an instant cannot be parsed', () => {
    expect(sampleDay(sample('not-a-date', 1))).toBe('not-a-date');
  });
});
