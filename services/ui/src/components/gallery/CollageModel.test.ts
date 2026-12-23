import { describe, expect, it } from 'vitest';
import { COLLAGE_LAYOUTS, CollageLayout, isValidCollageCount, layoutForCount } from './CollageModel';

describe('collage layouts', () => {
  it('has layouts for 2 through 9 pictures', () => {
    expect(COLLAGE_LAYOUTS).toHaveLength(8);
  });

  it('each layout has an id, name, count and grid', () => {
    for (const layout of COLLAGE_LAYOUTS) {
      expect(layout).toHaveProperty('id');
      expect(layout).toHaveProperty('name');
      expect(layout).toHaveProperty('count');
      expect(layout).toHaveProperty('grid');
      expect(Array.isArray(layout.grid)).toBe(true);
      expect(layout.grid.length).toBe(2);
    }
  });

  it('layouts cover counts 2, 3, 4, 5, 6, 7, 8, 9', () => {
    const counts = COLLAGE_LAYOUTS.map((l) => l.count).sort((a, b) => a - b);
    expect(counts).toEqual([2, 3, 4, 5, 6, 7, 8, 9]);
  });

  it('layoutForCount returns the right layout', () => {
    expect(layoutForCount(2)?.id).toBe('2-up');
    expect(layoutForCount(3)?.id).toBe('3-up');
    expect(layoutForCount(4)?.id).toBe('4-grid');
    expect(layoutForCount(5)?.id).toBe('5-up');
    expect(layoutForCount(6)?.id).toBe('3x2');
    expect(layoutForCount(7)?.id).toBe('7-up');
    expect(layoutForCount(8)?.id).toBe('8-up');
    expect(layoutForCount(9)?.id).toBe('3x3');
  });

  it('layoutForCount returns undefined for invalid counts', () => {
    expect(layoutForCount(1)).toBeUndefined();
    expect(layoutForCount(10)).toBeUndefined();
    expect(layoutForCount(0)).toBeUndefined();
  });

  it('isValidCollageCount validates the range correctly', () => {
    expect(isValidCollageCount(2)).toBe(true);
    expect(isValidCollageCount(9)).toBe(true);
    expect(isValidCollageCount(1)).toBe(false);
    expect(isValidCollageCount(10)).toBe(false);
    expect(isValidCollageCount(0)).toBe(false);
    expect(isValidCollageCount(-1)).toBe(false);
  });
});