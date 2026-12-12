/** Distances and times for routes, the way the household reads them (miles). */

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
