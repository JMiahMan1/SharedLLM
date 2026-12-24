/**
 * Style 3 "Depth": a gentle sense of depth from two or more shots taken
 * from slightly different places. After lining the pictures up, the
 * residual flow between them says which parts are near (they move more)
 * and which are far (they barely move). When the shots do not carry that
 * parallax, the style says so instead of inventing depth.
 * Pure functions on RGBA planes, testable without a browser.
 */

import { alignPair, warpBySimilarity } from './align';
import { flowConfidence, opticalFlow, type FlowOptions } from './flow';
import { downscaleGray, rgbaToGray, type RgbaPlane } from './image';
import { equalizeBrightness } from './render';
import type { ImageDataGray } from './types';

export interface DepthAnalysis {
  /** Whether these shots carry usable parallax. */
  available: boolean;
  /** Why depth is unavailable, when it is not. */
  reason?: string;
  /** Plane size the depth map describes. */
  width: number;
  height: number;
  /** Normalised depth 0 (far) to 1 (near); only when available. */
  depth?: Float32Array;
  /** Base picture the depth camera move shows. */
  image?: RgbaPlane;
  /** Mean residual motion in pixels after alignment. */
  motion: number;
  /** Fraction of pixels whose flow was not trusted. */
  untrusted: number;
}

export interface DepthOptions {
  /** Longest side used to estimate flow; the depth map is scaled back up. */
  workSize?: number;
  /** Passed to opticalFlow. */
  flow?: FlowOptions;
  /** Alignment error above this means the shots do not line up. */
  maxAlignError?: number;
  /** Residual motion below this (pixels) means the shots carry no parallax. */
  minMotion?: number;
  /** Fraction of untrusted flow above this means no reliable depth. */
  maxUntrusted?: number;
}


function resizeRgba(src: RgbaPlane, dw: number, dh: number): RgbaPlane {
  const data = new Float32Array(dw * dh * 4);
  for (let y = 0; y < dh; y++) {
    const sy = ((y + 0.5) / dh) * src.height - 0.5;
    const y0 = Math.max(0, Math.min(src.height - 1, Math.floor(sy)));
    const y1 = Math.min(src.height - 1, y0 + 1);
    const fy = Math.max(0, Math.min(1, sy - y0));
    for (let x = 0; x < dw; x++) {
      const sx = ((x + 0.5) / dw) * src.width - 0.5;
      const x0 = Math.max(0, Math.min(src.width - 1, Math.floor(sx)));
      const x1 = Math.min(src.width - 1, x0 + 1);
      const fx = Math.max(0, Math.min(1, sx - x0));
      const o = (y * dw + x) * 4;
      const o00 = (y0 * src.width + x0) * 4;
      const o10 = (y0 * src.width + x1) * 4;
      const o01 = (y1 * src.width + x0) * 4;
      const o11 = (y1 * src.width + x1) * 4;
      for (let c = 0; c < 4; c++) {
        const a = src.data[o00 + c] * (1 - fx) + src.data[o10 + c] * fx;
        const b = src.data[o01 + c] * (1 - fx) + src.data[o11 + c] * fx;
        data[o + c] = a * (1 - fy) + b * fy;
      }
    }
  }
  return { width: dw, height: dh, data };
}

function boxBlurField(values: Float32Array, w: number, h: number, radius: number): Float32Array {
  const tmp = new Float32Array(values.length);
  const out = new Float32Array(values.length);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let sum = 0;
      let count = 0;
      for (let dx = -radius; dx <= radius; dx++) {
        const xx = x + dx;
        if (xx < 0 || xx >= w) continue;
        sum += values[y * w + xx];
        count++;
      }
      tmp[y * w + x] = sum / count;
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let sum = 0;
      let count = 0;
      for (let dy = -radius; dy <= radius; dy++) {
        const yy = y + dy;
        if (yy < 0 || yy >= h) continue;
        sum += tmp[yy * w + x];
        count++;
      }
      out[y * w + x] = sum / count;
    }
  }
  return out;
}

function resizeDepth(src: Float32Array, sw: number, sh: number, dw: number, dh: number): Float32Array {
  const out = new Float32Array(dw * dh);
  for (let y = 0; y < dh; y++) {
    const sy = ((y + 0.5) / dh) * sh - 0.5;
    const y0 = Math.max(0, Math.min(sh - 1, Math.floor(sy)));
    const y1 = Math.min(sh - 1, y0 + 1);
    const fy = Math.max(0, Math.min(1, sy - y0));
    for (let x = 0; x < dw; x++) {
      const sx = ((x + 0.5) / dw) * sw - 0.5;
      const x0 = Math.max(0, Math.min(sw - 1, Math.floor(sx)));
      const x1 = Math.min(sw - 1, x0 + 1);
      const fx = Math.max(0, Math.min(1, sx - x0));
      const a = src[y0 * sw + x0] * (1 - fx) + src[y0 * sw + x1] * fx;
      const b = src[y1 * sw + x0] * (1 - fx) + src[y1 * sw + x1] * fx;
      out[y * dw + x] = a * (1 - fy) + b * fy;
    }
  }
  return out;
}

