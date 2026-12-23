/**
 * Helpers for building deterministic test pictures. Not used by the app.
 */

import type { ImageDataGray } from './types';

/** Small deterministic PRNG (mulberry32). */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Smooth multi-octave value noise in 0..1, deterministic per seed. */
export function makeGrayTexture(width: number, height: number, seed: number): ImageDataGray {
  const data = new Float32Array(width * height);
  const octaves = [4, 8, 16, 32];
  const weights = [0.45, 0.3, 0.17, 0.08];
  for (let o = 0; o < octaves.length; o++) {
    const cells = octaves[o];
    const rand = mulberry32(seed * 1000 + o * 77);
    const grid = new Float32Array((cells + 1) * (cells + 1));
    for (let i = 0; i < grid.length; i++) grid[i] = rand();
    const w = weights[o];
    for (let y = 0; y < height; y++) {
      const gy = (y / height) * cells;
      const y0 = Math.floor(gy);
      const fy = smooth(gy - y0);
      for (let x = 0; x < width; x++) {
        const gx = (x / width) * cells;
        const x0 = Math.floor(gx);
        const fx = smooth(gx - x0);
        const i00 = grid[y0 * (cells + 1) + x0];
        const i01 = grid[y0 * (cells + 1) + x0 + 1];
        const i10 = grid[(y0 + 1) * (cells + 1) + x0];
        const i11 = grid[(y0 + 1) * (cells + 1) + x0 + 1];
        const v = i00 * (1 - fx) * (1 - fy) + i01 * fx * (1 - fy) + i10 * (1 - fx) * fy + i11 * fx * fy;
        data[y * width + x] += v * w;
      }
    }
  }
  // Stretch contrast so the flow has something to hold on to.
  let min = Infinity;
  let max = -Infinity;
  for (let i = 0; i < data.length; i++) {
    if (data[i] < min) min = data[i];
    if (data[i] > max) max = data[i];
  }
  const span = max - min || 1;
  for (let i = 0; i < data.length; i++) data[i] = (data[i] - min) / span;
  return { width, height, data };
}

function smooth(t: number): number {
  return t * t * (3 - 2 * t);
}

export interface RgbaPlane {
  width: number;
  height: number;
  /** 4 values per pixel, 0..1. */
  data: Float32Array;
}

/** Colour version of a grayscale texture: each channel gets its own noise. */
export function makeRgbaTexture(width: number, height: number, seed: number): RgbaPlane {
  const g = makeGrayTexture(width, height, seed);
  const r = makeGrayTexture(width, height, seed + 101);
  const b = makeGrayTexture(width, height, seed + 202);
  const data = new Float32Array(width * height * 4);
  for (let i = 0; i < g.data.length; i++) {
    const o = i * 4;
    data[o] = 0.25 * g.data[i] + 0.75 * r.data[i];
    data[o + 1] = 0.25 * g.data[i] + 0.75 * g.data[(i + width) % g.data.length];
    data[o + 2] = 0.25 * g.data[i] + 0.75 * b.data[i];
    data[o + 3] = 1;
  }
  return { width, height, data };
}

/** Luma of an RGBA plane as a grayscale plane, for flow estimation. */
export function rgbaToGray(p: RgbaPlane): ImageDataGray {
  const data = new Float32Array(p.width * p.height);
  for (let i = 0; i < data.length; i++) {
    const o = i * 4;
    data[i] = 0.2126 * p.data[o] + 0.7152 * p.data[o + 1] + 0.0722 * p.data[o + 2];
  }
  return { width: p.width, height: p.height, data };
}

export function grayToRgba(gray: ImageDataGray): RgbaPlane {
  const data = new Float32Array(gray.width * gray.height * 4);
  for (let i = 0; i < gray.data.length; i++) {
    const o = i * 4;
    data[o] = gray.data[i];
    data[o + 1] = gray.data[i];
    data[o + 2] = gray.data[i];
    data[o + 3] = 1;
  }
  return { width: gray.width, height: gray.height, data };
}

/** Bilinear shift of an RGBA plane so content moves by (dx, dy). */
export function shiftRgba(src: RgbaPlane, dx: number, dy: number): RgbaPlane {
  const { width: w, height: h } = src;
  const data = new Float32Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const sx = x - dx;
      const sy = y - dy;
      const o = (y * w + x) * 4;
      if (sx < 0 || sy < 0 || sx > w - 1 || sy > h - 1) {
        const cx = Math.max(0, Math.min(w - 1, sx));
        const cy = Math.max(0, Math.min(h - 1, sy));
        sampleBilinear(src, cx, cy, data, o);
        continue;
      }
      sampleBilinear(src, sx, sy, data, o);
    }
  }
  return { width: w, height: h, data };
}

function sampleBilinear(src: RgbaPlane, x: number, y: number, out: Float32Array, o: number): void {
  const w = src.width;
  const h = src.height;
  const x0 = Math.max(0, Math.min(w - 1, Math.floor(x)));
  const y0 = Math.max(0, Math.min(h - 1, Math.floor(y)));
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = Math.max(0, Math.min(1, x - x0));
  const fy = Math.max(0, Math.min(1, y - y0));
  const d = src.data;
  for (let c = 0; c < 4; c++) {
    out[o + c] =
      d[(y0 * w + x0) * 4 + c] * (1 - fx) * (1 - fy) +
      d[(y0 * w + x1) * 4 + c] * fx * (1 - fy) +
      d[(y1 * w + x0) * 4 + c] * (1 - fx) * fy +
      d[(y1 * w + x1) * 4 + c] * fx * fy;
  }
}

/** Bilinear shift of a grayscale plane so content moves by (dx, dy). */
export function shiftGray(src: ImageDataGray, dx: number, dy: number): ImageDataGray {
  const { width: w, height: h } = src;
  const data = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const sx = x - dx;
      const sy = y - dy;
      const cx = Math.max(0, Math.min(w - 1, sx));
      const cy = Math.max(0, Math.min(h - 1, sy));
      const x0 = Math.floor(cx);
      const y0 = Math.floor(cy);
      const x1 = Math.min(w - 1, x0 + 1);
      const y1 = Math.min(h - 1, y0 + 1);
      const fx = cx - x0;
      const fy = cy - y0;
      data[y * w + x] =
        src.data[y0 * w + x0] * (1 - fx) * (1 - fy) +
        src.data[y0 * w + x1] * fx * (1 - fy) +
        src.data[y1 * w + x0] * (1 - fx) * fy +
        src.data[y1 * w + x1] * fx * fy;
    }
  }
  return { width: w, height: h, data };
}

/** Mean absolute difference over the interior (border excluded), 0..1. */
export function meanAbsError(a: RgbaPlane, b: RgbaPlane, border = 10): number {
  const { width: w, height: h } = a;
  let sum = 0;
  let count = 0;
  for (let y = border; y < h - border; y++) {
    for (let x = border; x < w - border; x++) {
      const o = (y * w + x) * 4;
      for (let c = 0; c < 3; c++) {
        sum += Math.abs(a.data[o + c] - b.data[o + c]);
        count++;
      }
    }
  }
  return count ? sum / count : 0;
}