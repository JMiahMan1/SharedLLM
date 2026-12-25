/**
 * Collage layout implementations.
 * Each layout arranges 2-9 pictures in different patterns.
 */

import type { CollageCount, CollageLayout } from './types';

/** Grid layouts for 2-9 pictures */

export function layout2x1(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - border) / 2);
  const cellHeight = height;
  
  return {
    count: 2,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: cellWidth + border, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 1 },
    ],
  };
}

export function layout2x2(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - border) / 2);
  const cellHeight = Math.floor((height - border) / 2);
  
  return {
    count: 4,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: cellWidth + border, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 1 },
      { index: 2, x: 0, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 2 },
      { index: 3, x: cellWidth + border, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 3 },
    ],
  };
}

export function layout3x1(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - 2 * border) / 3);
  const cellHeight = height;
  
  return {
    count: 3,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: cellWidth + border, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 1 },
      { index: 2, x: 2 * (cellWidth + border), y: 0, width: cellWidth, height: cellHeight, sourceIndex: 2 },
    ],
  };
}

export function layout3x2(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - border) / 2);
  const cellHeight = Math.floor((height - border) / 3);
  
  const cells: CollageLayout['cells'] = [];
  for (let row = 0; row < 3; row++) {
    for (let col = 0; col < 2; col++) {
      const idx = row * 2 + col;
      cells.push({
        index: idx,
        x: col * (cellWidth + border),
        y: row * (cellHeight + border),
        width: cellWidth,
        height: cellHeight,
        sourceIndex: idx,
      });
    }
  }
  
  return { count: 6, width, height, cells };
}

export function layout3x3(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - 2 * border) / 3);
  const cellHeight = Math.floor((height - 2 * border) / 3);
  
  const cells: CollageLayout['cells'] = [];
  for (let row = 0; row < 3; row++) {
    for (let col = 0; col < 3; col++) {
      const idx = row * 3 + col;
      cells.push({
        index: idx,
        x: col * (cellWidth + border),
        y: row * (cellHeight + border),
        width: cellWidth,
        height: cellHeight,
        sourceIndex: idx,
      });
    }
  }
  
  return { count: 9, width, height, cells };
}

/** Staggered layouts for 2-4 pictures */

export function layoutStagger2(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor(width / 2);
  const cellHeight = Math.floor(height / 2);
  
  return {
    count: 2,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: 0, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 1 },
    ],
  };
}

export function layoutStagger3(width: number, height: number, border: number): CollageLayout {
  const cellWidth = width;
  const cellHeight = Math.floor((height - border) / 3);
  
  return {
    count: 3,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: 0, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 1 },
      { index: 2, x: 0, y: 2 * (cellHeight + border), width: cellWidth, height: cellHeight, sourceIndex: 2 },
    ],
  };
}

export function layoutStagger4(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor(width / 2);
  const cellHeight = Math.floor((height - border) / 3);
  
  return {
    count: 4,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: 0, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 1 },
      { index: 2, x: cellWidth + border, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 2 },
      { index: 3, x: cellWidth + border, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 3 },
    ],
  };
}

/** Square grid for 5 pictures */

export function layout5x1(width: number, height: number, border: number): CollageLayout {
  const cellWidth = Math.floor((width - 2 * border) / 3);
  const cellHeight = height;
  
  return {
    count: 5,
    width,
    height,
    cells: [
      { index: 0, x: 0, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 0 },
      { index: 1, x: cellWidth + border, y: 0, width: cellWidth, height: cellHeight, sourceIndex: 1 },
      { index: 2, x: 2 * (cellWidth + border), y: 0, width: cellWidth, height: cellHeight, sourceIndex: 2 },
      { index: 3, x: 0, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 3 },
      { index: 4, x: cellWidth + border, y: cellHeight + border, width: cellWidth, height: cellHeight, sourceIndex: 4 },
    ],
  };
}

/** Main layout dispatcher */

export const LAYOUTS: Array<{ id: string; name: string; count: CollageCount; orientation: 'portrait' | 'landscape' | 'square' }> = [
  // 2 pictures
  { id: '2x1', name: 'Side by side', count: 2, orientation: 'landscape' },
  { id: 'stagger2', name: 'Stacked', count: 2, orientation: 'portrait' },
  // 3 pictures  
  { id: '3x1', name: 'Three in a row', count: 3, orientation: 'landscape' },
  { id: 'stagger3', name: 'Three stacked', count: 3, orientation: 'portrait' },
  // 4 pictures
  { id: '2x2', name: 'Four square', count: 4, orientation: 'square' },
  { id: 'stagger4', name: 'Two pairs', count: 4, orientation: 'landscape' },
  // 5-9 pictures
  { id: '3x3', name: '3×3 grid', count: 9, orientation: 'square' },
];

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
      return layout2x2(width, height, border);
    case 'stagger4':
      return layoutStagger4(width, height, border);
    case '5x1':
      return layout5x1(width, height, border);
    case '3x3':
      return layout3x3(width, height, border);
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