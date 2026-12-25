/**
 * Collage layout types and options.
 * A collage arranges 2-9 pictures in a grid-like or free-form layout.
 */

export type CollageCount = 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** The shape of the finished picture. */
export type CollageOrientation = 'portrait' | 'landscape' | 'square';

export interface CollageLayoutOption {
  /** Layout identifier */
  id: string;
  /** Display name */
  name: string;
  /** Number of pictures this layout supports */
  count: CollageCount;
  /** Aspect ratio mode: 'portrait', 'landscape', or 'square' */
  orientation: CollageOrientation;
  /** Border width in pixels */
  border: number;
  /** Corner radius in pixels */
  cornerRadius: number;
  /** Fill background colour */
  fillColor: string;
}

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

/** Layout functions that handle cropping and positioning */
export interface LayoutFunction {
  /** The width and height of each picture cell (they may be cropped) */
  cellDimensions: (index: number, options: CollageLayoutOptions) => { x: number; y: number; width: number; height: number };
}

/** Options for adjusting a picture to fit a cell */
export interface CropFitOptions {
  /** Horizontal alignment: 'left', 'center', or 'right' */
  alignX?: 'left' | 'center' | 'right';
  /** Vertical alignment: 'top', 'center', or 'bottom' */
  alignY?: 'top' | 'center' | 'bottom';
  /** Zoom factor (1 = fit to cell, >1 = zoom in, <1 = zoom out) */
  zoom?: number;
}

export interface CollageLayoutOptions {
  /** Canvas width */
  width: number;
  /** Canvas height */
  height: number;
  /** Border width between cells */
  border: number;
  /** Corner radius for cells */
  cornerRadius: number;
  /** Cell alignment for each picture index */
  alignments: CropFitOptions[];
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
