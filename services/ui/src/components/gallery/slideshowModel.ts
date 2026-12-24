// The slideshow's own thinking, free of React and free of any one gallery, so
// it can be tested directly and reused by the private gallery and a future
// family gallery. Nothing here stores pictures: it orders, counts and
// estimates from plain facts, and reads or writes only the few choices a
// device remembers (never anything about the pictures themselves).
import type { GalleryAlbum, GalleryPicture, SlideshowOrder, SlideshowSettings, SlideshowSource, SlideshowStartOptions } from './types';
import { DEFAULT_SLIDESHOW_SETTINGS, SLIDESHOW_ORDERS, SLIDESHOW_SOURCES, SLIDESHOW_TRANSITIONS, SLEEP_TIMER_OPTIONS } from './types';

/** The few facts an order needs, so any gallery's pictures (or wrapped items) can be ordered. */
export interface Orderable {
  id: string;
  /** Seconds the camera took it, when known. */
  takenAt?: number;
  /** Seconds it entered the gallery. */
  addedAt?: number;
  favourited?: boolean;
  viewCount?: number;
}

/** When a picture sits in the gallery, in seconds: when the camera took it, else when it was added. */
export function pictureTime(picture: Orderable): number {
  return picture.takenAt ?? picture.addedAt ?? 0;
}

function newestFirst(a: Orderable, b: Orderable): number {
  return pictureTime(b) - pictureTime(a);
}

/**
 * The order a slideshow plays `pictures` in. `from-current` keeps the picture
 * the show was started from on screen first and plays the rest newest first;
 * `shuffled` deals them with the given random source so a shuffle can be
 * repeated; the rest sort on the facts each order names. Sorting is stable, so
 * pictures of the same moment keep the order the gallery gave them.
 */
export function orderPictures<T extends Orderable>(pictures: T[], order: SlideshowOrder, anchorId?: string, random: () => number = Math.random): T[] {
  if (order === 'shuffled') {
    const rest = [...pictures];
    for (let i = rest.length - 1; i > 0; i -= 1) {
      const j = Math.floor(random() * (i + 1));
      [rest[i], rest[j]] = [rest[j], rest[i]];
    }
    return rest;
  }
  if (order === 'from-current' && anchorId) {
    const anchor = pictures.find((picture) => picture.id === anchorId);
    const rest = pictures.filter((picture) => picture.id !== anchorId).sort(newestFirst);
    return anchor ? [anchor, ...rest] : rest;
  }
  const sorted = [...pictures];
  if (order === 'oldest') sorted.sort((a, b) => pictureTime(a) - pictureTime(b));
  else if (order === 'favourites-first') sorted.sort((a, b) => Number(b.favourited ?? false) - Number(a.favourited ?? false) || newestFirst(a, b));
  else if (order === 'most-viewed') sorted.sort((a, b) => (b.viewCount ?? 0) - (a.viewCount ?? 0) || newestFirst(a, b));
  else sorted.sort(newestFirst);
  return sorted;
}

/** About how long the show runs, in seconds: each photo its time, each clip to its end or the chosen stop. */
export function estimateShowSeconds(pictures: GalleryPicture[], settings: SlideshowSettings): number {
  return pictures.reduce((total, picture) => {
    if (!picture.isVideo) return total + settings.interval;
    if (settings.videoMaxSeconds > 0) return total + settings.videoMaxSeconds;
    return total + (picture.videoDuration && picture.videoDuration > 0 ? picture.videoDuration : settings.interval);
  }, 0);
}

