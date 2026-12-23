/**
 * Shared gallery types - reusable across private gallery and future family chat gallery.
 * No imports from beloved/ or private*; data stays separate.
 */
export interface GalleryPicture {
  id: string;
  blob: string;
  mime: string;
  name?: string;
  caption?: string;
  takenAt?: number;
  addedAt: number;
  width?: number;
  height?: number;
  isVideo: boolean;
  videoDuration?: number;
  videoPoster?: string;
  isAudio: boolean;
  audioDuration?: number;
  favourited: boolean;
  viewCount: number;
  own: boolean;
  actorName: string;
}

export interface GalleryAlbum {
  id: string;
  name: string;
  coverBlob: string;
  pictureIds: string[];
  createdAt: number;
  updatedAt: number;
}

export interface SlideshowSettings {
  /** Seconds each photo stays up, 2 to 30. */
  interval: number;
  loop: boolean;
  transition: SlideTransition;
  showDate: boolean;
  showComments: boolean;
  /** Minutes until the show ends itself, 0 = off. */
  sleepTimer: number;
  /** Seconds a clip stops after, 0 = play to the end. */
  videoMaxSeconds: number;
}

export type SlideTransition = 'fade' | 'kenburns' | 'slide' | 'page-turn' | 'surprise';

export type SlideshowSource = 'all' | 'favourites' | 'current-filter' | 'selected' | 'album' | 'date-range';

export type SlideshowOrder = 'oldest' | 'newest' | 'shuffled' | 'favourites-first' | 'most-viewed' | 'from-current';

export interface SlideshowStartOptions {
  source: SlideshowSource;
  order: SlideshowOrder;
  albumId?: string;
  dateRange?: { from: number; to: number };
  settings: SlideshowSettings;
}

export interface GalleryAdapter<Picture> {
  loadPicture: (picture: Picture) => Promise<string>; // returns blob URL
  loadVideo: (picture: Picture) => Promise<string>;
  getAspect: (picture: Picture) => number;
  getThumbnail: (picture: Picture) => string;
}

export const DEFAULT_SLIDESHOW_SETTINGS: SlideshowSettings = {
  interval: 5,
  loop: true,
  transition: 'kenburns',
  showDate: true,
  showComments: false,
  sleepTimer: 0,
  videoMaxSeconds: 0,
};

export const SLIDESHOW_TRANSITIONS: { value: SlideTransition; label: string }[] = [
  { value: 'fade', label: 'Fade' },
  { value: 'kenburns', label: 'Slow zoom' },
  { value: 'slide', label: 'Slide' },
  { value: 'page-turn', label: 'Page turn' },
  { value: 'surprise', label: 'Surprise me' },
];

export const SLIDESHOW_ORDERS: { value: SlideshowOrder; label: string }[] = [
  { value: 'oldest', label: 'Oldest first' },
  { value: 'newest', label: 'Newest first' },
  { value: 'shuffled', label: 'Shuffled' },
  { value: 'favourites-first', label: 'Favourites first' },
  { value: 'most-viewed', label: 'Most viewed first' },
  { value: 'from-current', label: 'From this picture' },
];

export const SLIDESHOW_SOURCES: { value: SlideshowSource; label: string; description: string }[] = [
  { value: 'all', label: 'Everything', description: 'All pictures in the gallery' },
  { value: 'favourites', label: 'Favourites', description: 'Only favourited pictures' },
  { value: 'current-filter', label: 'Current filter', description: 'What you are looking at now' },
  { value: 'selected', label: 'Selected', description: 'Only the pictures you picked' },
  { value: 'album', label: 'One album', description: 'A named album' },
  { value: 'date-range', label: 'Date range', description: 'Pictures from a range of dates' },
];

export const SLEEP_TIMER_OPTIONS = [0, 15, 30, 60] as const;