import { describe, expect, it } from 'vitest';
import { clampCrop, coverRect, CENTRED_CROP } from './crop';

describe('collage crop', () => {
  it('centres a wide picture and covers the cell', () => {
    const rect = coverRect(400, 200, 100, 100, CENTRED_CROP);
    expect(rect.sw).toBe(200);
    expect(rect.sh).toBe(200);
    expect(rect.sx).toBe(100);
    expect(rect.sy).toBe(0);
  });

  it('centres a tall picture and covers the cell', () => {
    const rect = coverRect(200, 400, 100, 100, CENTRED_CROP);
    expect(rect.sw).toBe(200);
    expect(rect.sh).toBe(200);
    expect(rect.sx).toBe(0);
    expect(rect.sy).toBe(100);
  });

  it('zooms in by shrinking the source rectangle', () => {
    const rect = coverRect(400, 400, 200, 200, { zoom: 2, x: 0.5, y: 0.5 });
    expect(rect.sw).toBeCloseTo(200);
    expect(rect.sh).toBeCloseTo(200);
    expect(rect.sx).toBeCloseTo(100);
    expect(rect.sy).toBeCloseTo(100);
  });

  it('pans within bounds and clamps out-of-range offsets', () => {
    // zoom 2 on a 400x400 image in a 200x200 cell => source rect 200x200, centre can move by 100px = 0.25 of image
    const panned = coverRect(400, 400, 200, 200, { zoom: 2, x: 0.25, y: 0.75 });
    const clamped = coverRect(400, 400, 200, 200, { zoom: 2, x: -10, y: 10 });
    // Out-of-range centres clamp to the same reachable edge.
    expect(panned.sx).toBeCloseTo(clamped.sx);
    expect(panned.sy).toBeCloseTo(clamped.sy);
    // Moving the centre left/up moves the source window left/up.
    const centred = coverRect(400, 400, 200, 200, { zoom: 2, x: 0.5, y: 0.5 });
    expect(panned.sx).toBeLessThan(centred.sx);
    expect(panned.sy).toBeGreaterThan(centred.sy);
  });

  it('keeps the source rectangle inside the image', () => {
    const rect = coverRect(300, 500, 200, 100, { zoom: 1.5, x: 0, y: 1 });
    expect(rect.sx).toBeGreaterThanOrEqual(0);
    expect(rect.sy).toBeGreaterThanOrEqual(0);
    expect(rect.sx + rect.sw).toBeLessThanOrEqual(300 + 0.001);
    expect(rect.sy + rect.sh).toBeLessThanOrEqual(500 + 0.001);
  });

  it('clamps zoom to the allowed range', () => {
    expect(clampCrop({ zoom: 0.1, x: 0.5, y: 0.5 }, 100, 100, 100, 100).zoom).toBe(1);
    expect(clampCrop({ zoom: 99, x: 0.5, y: 0.5 }, 100, 100, 100, 100).zoom).toBe(4);
  });
});