/** The show's length in plain words, for the start sheet's "about how long" line. */
export function formatShowLength(seconds: number): string {
  if (seconds <= 0) return 'no pictures yet';
  if (seconds < 90) return `about ${Math.max(5, Math.round(seconds / 5) * 5)} seconds`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `about ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `about ${hours} h ${rest} min` : `about ${hours} ${hours === 1 ? 'hour' : 'hours'}`;
}

/** How many pictures each source would play, so the sheet can say so and hide an empty one. */
export function sourceCounts(
  pictures: GalleryPicture[],
  options: { selectedIds?: string[]; albums?: GalleryAlbum[]; currentFilterCount?: number },
): Record<SlideshowSource, number> {
  const selected = new Set(options.selectedIds ?? []);
  const albums = options.albums ?? [];
  const counts = {
    all: pictures.length,
    favourites: pictures.filter((picture) => picture.favourited).length,
    'current-filter': options.currentFilterCount ?? pictures.length,
    selected: selected.size,
    album: albums.length ? pictures.filter((picture) => albums[0].pictureIds.includes(picture.id)).length : 0,
    'date-range': pictures.length,
  } as Record<SlideshowSource, number>;
  return counts;
}

/** The pictures a source names, before any order is applied. */
export function picturesForSource(
  pictures: GalleryPicture[],
  source: SlideshowSource,
  options: { selectedIds?: string[]; album?: GalleryAlbum; dateRange?: { from: number; to: number } },
): GalleryPicture[] {
  if (source === 'favourites') return pictures.filter((picture) => picture.favourited);
  if (source === 'selected') {
    const selected = new Set(options.selectedIds ?? []);
    return pictures.filter((picture) => selected.has(picture.id));
  }
  if (source === 'album' && options.album) return pictures.filter((picture) => options.album?.pictureIds.includes(picture.id));
  if (source === 'date-range' && options.dateRange) {
    const { from, to } = options.dateRange;
    return pictures.filter((picture) => {
      const at = pictureTime(picture);
      return at >= from && at <= to;
    });
  }
  return pictures;
}

/** A deterministic transition for "surprise me", the same every time a picture is shown. */
export function surpriseTransition(key: string): Exclude<SlideshowSettings['transition'], 'surprise'> {
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  const pool: Array<Exclude<SlideshowSettings['transition'], 'surprise'>> = ['fade', 'kenburns', 'slide', 'page-turn'];
  return pool[hash % pool.length];
}

export function defaultChoices(): SlideshowStartOptions {
  return { source: 'all', order: 'newest', settings: { ...DEFAULT_SLIDESHOW_SETTINGS } };
}

const SOURCES = new Set(SLIDESHOW_SOURCES.map((source) => source.value));
const ORDERS = new Set(SLIDESHOW_ORDERS.map((order) => order.value));
const TRANSITIONS = new Set(SLIDESHOW_TRANSITIONS.map((transition) => transition.value));

function readSettings(raw: unknown): SlideshowSettings {
  const value = (raw ?? {}) as Partial<SlideshowSettings>;
  const interval = typeof value.interval === 'number' && value.interval >= 2 && value.interval <= 30 ? Math.round(value.interval) : DEFAULT_SLIDESHOW_SETTINGS.interval;
  const videoMaxSeconds =
    typeof value.videoMaxSeconds === 'number' && value.videoMaxSeconds >= 0 && value.videoMaxSeconds <= 300 ? Math.round(value.videoMaxSeconds) : DEFAULT_SLIDESHOW_SETTINGS.videoMaxSeconds;
  const sleepTimer = typeof value.sleepTimer === 'number' && (SLEEP_TIMER_OPTIONS as readonly number[]).includes(value.sleepTimer) ? value.sleepTimer : DEFAULT_SLIDESHOW_SETTINGS.sleepTimer;
  return {
    interval,
    loop: typeof value.loop === 'boolean' ? value.loop : DEFAULT_SLIDESHOW_SETTINGS.loop,
    transition: typeof value.transition === 'string' && TRANSITIONS.has(value.transition as SlideshowSettings['transition']) ? (value.transition as SlideshowSettings['transition']) : DEFAULT_SLIDESHOW_SETTINGS.transition,
    showDate: typeof value.showDate === 'boolean' ? value.showDate : DEFAULT_SLIDESHOW_SETTINGS.showDate,
    showComments: typeof value.showComments === 'boolean' ? value.showComments : DEFAULT_SLIDESHOW_SETTINGS.showComments,
    sleepTimer,
    videoMaxSeconds,
  };
}

/** The choices this device remembers, or null when there are none (or they cannot be read). */
export function loadChoices(key: string): SlideshowStartOptions | null {
  try {
    const raw = JSON.parse(window.localStorage.getItem(key) || 'null') as Partial<SlideshowStartOptions> | null;
    if (!raw || typeof raw !== 'object') return null;
    return {
      source: typeof raw.source === 'string' && SOURCES.has(raw.source as SlideshowSource) ? (raw.source as SlideshowSource) : 'all',
      order: typeof raw.order === 'string' && ORDERS.has(raw.order as SlideshowOrder) ? (raw.order as SlideshowOrder) : 'newest',
      ...(raw.albumId ? { albumId: raw.albumId } : {}),
      ...(raw.dateRange && typeof raw.dateRange.from === 'number' && typeof raw.dateRange.to === 'number' ? { dateRange: raw.dateRange } : {}),
      settings: readSettings(raw.settings),
    };
  } catch {
    return null;
  }
}

/** Remember the choices this device used (only the choices: never anything about the pictures). */
export function saveChoices(key: string, options: SlideshowStartOptions): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(options));
  } catch {
    // A private window: the choices just are not remembered.
  }
}