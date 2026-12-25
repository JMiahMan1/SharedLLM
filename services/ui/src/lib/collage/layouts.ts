/**
 * Collage layout implementations.
 * Each layout arranges 2-9 pictures in different patterns, worked out for the
 * exact canvas it is drawn on, so the cells and their borders always fill the
 * frame with no gaps and no overlaps.
 */

import type { CollageCount, CollageLayout } from './types';

function split(total: number, parts: number, gap: number): number[] {
  const available = total - gap * (parts - 1);
  const base = Math.floor(available / parts);
  const remainder = available - base * parts;
  return Array.from({ length: parts }, (_, i) => base + (i < remainder ? 1 : 0));
}

function offsets(sizes: number[], gap: number): number[] {
  const out: number[] = [];
  let pos = 0;
  for (let i = 0; i < sizes.length; i++) {
    out.push(pos);
    pos += sizes[i] + gap;
  }
  return out;
}

/** Rows of cells: row i holds rowCounts[i] equal cells, and the rows fill the frame. */

export function layoutRows(rowCounts: number[], width: number, height: number, border: number): CollageLayout {
  const count = rowCounts.reduce((sum, n) => sum + n, 0) as CollageCount;
  const heights = split(height, rowCounts.length, border);
  const ys = offsets(heights, border);
  const cells: CollageLayout['cells'] = [];
  let index = 0;
  rowCounts.forEach((inRow, row) => {
    const widths = split(width, inRow, border);
    const xs = offsets(widths, border);
    for (let col = 0; col < inRow; col++) {
      cells.push({ index, x: xs[col], y: ys[row], width: widths[col], height: heights[row], sourceIndex: index });
      index++;
    }
  });
  return { count, width, height, cells };
}

/** One full-width picture on top, with rows of smaller pictures below it. */

export function layoutBigTop(bottomRows: number[], width: number, height: number, border: number): CollageLayout {
  const rows = bottomRows.length;
  const even = split(height, rows + 1, border);
  let bigHeight = Math.max(even[0], Math.floor(height * 0.58));
  if (height - bigHeight - border < rows) {
    // A very short frame: even rows keep every picture visible.
    bigHeight = even[0];
  }
  const heights = split(height - bigHeight - border, rows, border);
  const ys = offsets(heights, border);
  const cells: CollageLayout['cells'] = [{ index: 0, x: 0, y: 0, width, height: bigHeight, sourceIndex: 0 }];
  let index = 1;
  bottomRows.forEach((inRow, row) => {
    const widths = split(width, inRow, border);
    const xs = offsets(widths, border);
    for (let col = 0; col < inRow; col++) {
      cells.push({ index, x: xs[col], y: bigHeight + border + ys[row], width: widths[col], height: heights[row], sourceIndex: index });
      index++;
    }
  });
  return { count: (1 + bottomRows.reduce((sum, n) => sum + n, 0)) as CollageCount, width, height, cells };
}

/** One tall picture on the left, with the rest stacked beside it. */

export function layoutBigLeft(sideCount: number, width: number, height: number, border: number): CollageLayout {
  let bigWidth = Math.max(Math.floor(width / 2), Math.floor(width * 0.58));
  if (width - bigWidth - border < sideCount) {
    bigWidth = Math.floor(width / 2);
  }
  const sideWidth = width - bigWidth - border;
  const heights = split(height, sideCount, border);
  const ys = offsets(heights, border);
  const cells: CollageLayout['cells'] = [{ index: 0, x: 0, y: 0, width: bigWidth, height, sourceIndex: 0 }];
  for (let i = 0; i < sideCount; i++) {
    cells.push({ index: i + 1, x: bigWidth + border, y: ys[i], width: sideWidth, height: heights[i], sourceIndex: i + 1 });
  }
  return { count: (sideCount + 1) as CollageCount, width, height, cells };
}

/** Named layouts, kept for the places that call them directly. */

export function layout2x1(width: number, height: number, border: number): CollageLayout {
  return layoutRows([2], width, height, border);
}

export function layoutStagger2(width: number, height: number, border: number): CollageLayout {
  return layoutRows([1, 1], width, height, border);
}

export function layout3x1(width: number, height: number, border: number): CollageLayout {
  return layoutRows([3], width, height, border);
}

export function layoutStagger3(width: number, height: number, border: number): CollageLayout {
  return layoutRows([1, 1, 1], width, height, border);
}

export function layout2x2(width: number, height: number, border: number): CollageLayout {
  return layoutRows([2, 2], width, height, border);
}

export function layoutStagger4(width: number, height: number, border: number): CollageLayout {
  return layoutRows([2, 2], width, height, border);
}

export function layout3x2(width: number, height: number, border: number): CollageLayout {
  return layoutRows([2, 2, 2], width, height, border);
}

export function layout3x3(width: number, height: number, border: number): CollageLayout {
  return layoutRows([3, 3, 3], width, height, border);
}

export function layout5x1(width: number, height: number, border: number): CollageLayout {
  return layoutRows([3, 2], width, height, border);
}

/** The layouts people can choose from: several for every number of pictures. */