/**
 * Estimate a depth map from the parallax between the first picture and
 * the others. Returns available false with a plain reason when the shots
 * are too alike, too different or do not line up.
 */
export function analyseDepth(images: RgbaPlane[], options: DepthOptions = {}): DepthAnalysis {
  const first = images[0];
  if (!first) return { available: false, reason: 'Add two or more pictures from slightly different places.', width: 1, height: 1, motion: 0, untrusted: 0 };
  if (images.length < 2) {
    return { available: false, reason: 'Depth needs two or more pictures taken from slightly different places.', width: first.width, height: first.height, motion: 0, untrusted: 0 };
  }
  for (const img of images) {
    if (img.width !== first.width || img.height !== first.height) {
      return { available: false, reason: 'Depth needs pictures of the same size.', width: first.width, height: first.height, motion: 0, untrusted: 0 };
    }
  }
  const longest = Math.max(first.width, first.height);
  const workSize = options.workSize ?? 160;
  const factor = longest > workSize ? workSize / longest : 1;
  const workW = Math.max(8, Math.round(first.width * factor));
  const workH = Math.max(8, Math.round(first.height * factor));

  const ref = first;
  const grayA: ImageDataGray = downscaleGray(rgbaToGray(ref), factor);
  const workRef = resizeRgba(ref, grayA.width, grayA.height);
  let sumU = 0;
  let sumV = 0;
  let samples = 0;
  let sumUntrusted = 0;
  let pairs = 0;
  const depthWork = new Float32Array(workW * workH);

  for (let k = 1; k < images.length; k++) {
    const eq = equalizeBrightness(first, images[k]);
    const grayBFull = rgbaToGray(eq);
    const grayB: ImageDataGray = downscaleGray(grayBFull, factor);
    const { transform, error, coverage } = alignPair(grayA, grayB, { workSize: Math.min(workSize, 192) });
    if (error > (options.maxAlignError ?? 0.12) || coverage < 0.35) {
      return { available: false, reason: 'These pictures do not line up closely enough to read depth.', width: first.width, height: first.height, motion: 0, untrusted: 1 };
    }
    const warped = warpBySimilarity(grayB, transform, grayA.width, grayA.height);
    const aligned: ImageDataGray = { width: grayA.width, height: grayA.height, data: Float32Array.from(warped.data) };
    for (let i = 0; i < aligned.data.length; i++) if (!warped.valid[i]) aligned.data[i] = grayA.data[i];
    if (aligned.width !== workW || aligned.height !== workH) continue;
    const forward = opticalFlow(grayA, aligned, options.flow);
    const backward = opticalFlow(aligned, grayA, options.flow);
    const workEq = resizeRgba(eq, grayA.width, grayA.height);
    const conf = flowConfidence(workRef, workEq, forward, backward);
    if (conf.meanError > 0.16) {
      return { available: false, reason: 'These pictures are too different to read depth from.', width: first.width, height: first.height, motion: 0, untrusted: conf.untrusted };
    }
    sumUntrusted += conf.untrusted;
    pairs++;
    for (let i = 0; i < depthWork.length; i++) {
      // Horizontal parallax carries most of the depth change from a small
      // sideways camera move; use the residual flow magnitude.
      const mag = Math.hypot(forward.u[i], forward.v[i]) * (conf.conf[i] ?? 0);
      depthWork[i] += mag;
      sumU += Math.abs(forward.u[i]);
      sumV += Math.abs(forward.v[i]);
      samples++;
    }
  }
  if (!pairs || !samples) {
    return { available: false, reason: 'These pictures do not carry usable depth.', width: first.width, height: first.height, motion: 0, untrusted: 1 };
  }
  const untrusted = sumUntrusted / pairs;
  const motion = (sumU + sumV) / samples;
  if (untrusted > (options.maxUntrusted ?? 0.55)) {
    return { available: false, reason: 'The motion between these shots is too uncertain to read depth from.', width: first.width, height: first.height, motion, untrusted };
  }
  if (motion < (options.minMotion ?? 0.12)) {
    return { available: false, reason: 'These shots are too alike for depth; try pictures from slightly different places.', width: first.width, height: first.height, motion, untrusted };
  }

  const smooth = boxBlurField(depthWork, workW, workH, 2);
  const sorted = Float32Array.from(smooth).sort();
  const lo = sorted[Math.floor(sorted.length * 0.05)] ?? 0;
  const hi = sorted[Math.floor(sorted.length * 0.95)] ?? lo;
  const span = hi - lo;
  if (span < 0.2) {
    return { available: false, reason: 'These shots carry too little parallax for depth; try moving the camera a little sideways between shots.', width: first.width, height: first.height, motion, untrusted };
  }
  const normalized = new Float32Array(smooth.length);
  for (let i = 0; i < smooth.length; i++) {
    normalized[i] = span > 1e-6 ? Math.max(0, Math.min(1, (smooth[i] - lo) / span)) : 0.5;
  }
  const depth = resizeDepth(normalized, workW, workH, first.width, first.height);
  return { available: true, width: first.width, height: first.height, depth, image: first, motion, untrusted };
}

