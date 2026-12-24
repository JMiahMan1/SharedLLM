import { describe, expect, it } from 'vitest';
import { alignPair, phaseCorrelate, warpBySimilarity } from './align';
import { invertTransform, meanStd, normalizeBrightness } from './image';
import { makeGrayTexture } from './testing';
import type { Transform } from './types';

describe('phaseCorrelate', () => {
  it('finds a known sub-pixel shift within one pixel', () => {
    const a = makeGrayTexture(128, 128, 7);
    const d: Transform = { tx: 7.3, ty: -4.6, rotation: 0, scale: 1 };
    // warpBySimilarity with translation d makes content move by +d.
    const b = warpBySimilarity(a, d, 128, 128);
    const result = phaseCorrelate(a, { width: b.width, height: b.height, data: b.data });
    expect(Math.abs(result.dx - 7.3)).toBeLessThan(1);
    expect(Math.abs(result.dy + 4.6)).toBeLessThan(1);
    expect(result.strength).toBeGreaterThan(0);
  });

  it('returns zero motion for identical pictures', () => {
    const a = makeGrayTexture(96, 96, 3);
    const result = phaseCorrelate(a, a);
    expect(Math.abs(result.dx)).toBeLessThan(0.25);
    expect(Math.abs(result.dy)).toBeLessThan(0.25);
  });
});

describe('alignPair', () => {
  it('recovers a known translation, rotation and scale', () => {
    const ref = makeGrayTexture(128, 128, 11);
    // The moving picture is the reference turned a little, zoomed and moved.
    const known: Transform = { tx: 6, ty: -5, rotation: 0.1, scale: 1.12 };
    const movPlane = warpBySimilarity(ref, known, 128, 128);
    const mov = { width: movPlane.width, height: movPlane.height, data: movPlane.data };

    const result = alignPair(ref, mov);
    const expected = invertTransform(known);

    expect(Math.abs(result.transform.tx - expected.tx)).toBeLessThan(1.5);
    expect(Math.abs(result.transform.ty - expected.ty)).toBeLessThan(1.5);
    expect(Math.abs(result.transform.rotation - expected.rotation)).toBeLessThan(0.03);
    expect(Math.abs(result.transform.scale - expected.scale)).toBeLessThan(0.04);
    expect(result.error).toBeLessThan(0.02);
    expect(result.coverage).toBeGreaterThan(0.7);
  });

  it('says an identical pair matches perfectly', () => {
    const a = makeGrayTexture(96, 96, 5);
    const result = alignPair(a, a);
    expect(result.error).toBeLessThan(0.005);
    expect(Math.abs(result.transform.rotation)).toBeLessThan(0.01);
    expect(Math.abs(result.transform.scale - 1)).toBeLessThan(0.02);
  });
});

describe('brightness evening', () => {
  it('normalizes exposure towards the reference', () => {
    const a = makeGrayTexture(64, 64, 9);
    const stats = meanStd(a);
    const b = { width: a.width, height: a.height, data: new Float32Array(a.data.length) };
    for (let i = 0; i < a.data.length; i++) {
      b.data[i] = Math.min(1, Math.max(0, a.data[i] * 0.55 + 0.18));
    }
    normalizeBrightness(b, stats.mean, stats.std);
    const after = meanStd(b);
    expect(Math.abs(after.mean - stats.mean)).toBeLessThan(0.03);
    expect(Math.abs(after.std - stats.std)).toBeLessThan(0.06);
  });
});
