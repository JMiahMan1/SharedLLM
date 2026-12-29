/**
 * Collage layout types and options.
 * A collage arranges 2-9 pictures in a grid-like or free-form layout.
 */

export type CollageCount = 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** The shape of the finished picture. */
export type CollageOrientation = 'portrait' | 'landscape' | 'square';

export interface CollageCell {
  /** Index of the picture in the input array */
  index: number;
  /** X position of the top-left corner */
  x: number;
  /** Y position of the top-left corner */
  y: number;
  /** Width of the cell */
  width: number;
  /** Height of the cell */
  height: number;
  /** The source picture's index that fills this cell (for cropping) */
  sourceIndex: number;
}

/** A layout function that arranges cells within a canvas */
export interface CollageLayout {
  /** Number of pictures */
  count: CollageCount;
  /** Cells with their positions and sizes */
  cells: CollageCell[];
  /** Width of the output canvas */
  width: number;
  /** Height of the output canvas */
  height: number;
}

/**
 * Where a picture sits inside its cell: the part people can move and zoom.
 * Values are fractions of the picture, so they survive any output size.
 */
export interface CollageCrop {
  /** Centre of the visible part, 0..1 across the picture (0.5 is the middle) */
  x: number;
  /** Centre of the visible part, 0..1 down the picture (0.5 is the middle) */
  y: number;
  /** How far in the crop is zoomed: 1 shows as much as fits, 2 shows half as much */
  zoom: number;
}

/** A crop that shows the middle of the picture, as much of it as fits. */
export const CENTRED_CROP: CollageCrop = { x: 0.5, y: 0.5, zoom: 1 };

/** How far in people may zoom, and how much of the picture they may keep. */
export const ZOOM_RANGE = { min: 1, max: 4 } as const;

/** How the finished picture is drawn: the border, corners and colour. */
export interface CollageLook {
  /** Width of the border between cells and around the finished picture, in pixels of the finished picture */
  border: number;
  /** Corner radius, in pixels of the finished picture */
  radius: number;
  /** Colour of the border, corners and gaps */
  colour: string;
}

/** The look most people want: a thin white edge and small rounded corners. */
export const DEFAULT_LOOK: CollageLook = { border: 10, radius: 14, colour: '#ffffff' };

/** The shortest and the longest border and corner the editor offers. */
export const BORDER_RANGE = { min: 0, max: 40 } as const;
export const RADIUS_RANGE = { min: 0, max: 40 } as const;

/** The border colours the editor offers, chosen to suit any picture. */
export const BORDER_COLOURS: ReadonlyArray<readonly [string, string]> = [
  ['#ffffff', 'White'],
  ['#0f172a', 'Deep blue'],
  ['#f43f5e', 'Rose'],
  ['#f59e0b', 'Amber'],
  ['#10b981', 'Green'],
] as const;

/** Overlays: text or stickers on the collage */
export interface CollageOverlay {
  id: string;
  type: 'text' | 'sticker';
  /** X position 0..1 relative to canvas */
  x: number;
  /** Y position 0..1 relative to canvas */
  y: number;
  scale: number;
  rotation: number; // degrees
  content: string; // text content or sticker ID
  colour?: string; // for text
}
