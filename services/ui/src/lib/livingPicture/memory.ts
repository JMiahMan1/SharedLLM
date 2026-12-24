/**
 * Style 2 "Memory film": pictures from different days joined with soft
 * dissolves and slow camera moves that rest on what matters in each shot.
 * The browser may supply face focus points; otherwise the most detailed
 * area is chosen. Brightness is carried across the sequence so the film
 * does not flicker as the light changes.
 * Pure functions on RGBA planes, testable without a browser.
 */

import { equalizeSequence } from './render';
import { fillInvalidFrom, rgbaToGray, warpRgbaBySimilarity, type RgbaPlane } from './image';
import type { Transform } from './types';

export interface FocusPoint {
  /** Horizontal focus, 0 (left) to 1 (right). */
  x: number;
  /** Vertical focus, 0 (top) to 1 (bottom). */
  y: number;
}

export interface MemoryAnalysis {
  /** Brightness-evened pictures in order. */
  images: RgbaPlane[];
  /** Where each picture's camera move rests. */
  focus: FocusPoint[];
}

export interface MemoryOptions {
  /** Soft dissolve length as a share of one picture's segment (0 to 0.45). */
  dissolve?: number;
  /** Optional focus points (for example from a face detector), one per picture. */
  focus?: readonly FocusPoint[];
}

function smooth(t: number): number {
  const u = Math.max(0, Math.min(1, t));
  return u * u * (3 - 2 * u);
}

/**
 * Find the most detailed area of a picture: the block with the most local
 * contrast, weighted gently toward the middle where people usually are.
 * Flat pictures return the centre.
 */
export function detailFocus(plane: RgbaPlane): FocusPoint {
  const gray = rgbaToGray(plane);
  const w = gray.width;
  const h = gray.height;
  if (w < 4 || h < 4) return { x: 0.5, y: 0.5 };
  const cells = 5;
  const scores = new Float64Array(cells * cells);
  for (let y = 1; y < h - 1; y++) {
    for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      const gx = gray.data[i + 1] - gray.data[i - 1];
      const gy = gray.data[i + w] - gray.data[i - w];
      const cx = Math.min(cells - 1, Math.floor((x / w) * cells));
      const cy = Math.min(cells - 1, Math.floor((y / h) * cells));
      scores[cy * cells + cx] += gx * gx + gy * gy;
    }
  }
  let best = 0;
  let bestScore = 0;
  for (let cy = 0; cy < cells; cy++) {
    for (let cx = 0; cx < cells; cx++) {
      const nx = (cx + 0.5) / cells - 0.5;
      const ny = (cy + 0.5) / cells - 0.5;
      const middle = 1 - 0.35 * Math.sqrt(nx * nx + ny * ny) * 2;
      const score = scores[cy * cells + cx] * middle;
      if (score > bestScore) {
        bestScore = score;
        best = cy * cells + cx;
      }
    }
  }
  if (bestScore <= 1e-9) return { x: 0.5, y: 0.5 };
  const bx = best % cells;
  const by = Math.floor(best / cells);
  return { x: (bx + 0.5) / cells, y: (by + 0.5) / cells };
}

/** Prepare a memory film: even out brightness and choose focus points. */
export function analyseMemory(images: RgbaPlane[], options: MemoryOptions = {}): MemoryAnalysis {
  if (images.length === 0) throw new Error('a memory film needs at least one picture');
  const eq = equalizeSequence(images);
  const focus = eq.map((img, i) => {
    const supplied = options.focus?.[i];
    if (supplied && Number.isFinite(supplied.x) && Number.isFinite(supplied.y)) {
      return { x: Math.max(0, Math.min(1, supplied.x)), y: Math.max(0, Math.min(1, supplied.y)) };
    }
    return detailFocus(img);
  });
  return { images: eq, focus };
}

/**
 * Camera transform for one picture at local progress p (0..1): slow zoom
 * out and back in, resting on the focus point. The view stays inside the
 * picture, so no black edge appears during the move.
 */
