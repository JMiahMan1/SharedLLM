export type TileSize = 'small' | 'medium' | 'large';

export interface GalleryMonth {
  /** Year and month, as in 2026-12. */
  key: string;
  label: string;
}

/** The months that have pictures, in the order the gallery shows its days. */
export function monthsOf(dayKeys: string[], thisYear: number): GalleryMonth[] {
  return [...new Set(dayKeys.map((key) => key.slice(0, 7)))]
    .filter((key) => /^\d{4}-\d{2}$/.test(key))
    .map((key) => {
      const [year, month] = key.split('-').map(Number);
      const name = new Date(year, month - 1, 1).toLocaleDateString(undefined, year === thisYear ? { month: 'long' } : { month: 'short', year: 'numeric' });
      return { key, label: name };
    });
}
