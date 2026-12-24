// "On this day": the pictures whose day and month match today's, from earlier
// years. Pure thinking over plain facts, so any gallery can use it; it holds
// no picture data itself.
import { pictureTime, type Orderable } from './slideshowModel';

export interface OnThisDayEntry<T> {
  picture: T;
  /** How many years back this memory sits: 1 for last year, and so on. */
  yearsAgo: number;
}

/**
 * The pictures from this day in earlier years, oldest memory first. A picture
 * taken today counts for next year, not now.
 */
export function onThisDay<T extends Orderable>(pictures: T[], nowSeconds: number): Array<OnThisDayEntry<T>> {
  const now = new Date(nowSeconds * 1000);
  const entries: Array<OnThisDayEntry<T>> = [];
  for (const picture of pictures) {
    const date = new Date(pictureTime(picture) * 1000);
    if (date.getMonth() === now.getMonth() && date.getDate() === now.getDate() && date.getFullYear() < now.getFullYear()) {
      entries.push({ picture, yearsAgo: now.getFullYear() - date.getFullYear() });
    }
  }
  return entries.sort((a, b) => b.yearsAgo - a.yearsAgo);
}

/** The words under "On this day": one year named, or a plain count. */
export function onThisDayLine(entries: Array<OnThisDayEntry<unknown>>): string {
  if (!entries.length) return '';
  const years = new Set(entries.map((entry) => entry.yearsAgo));
  const count = entries.length;
  const pictures = count === 1 ? '1 picture' : `${count} pictures`;
  if (years.size === 1) {
    const yearsAgo = entries[0].yearsAgo;
    return `${pictures} from ${yearsAgo === 1 ? 'last year' : `${yearsAgo} years ago`}`;
  }
  return `${pictures} from earlier years`;
}