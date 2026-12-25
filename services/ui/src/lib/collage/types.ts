/**
 * Collage layout types and options.
 * A collage arranges 2-9 pictures in a grid-like or free-form layout.
 */

export type CollageCount = 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

export interface CollageLayoutOption {
  /** Layout identifier */
  id: string;
  /** Display name */
  name: string;
  /** Number of pictures this layout supports */
  count: CollageCount;
  /** Aspect ratio mode: 'portrait', 'landscape', or 'square' */
  orientation: 'portrait' | 'landscape' | 'square';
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