function sampleDepth(depth: Float32Array, w: number, h: number, x: number, y: number): number {
  const cx = Math.max(0, Math.min(w - 1, x));
  const cy = Math.max(0, Math.min(h - 1, y));
  const x0 = Math.floor(cx);
  const y0 = Math.floor(cy);
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = cx - x0;
  const fy = cy - y0;
  const a = depth[y0 * w + x0] * (1 - fx) + depth[y0 * w + x1] * fx;
  const b = depth[y1 * w + x0] * (1 - fx) + depth[y1 * w + x1] * fx;
  return a * (1 - fy) + b * fy;
}

function sampleColor(src: RgbaPlane, x: number, y: number, out: Float32Array, o: number): void {
  const w = src.width;
  const h = src.height;
  const cx = Math.max(0, Math.min(w - 1, x));
  const cy = Math.max(0, Math.min(h - 1, y));
  const x0 = Math.floor(cx);
  const y0 = Math.floor(cy);
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = cx - x0;
  const fy = cy - y0;
  const o00 = (y0 * w + x0) * 4;
  const o10 = (y0 * w + x1) * 4;
  const o01 = (y1 * w + x0) * 4;
  const o11 = (y1 * w + x1) * 4;
  const w00 = (1 - fx) * (1 - fy);
  const w10 = fx * (1 - fy);
  const w01 = (1 - fx) * fy;
  const w11 = fx * fy;
  for (let c = 0; c < 4; c++) {
    out[o + c] = src.data[o00 + c] * w00 + src.data[o10 + c] * w10 + src.data[o01 + c] * w01 + src.data[o11 + c] * w11;
  }
}

/**
 * Render one gentle depth frame: a small sideways camera sway where near
 * parts move more than far parts, with a slight zoom so edges stay filled.
 * frameIndex runs 0..frameCount-1; the first and last rest.
 */
export function renderDepthFrame(
  analysis: DepthAnalysis,
  frameIndex: number,
  frameCount: number,
  outW: number,
  outH: number
): RgbaPlane {
  const g = Math.max(0, Math.min(Math.max(1, frameCount - 1), frameIndex));
  const progress = frameCount <= 1 ? 0 : g / (frameCount - 1);
  return renderDepthAt(analysis, progress, outW, outH);
}

/** Render a depth frame at timeline progress (0..1); 0 and 1 rest, 0.25 and 0.75 sway the other way. */
export function renderDepthAt(
  analysis: DepthAnalysis,
  progressInput: number,
  outW: number,
  outH: number
): RgbaPlane {
  if (!analysis.available || !analysis.depth || !analysis.image) {
    throw new Error(analysis.reason ?? 'These pictures do not carry usable depth.');
  }
  const src = analysis.image;
  const depth = analysis.depth;
  const progress = Math.max(0, Math.min(1, progressInput));
  const sway = Math.sin(progress * Math.PI * 2);
  const cover = Math.max(outW / src.width, outH / src.height);
  const zoom = cover * 1.035;
  const amplitude = src.width * 0.014;
  const data = new Float32Array(outW * outH * 4);
  const srcCx = src.width / 2;
  const srcCy = src.height / 2;
  const outCx = outW / 2;
  const outCy = outH / 2;
  const out: RgbaPlane = { width: outW, height: outH, data };
  for (let y = 0; y < outH; y++) {
    const qy = (y + 0.5 - outCy) / zoom + srcCy;
    for (let x = 0; x < outW; x++) {
      let qx = (x + 0.5 - outCx) / zoom + srcCx;
      const d = sampleDepth(depth, src.width, src.height, qx, qy);
      qx += sway * amplitude * (d - 0.5) * 2;
      sampleColor(src, qx - 0.5, qy - 0.5, data, (y * outW + x) * 4);
    }
  }
  return out;
}

/** Render a whole depth film in one go (for tests and small previews). */
export function renderDepthFrames(
  images: RgbaPlane[],
  options: DepthOptions & { frames: number; width?: number; height?: number } = { frames: 12 }
): RgbaPlane[] {
  const analysis = analyseDepth(images, options);
  if (!analysis.available) throw new Error(analysis.reason ?? 'These pictures do not carry usable depth.');
  const width = options.width ?? analysis.width;
  const height = options.height ?? analysis.height;
  const frames = Math.max(1, Math.floor(options.frames));
  const out: RgbaPlane[] = [];
  for (let g = 0; g < frames; g++) out.push(renderDepthFrame(analysis, g, frames, width, height));
  return out;
}
