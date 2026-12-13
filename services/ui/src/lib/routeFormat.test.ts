import { describe, it, expect } from 'vitest';
import { arrivalTime, formatRouteDistance, formatRouteDuration, routeLabel, tradeoff } from './routeFormat';
import type { DirectionsRoute } from '../types/api';

/** A full route, so tests can pass any subset of the trade-off fields. */
const route = (fields: Partial<DirectionsRoute>): DirectionsRoute => ({
  duration_s: 17 * 60,
  distance_m: 16_400,
  summary: 'Red Mountain Freeway',
  geometry: [],
  steps: [],
  turns: 6,
  highway_m: 12_000,
  ...fields,
});

describe('routeFormat', () => {
  it('reads distances in feet and miles, and times in minutes and hours', () => {
    expect(formatRouteDistance(30)).toBe('100 ft');
    expect(formatRouteDistance(1408)).toBe('0.9 mi');
    expect(formatRouteDistance(40_000)).toBe('25 mi');
    expect(formatRouteDuration(20)).toBe('1 min');
    expect(formatRouteDuration(3900)).toBe('1 h 5 min');
    expect(formatRouteDuration(7200)).toBe('2 h');
  });

  it('gives the arrival time when leaving now', () => {
    // 17:00 UTC is inside the day in every reasonable test timezone.
    expect(arrivalTime(10 * 60, Date.UTC(2026, 5, 20, 16, 45, 0))).toMatch(/^\d{1,2}:\d{2}/);
  });
});

describe('routeLabel', () => {
  it('says each routing preference in words, and nothing for null', () => {
    expect(routeLabel('fastest')).toBe('Fastest');
    expect(routeLabel('fewest_turns')).toBe('Fewest turns');
    expect(routeLabel('no_highway')).toBe('No highway');
    expect(routeLabel('shortest')).toBe('Shortest');
    expect(routeLabel(null)).toBe('');
    expect(routeLabel(undefined)).toBe('');
  });
});

describe('tradeoff', () => {
  const fastest = route({ label: 'fastest' });

  it('says what an alternative trades: time, turns and highway', () => {
    const alt = route({ duration_s: 20 * 60, turns: 2, highway_m: 0 });
    expect(tradeoff(alt, fastest)).toBe('+3 min, 4 fewer turns, no highway');
  });

  it('lists only the parts that differ', () => {
    const sameButSlower = route({ duration_s: 18 * 60 });
    expect(tradeoff(sameButSlower, fastest)).toBe('+1 min');
    const calmer = route({ duration_s: 18 * 60, turns: 3 });
    expect(tradeoff(calmer, fastest)).toBe('+1 min, 3 fewer turns');
  });

  it('leaves out a highway note when neither route is mostly highway', () => {
    const street = route({ highway_m: 1_000 });
    const slower = route({ duration_s: 19 * 60, highway_m: 2_000 });
    expect(tradeoff(slower, street)).toBe('+2 min');
  });

  it('tells the fastest route it is mostly highway, and says nothing otherwise', () => {
    expect(tradeoff(fastest, fastest)).toBe('Highway most of the way');
    expect(tradeoff(route({ highway_m: 0 }), route({ highway_m: 0 }))).toBe('');
  });

  it('treats a missing turns or highway count as zero', () => {
    const bare = route({ turns: undefined, highway_m: undefined });
    expect(tradeoff(route({ duration_s: 18 * 60 }), bare)).toBe('+1 min');
    expect(tradeoff(bare, route({ turns: 1, highway_m: 0 }))).toBe('1 fewer turns');
  });

  it('rounds the extra time to whole minutes', () => {
    const street = route({ highway_m: 0 });
    expect(tradeoff(route({ duration_s: 17 * 60 + 40, highway_m: 0 }), street)).toBe('+1 min');
    expect(tradeoff(route({ duration_s: 17 * 60 + 29, highway_m: 0 }), street)).toBe('');
  });
});
