import { describe, expect, it } from 'vitest';
import { analyseDepth, renderDepthFrame, renderDepthFrames } from './depth';
import { analyseMemory, detailFocus, memoryCamera, renderMemoryFrames } from './memory';
import { makeGrayTexture, makeRgbaTexture, meanAbsError } from './testing';

describe('memory film', () => {
  it('picks the detailed area as the focus point', () => {
    const base = makeGrayTexture(64, 64, 3);
    const data = new Float32Array(64 * 64 * 4);
    for (let y = 0; y < 64; y++) {
      for (let x = 0; x < 64; x++) {
        const i = (y * 64 + x) * 4;
        const detail = x > 40 && x < 58 && y > 10 && y < 28 ? base.data[y * 64 + x] : 0.35;
        data[i] = detail;
        data[i + 1] = detail;
        data[i + 2] = detail;
        data[i + 3] = 1;
      }
    }
    const focus = detailFocus({ width: 64, height: 64, data });
    expect(focus.x).toBeGreaterThan(0.55);
    expect(focus.y).toBeLessThan(0.5);
    expect(detailFocus({ width: 64, height: 64, data: new Float32Array(64 * 64 * 4).fill(0.5) })).toEqual({ x: 0.5, y: 0.5 });
  });

  it('keeps the camera inside the picture and returns a slow move', () => {
    const centre = memoryCamera(320, 240, 160, 120, { x: 0.5, y: 0.5 }, 0);
    const edge = memoryCamera(320, 240, 160, 120, { x: 0, y: 0 }, 0.5);
    expect(Math.abs(centre.tx)).toBeLessThan(1e-6);
    expect(centre.scale).toBeGreaterThanOrEqual(Math.max(160 / 320, 120 / 240));
    expect(Math.abs(edge.tx)).toBeLessThanOrEqual((320 * edge.scale - 160) / 2 + 1e-6);
    expect(Math.abs(edge.ty)).toBeLessThanOrEqual((240 * edge.scale - 120) / 2 + 1e-6);
  });

  it('renders frames that move and blend across different days', () => {
    const a = makeRgbaTexture(64, 48, 5);
    const b = makeRgbaTexture(64, 48, 9);
    const frames = renderMemoryFrames([a, b], { frames: 8, dissolve: 0.3 });
    expect(frames).toHaveLength(8);
    expect(meanAbsError(frames[0], frames[7], 4)).toBeGreaterThan(0.02);
    let moving = 0;
    for (let i = 1; i < frames.length; i++) if (meanAbsError(frames[i - 1], frames[i], 4) > 0.001) moving++;
    expect(moving).toBeGreaterThanOrEqual(6);
    const analysis = analyseMemory([a, b]);
    expect(analysis.focus).toHaveLength(2);
  });

  it('accepts a supplied focus point (for example from a face detector)', () => {
    const a = makeRgbaTexture(32, 32, 2);
    const analysis = analyseMemory([a, a, a], { focus: [{ x: 0.2, y: 0.8 }] });
    expect(analysis.focus[0]).toEqual({ x: 0.2, y: 0.8 });
    expect(analysis.focus[1].x).toBeGreaterThanOrEqual(0);
  });
});

describe('depth style', () => {
  it('says kindly that one picture or identical shots carry no depth', () => {
    const a = makeRgbaTexture(64, 64, 12);
    const one = analyseDepth([a]);
    expect(one.available).toBe(false);
    expect(one.reason).toMatch(/two or more/i);
    const same = analyseDepth([a, a]);
    expect(same.available).toBe(false);
    expect(same.reason).toBeTruthy();
  });

  it('renders a gentle parallax when depth is available', () => {
    const image = makeRgbaTexture(64, 48, 14);
    const depth = new Float32Array(64 * 48);
    for (let y = 0; y < 48; y++) {
      for (let x = 0; x < 64; x++) depth[y * 64 + x] = x / 63;
    }
    const analysis = { available: true, width: 64, height: 48, depth, image, motion: 1, untrusted: 0.1 };
    const frames = Array.from({ length: 5 }, (_, g) => renderDepthFrame(analysis, g, 5, 64, 48));
    expect(meanAbsError(frames[0], frames[1], 2)).toBeGreaterThan(0.0002);
    expect(meanAbsError(frames[1], frames[2], 2)).toBeGreaterThan(0.0002);
    const first = frames[0];
    const last = frames[4];
    expect(meanAbsError(first, last, 2)).toBeLessThan(0.15);
  });

  it('reads parallax from shots of a textured scene', () => {
    const base = makeRgbaTexture(64, 48, 23);
    // Top band (near) slides further sideways than bottom band (far).
    const moved = { width: 64, height: 48, data: new Float32Array(64 * 48 * 4) };
    for (let y = 0; y < 48; y++) {
      const dx = y < 24 ? 2 : 0.5;
      for (let x = 0; x < 64; x++) {
        const sx = Math.min(63, Math.max(0, Math.round(x - dx)));
        const o = (y * 64 + x) * 4;
        const so = (y * 64 + sx) * 4;
        for (let c = 0; c < 4; c++) moved.data[o + c] = base.data[so + c];
      }
    }
    const result = analyseDepth([base, moved]);
    expect(result.available).toBe(true);
    expect(result.depth).toBeDefined();
    if (result.available) {
      const frames = renderDepthFrames([base, moved], { frames: 5 });
      expect(frames).toHaveLength(5);
      expect(meanAbsError(frames[0], frames[1], 4)).toBeGreaterThan(0.0002);
    }
  });
});
