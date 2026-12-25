import { describe, expect, it } from 'vitest';
import { firstOrder, movePosition, swapPositions } from './order';

describe('collage order', () => {
  it('makes the starting order', () => {
    expect(firstOrder(4)).toEqual([0, 1, 2, 3]);
    expect(firstOrder(1)).toEqual([0]);
  });

  it('swaps two pictures', () => {
    expect(swapPositions([0, 1, 2, 3], 1, 3)).toEqual([0, 3, 2, 1]);
  });

  it('swapping a picture with itself changes nothing', () => {
    expect(swapPositions([2, 0, 1], 2, 2)).toEqual([2, 0, 1]);
  });

  it('ignores a swap outside the order', () => {
    expect(swapPositions([0, 1, 2], -1, 2)).toEqual([0, 1, 2]);
    expect(swapPositions([0, 1, 2], 0, 9)).toEqual([0, 1, 2]);
  });

  it('moves a picture to a new place', () => {
    expect(movePosition([0, 1, 2, 3], 0, 2)).toEqual([1, 2, 0, 3]);
    expect(movePosition([0, 1, 2, 3], 3, 1)).toEqual([0, 3, 1, 2]);
  });
});