export function memoryCamera(
  srcW: number,
  srcH: number,
  outW: number,
  outH: number,
  focus: FocusPoint,
  p: number
): Transform {
  const cover = Math.max(outW / srcW, outH / srcH);
  const eased = smooth(p);
  const zoom = 1.04 + 0.1 * Math.sin(Math.PI * eased);
  const scale = cover * zoom;
  const maxTx = Math.max(0, (srcW * scale - outW) / 2);
  const maxTy = Math.max(0, (srcH * scale - outH) / 2);
  const wantX = -(focus.x - 0.5) * srcW * scale;
  const wantY = -(focus.y - 0.5) * srcH * scale;
  return {
    tx: Math.max(-maxTx, Math.min(maxTx, wantX)),
    ty: Math.max(-maxTy, Math.min(maxTy, wantY)),
    rotation: 0,
    scale,
  };
}

/**
 * Render one frame of a memory film. frameIndex runs 0..frameCount-1 across
 * the whole film. Neighbouring pictures overlap in a soft dissolve; each
 * one moves slowly around its focus point.
 */
export function renderMemoryFrame(
  analysis: MemoryAnalysis,
  frameIndex: number,
  frameCount: number,
  outW: number,
  outH: number,
  options: MemoryOptions = {}
): RgbaPlane {
  const g = Math.max(0, Math.min(Math.max(1, frameCount - 1), frameIndex));
  const u = frameCount <= 1 ? 0 : g / (frameCount - 1);
  return renderMemoryAt(analysis, u, outW, outH, options);
}

/** Render a memory film frame at timeline progress u (0..1). */
export function renderMemoryAt(
  analysis: MemoryAnalysis,
  uInput: number,
  outW: number,
  outH: number,
  options: MemoryOptions = {}
): RgbaPlane {
  const n = analysis.images.length;
  if (n === 0) throw new Error('a memory film needs at least one picture');
  const u = Math.max(0, Math.min(1, uInput));
  const dissolve = Math.max(0.001, Math.min(0.45, options.dissolve ?? 0.2));
  const out = new Float32Array(outW * outH * 4);

  let totalWeight = 0;
  const contributions: Array<{ index: number; weight: number }> = [];
  for (let i = 0; i < n; i++) {
    const local = u * n - i;
    if (local < -dissolve || local > 1 + dissolve) continue;
    let weight = 1;
    if (i > 0 && local < dissolve) weight = smooth((local + dissolve) / (2 * dissolve));
    if (i < n - 1 && local > 1 - dissolve) weight = smooth((1 + dissolve - local) / (2 * dissolve));
    if (weight > 0.0005) {
      contributions.push({ index: i, weight });
      totalWeight += weight;
    }
  }
  if (contributions.length === 0) {
    contributions.push({ index: Math.min(n - 1, Math.max(0, Math.floor(u * n))), weight: 1 });
  }
  totalWeight = contributions.reduce((sum, c) => sum + c.weight, 0);

  for (const { index, weight } of contributions) {
    const local = Math.min(1, Math.max(0, u * n - index));
    const image = analysis.images[index];
    const focus = analysis.focus[index] ?? { x: 0.5, y: 0.5 };
    const transform = memoryCamera(image.width, image.height, outW, outH, focus, local);
    const warped = fillInvalidFrom(warpRgbaBySimilarity(image, transform, outW, outH), image);
    const share = weight / totalWeight;
    for (let i = 0; i < out.length; i++) out[i] += warped.data[i] * share;
  }
  return { width: outW, height: outH, data: out };
}

/** Render a whole memory film in one go (for tests and small previews). */
export function renderMemoryFrames(
  images: RgbaPlane[],
  options: MemoryOptions & { frames: number; width?: number; height?: number } = { frames: 12 }
): RgbaPlane[] {
  const analysis = analyseMemory(images, options);
  const ref = images[0];
  const width = options.width ?? ref.width;
  const height = options.height ?? ref.height;
  const frames = Math.max(1, Math.floor(options.frames));
  const out: RgbaPlane[] = [];
  for (let g = 0; g < frames; g++) out.push(renderMemoryFrame(analysis, g, frames, width, height, options));
  return out;
}