export const LAYOUTS: Array<{ id: string; name: string; count: CollageCount; orientation: 'portrait' | 'landscape' | 'square' }> = [
  // 2 pictures
  { id: '2x1', name: 'Side by side', count: 2, orientation: 'landscape' },
  { id: 'stagger2', name: 'Stacked', count: 2, orientation: 'portrait' },
  { id: '2x1', name: 'Side by side, square', count: 2, orientation: 'square' },
  // 3 pictures
  { id: '3x1', name: 'Three in a row', count: 3, orientation: 'landscape' },
  { id: 'stagger3', name: 'Three stacked', count: 3, orientation: 'portrait' },
  { id: 'bigtop2', name: 'One big over two', count: 3, orientation: 'square' },
  { id: 'bigleft2', name: 'One big beside two', count: 3, orientation: 'landscape' },
  // 4 pictures
  { id: '2x2', name: 'Four square', count: 4, orientation: 'square' },
  { id: 'stagger4', name: 'Two pairs', count: 4, orientation: 'landscape' },
  { id: '4row', name: 'Four in a row', count: 4, orientation: 'landscape' },
  { id: '4stack', name: 'Four stacked', count: 4, orientation: 'portrait' },
  { id: 'bigtop3', name: 'One big over three', count: 4, orientation: 'square' },
  // 5 pictures
  { id: '5x1', name: 'Three over two', count: 5, orientation: 'square' },
  { id: '5row', name: 'Five in a row', count: 5, orientation: 'landscape' },
  { id: 'bigleft4', name: 'One big beside four', count: 5, orientation: 'portrait' },
  // 6 pictures
  { id: '3x2', name: 'Two across, three down', count: 6, orientation: 'portrait' },
  { id: '6grid', name: 'Three across, two down', count: 6, orientation: 'landscape' },
  { id: 'bigtop5', name: 'One big over five', count: 6, orientation: 'square' },
  // 7 pictures
  { id: '7rows', name: 'Four over three', count: 7, orientation: 'landscape' },
  { id: '7stack', name: 'Two, two, three', count: 7, orientation: 'portrait' },
  { id: 'bigtop6', name: 'One big over six', count: 7, orientation: 'square' },
  // 8 pictures
  { id: '8rows', name: 'Four over four', count: 8, orientation: 'landscape' },
  { id: '8stack', name: 'Two by four', count: 8, orientation: 'portrait' },
  { id: 'bigtop7', name: 'One big over seven', count: 8, orientation: 'square' },
  // 9 pictures
  { id: '3x3', name: 'Nine square', count: 9, orientation: 'square' },
  { id: '3x3', name: 'Nine tall', count: 9, orientation: 'portrait' },
  { id: 'bigtop8', name: 'One big over eight', count: 9, orientation: 'landscape' },
];

/** The layouts offered for one number of pictures. */

export function layoutsForCount(count: CollageCount): typeof LAYOUTS {
  return LAYOUTS.filter((entry) => entry.count === count);
}

/** Main layout dispatcher */

export function getLayout(id: string, width: number, height: number, border: number): CollageLayout {
  switch (id) {
    case '2x1':
      return layout2x1(width, height, border);
    case 'stagger2':
      return layoutStagger2(width, height, border);
    case '3x1':
      return layout3x1(width, height, border);
    case 'stagger3':
      return layoutStagger3(width, height, border);
    case '2x2':
    case 'stagger4':
      return layout2x2(width, height, border);
    case '4row':
      return layoutRows([4], width, height, border);
    case '4stack':
      return layoutRows([1, 1, 1, 1], width, height, border);
    case '5x1':
      return layout5x1(width, height, border);
    case '5row':
      return layoutRows([5], width, height, border);
    case 'bigleft4':
      return layoutBigLeft(4, width, height, border);
    case '3x2':
      return layout3x2(width, height, border);
    case '6grid':
      return layoutRows([3, 3], width, height, border);
    case 'bigtop5':
      return layoutBigTop([2, 3], width, height, border);
    case '7rows':
      return layoutRows([4, 3], width, height, border);
    case '7stack':
      return layoutRows([2, 2, 3], width, height, border);
    case 'bigtop6':
      return layoutBigTop([3, 3], width, height, border);
    case '8rows':
      return layoutRows([4, 4], width, height, border);
    case '8stack':
      return layoutRows([2, 2, 2, 2], width, height, border);
    case 'bigtop7':
      return layoutBigTop([4, 3], width, height, border);
    case '3x3':
      return layout3x3(width, height, border);
    case 'bigtop8':
      return layoutBigTop([4, 4], width, height, border);
    case 'bigtop2':
      return layoutBigTop([2], width, height, border);
    case 'bigleft2':
      return layoutBigLeft(2, width, height, border);
    case 'bigtop3':
      return layoutBigTop([3], width, height, border);
    default:
      throw new Error(`Unknown layout: ${id}`);
  }
}

/** Calculate output dimensions for a collage */

export function collageDimensions(count: CollageCount, maxWidth: number, maxHeight: number, orientation: 'portrait' | 'landscape' | 'square' = 'square'): { width: number; height: number } {
  // Default to aspect ratio that fits the count
  if (count <= 2) {
    if (orientation === 'portrait') return { width: Math.floor(maxWidth * 0.45), height: maxHeight };
    if (orientation === 'square') return { width: Math.floor(maxWidth * 0.45), height: Math.floor(maxWidth * 0.45) };
    return { width: maxWidth, height: Math.floor(maxHeight * 0.45) };
  }

  // For 3+ pictures, use a grid-friendly aspect ratio
  if (orientation === 'square') {
    const side = Math.min(maxWidth, maxHeight);
    return { width: side, height: side };
  }

  if (orientation === 'portrait') {
    return { width: Math.floor(maxWidth * 0.6), height: maxHeight };
  }

  return { width: maxWidth, height: Math.floor(maxHeight * 0.6) };
}

/** Get alignments for each picture in a layout */

export function getCellAlignments(count: CollageCount): Array<{ x: 'left' | 'center' | 'right'; y: 'top' | 'center' | 'bottom' }> {
  // Default to center alignment for all pictures
  return Array(count).fill(null).map(() => ({ x: 'center', y: 'center' }));
}
