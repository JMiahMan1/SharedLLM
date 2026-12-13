/** Distances and times for routes, the way the household reads them (miles). */

import type { DirectionsRoute } from '../types/api';

const FEET_PER_M = 3.28084;
const M_PER_MILE = 1609.344;

/** "450 ft", "0.8 mi", "12 mi". */
export function formatRouteDistance(m: number): string {
  if (m < 160) return `${Math.max(50, Math.round((m * FEET_PER_M) / 50) * 50)} ft`;
  const miles = m / M_PER_MILE;
  return miles < 10 ? `${miles.toFixed(1)} mi` : `${Math.round(miles)} mi`;
}

/** "4 min", "1 h 5 min". */
export function formatRouteDuration(s: number): string {
  const mins = Math.max(1, Math.round(s / 60));
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const rest = mins % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
}

/** "3:42 PM", when leaving now. */
export function arrivalTime(durationS: number, now: number): string {
  return new Date(now + durationS * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/** The routing preference in words, for a route card; nothing when unnamed. */
export function routeLabel(label: DirectionsRoute['label']): string {
  switch (label) {
    case 'fastest':
      return 'Fastest';
    case 'fewest_turns':
      return 'Fewest turns';
    case 'no_highway':
      return 'No highway';
    case 'shortest':
      return 'Shortest';
    default:
      return '';
  }
}

/** The fields the trade-off line reads: time, turns and highway running. */
type TradeoffFields = Pick<DirectionsRoute, 'duration_s' | 'distance_m' | 'turns' | 'highway_m'>;

/** Above this share of its distance a route reads as "mostly highway". */
const HIGHWAY_SHARE = 0.6;

/** Metres of a route on motorways and trunk roads, as a share of it. */
function highwayShare(route: Pick<TradeoffFields, 'highway_m' | 'distance_m'>): number {
  if (!route.distance_m) return 0;
  return (route.highway_m ?? 0) / route.distance_m;
}

/**
 * What a route costs against the fastest one: "+3 min, 4 fewer turns, no
 * highway". Only the parts that actually differ; the fastest has nothing to
 * differ against, so it says what it is instead ("Highway most of the way")
 * or nothing at all.
 */
export function tradeoff(route: TradeoffFields, fastest: TradeoffFields): string {
  const parts: string[] = [];
  const extraMin = Math.round((route.duration_s - fastest.duration_s) / 60);
  if (extraMin > 0) parts.push(`+${extraMin} min`);
  const fewerTurns = (fastest.turns ?? 0) - (route.turns ?? 0);
  if (fewerTurns > 0) parts.push(`${fewerTurns} fewer turn${fewerTurns === 1 ? '' : 's'}`);
  if (highwayShare(fastest) > HIGHWAY_SHARE && highwayShare(route) <= HIGHWAY_SHARE) parts.push('no highway');
  if (parts.length) return parts.join(', ');
  return highwayShare(route) > HIGHWAY_SHARE ? 'Highway most of the way' : '';
}
