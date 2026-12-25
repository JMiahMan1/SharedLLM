import type { MemoryPhoto } from '../../types/api';

/** One photo for each year, oldest first: the best loved, or the one in the middle of the year. */
export function yearByYear<T extends MemoryPhoto>(photos: T[]): T[] {
  const years = new Map<number, T[]>();
  for (const photo of photos) {
    const year = new Date(photo.taken * 1000).getUTCFullYear();
    years.set(year, [...(years.get(year) ?? []), photo]);
  }
  return [...years.entries()].sort(([a], [b]) => a - b).map(([, all]) => {
    const loved = all.reduce((best, one) => ((one.hearts ?? 0) > (best.hearts ?? 0) ? one : best), all[0]);
    return loved.hearts ? loved : all[Math.floor((all.length - 1) / 2)];
  });
}
