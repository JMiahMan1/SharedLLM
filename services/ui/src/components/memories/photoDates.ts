/** Dates of family photos. The server gives the camera's own clock written as UTC, so they are read in UTC. */
export function photoMonth(taken: number): string {
  return new Date(taken * 1000).toISOString().slice(0, 7);
}

export function photoDay(taken: number): string {
  return new Date(taken * 1000).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
}

export function monthName(month: string, style: 'long' | 'month' = 'long'): string {
  return new Date(`${month}-01T00:00:00Z`).toLocaleDateString(undefined, {
    month: 'long', ...(style === 'long' ? { year: 'numeric' } : {}), timeZone: 'UTC',
  });
}
