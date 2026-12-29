import { describe, expect, it } from 'vitest';
import { faceCropRect } from './faceCrop';

describe('faceCropRect', () => {
  it('starts with a centred square using the shorter side', () => {
    expect(faceCropRect(800, 600)).toEqual({ sx: 100, sy: 0, side: 600 });
  });

  it('zooms into a smaller square around the centre', () => {
    expect(faceCropRect(800, 600, 2)).toEqual({ sx: 250, sy: 150, side: 300 });
  });

  it('moves the square across the room without leaving the image', () => {
    expect(faceCropRect(800, 600, 1, 1, 0)).toEqual({ sx: 200, sy: 0, side: 600 });
    expect(faceCropRect(800, 600, 2, -1, 1)).toEqual({ sx: 0, sy: 300, side: 300 });
    expect(faceCropRect(800, 600, 2, 9, -9)).toEqual({ sx: 500, sy: 0, side: 300 });
  });

  it('clamps zoom to at least 1', () => {
    expect(faceCropRect(800, 600, 0.25)).toEqual({ sx: 100, sy: 0, side: 600 });
  });
});
