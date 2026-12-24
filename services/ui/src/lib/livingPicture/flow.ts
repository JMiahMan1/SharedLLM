/**
 * Coarse-to-fine optical flow (Horn-Schunck) and two-way warp blending for
 * living pictures. Pure functions on planes of numbers.
 */

import { downscaleGray } from './image';
import type { FlowField, ImageDataGray } from './types';

export interface PyramidLevel {
  width: number;
  height: number;
  data: Float32Array;
}

/** Build a coarse-to-fine pyramid; each level is about half the size. */
export function buildPyramid(img: ImageDataGray, minSize = 24, maxLevels = 6): PyramidLevel[] {
  const levels: PyramidLevel[] = [{ width: img.width, height: img.height, data: Float32Array.from(img.data) }];
  let cur: PyramidLevel = levels[0];
  for (let i = 1; i < maxLevels; i++) {
    if (Math.min(cur.width, cur.height) <= minSize) break;
    const gray: ImageDataGray = { width: cur.width, height: cur.height, data: cur.data };
    const small = downscaleGray(gray, 0.5);
    blurGray(small, 1);
    cur = { width: small.width, height: small.height, data: small.data };
    levels.push(cur);
  }
  return levels;
}

/** Separable 3x3 box blur, in place. */
export function blurGray(img: ImageDataGray, passes = 1): void {
  const { width: w, height: h, data } = img;
  const tmp = new Float32Array(data.length);
  for (let p = 0; p < passes; p++) {
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        let sum = 0;
        let count = 0;
        for (let dy = -1; dy <= 1; dy++) {
          const yy = y + dy;
          if (yy < 0 || yy >= h) continue;
          for (let dx = -1; dx <= 1; dx++) {
            const xx = x + dx;
            if (xx < 0 || xx >= w) continue;
            sum += data[yy * w + xx];
            count++;
          }
        }
        tmp[y * w + x] = sum / count;
      }
    }
    data.set(tmp);
  }
}

export interface FlowOptions {
  /** Horn-Schunck smoothness; higher means smoother flow. */
  alpha?: number;
  /** Iterations at the coarsest level. */
  coarseIterations?: number;
  /** Iterations at each finer level. */
  fineIterations?: number;
}

/**
 * Optical flow from a to b: for each pixel of a, where its content went in b.
 * Coarse-to-fine Horn-Schunck on a pyramid of both planes. At every level
 * the current estimate warps b towards a first, and the flow is solved for
 * what is left, so even a shift much larger than the texture spacing comes
 * out right instead of stopping at half way.
 */
export function opticalFlow(a: ImageDataGray, b: ImageDataGray, options: FlowOptions = {}): FlowField {
  if (a.width !== b.width || a.height !== b.height) {
    throw new Error('opticalFlow needs equal sizes');
  }
  // Gradients of normalized pictures are small, so alpha stays small too;
  // a large alpha smooths the whole field away to nothing.
  const alpha = options.alpha ?? 1;
  const coarseIterations = options.coarseIterations ?? 60;
  const fineIterations = options.fineIterations ?? 25;

  const pyrA = buildPyramid(a);
  const pyrB = buildPyramid(b);
  const levels = Math.min(pyrA.length, pyrB.length);

  let u: Float32Array = new Float32Array(pyrA[levels - 1].width * pyrA[levels - 1].height);
  let v: Float32Array = new Float32Array(u.length);

  for (let level = levels - 1; level >= 0; level--) {
    const la = pyrA[level];
    const lb = pyrB[level];
    if (level < levels - 1) {
      // Carry the estimate up, doubling its values for the finer grid.
      const prev = pyrA[level + 1];
      const up = upsampleFlow(u, v, prev.width, prev.height, la.width, la.height);
      u = up.u;
      v = up.v;
    }
    // Warp b towards a with the current estimate, then solve for the rest.
    const negU = new Float32Array(u.length);
    const negV = new Float32Array(v.length);
    for (let i = 0; i < u.length; i++) {
      negU[i] = -u[i];
      negV[i] = -v[i];
    }
    const aligned = warpGrayByField(lb, negU, negV, 1);
    const zero = new Float32Array(la.width * la.height);
    const resid = hornSchunck(la, aligned, zero, zero, alpha, level === levels - 1 ? coarseIterations : fineIterations);
    for (let i = 0; i < u.length; i++) {
      u[i] += resid.u[i];
      v[i] += resid.v[i];
    }
  }

  return { width: a.width, height: a.height, u, v };
}

/** Bilinear warp of a grayscale plane by a flow field, with edge clamping. */
export function warpGrayByField(src: PyramidLevel, u: Float32Array, v: Float32Array, t: number): PyramidLevel {
  const { width: w, height: h } = src;
  const data = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const sx = Math.max(0, Math.min(w - 1, x - t * u[i]));
      const sy = Math.max(0, Math.min(h - 1, y - t * v[i]));
      const x0 = Math.floor(sx);
      const y0 = Math.floor(sy);
      const x1 = Math.min(w - 1, x0 + 1);
      const y1 = Math.min(h - 1, y0 + 1);
      const fx = sx - x0;
      const fy = sy - y0;
      data[i] =
        src.data[y0 * w + x0] * (1 - fx) * (1 - fy) +
        src.data[y0 * w + x1] * fx * (1 - fy) +
        src.data[y1 * w + x0] * (1 - fx) * fy +
        src.data[y1 * w + x1] * fx * fy;
    }
  }
  return { width: w, height: h, data };
}

function hornSchunck(
  a: PyramidLevel,
  b: PyramidLevel,
  uIn: Float32Array,
  vIn: Float32Array,
  alpha: number,
  iterations: number
): { u: Float32Array; v: Float32Array } {
  const { width: w, height: h } = a;
  const n = w * h;
  // Spatial and temporal gradients with central differences.
  const ix = new Float32Array(n);
  const iy = new Float32Array(n);
  const it = new Float32Array(n);
  for (let y = 0; y < h; y++) {
    const ym = Math.max(0, y - 1) * w;
    const yp = Math.min(h - 1, y + 1) * w;
    const yc = y * w;
    for (let x = 0; x < w; x++) {
      const xm = Math.max(0, x - 1);
      const xp = Math.min(w - 1, x + 1);
      const ia = a.data;
      const ib = b.data;
      ix[y * w + x] = ((ia[yc + xp] - ia[yc + xm]) + (ib[yc + xp] - ib[yc + xm])) * 0.5;
      iy[y * w + x] = ((ia[yp + x] - ia[ym + x]) + (ib[yp + x] - ib[ym + x])) * 0.5;
      it[y * w + x] = ib[yc + x] - ia[yc + x];
    }
  }

  // Warm start: the best single translation over the whole image, from the
  // 2x2 least-squares system. Without it, Horn-Schunck diffusion needs
  // hundreds of iterations to carry a global shift across the picture.
  let sumXX = 0;
  let sumXY = 0;
  let sumYY = 0;
  let sumXt = 0;
  let sumYt = 0;
  for (let i = 0; i < n; i++) {
    sumXX += ix[i] * ix[i];
    sumXY += ix[i] * iy[i];
    sumYY += iy[i] * iy[i];
    sumXt += ix[i] * it[i];
    sumYt += iy[i] * it[i];
  }
  const det = sumXX * sumYY - sumXY * sumXY;
  let u0 = 0;
  let v0 = 0;
  if (Math.abs(det) > 1e-12) {
    u0 = (sumYY * -sumXt - sumXY * -sumYt) / det;
    v0 = (sumXX * -sumYt - sumXY * -sumXt) / det;
    const limit = Math.max(w, h) * 0.5;
    u0 = Math.max(-limit, Math.min(limit, u0));
    v0 = Math.max(-limit, Math.min(limit, v0));
  }

  // Keep an upsampled coarse estimate when there is one; otherwise start
  // from the least-squares translation.
  let inputEmpty = true;
  for (let i = 0; i < uIn.length && inputEmpty; i++) {
    if (uIn[i] !== 0 || vIn[i] !== 0) inputEmpty = false;
  }
  const u = new Float32Array(n);
  const v = new Float32Array(n);
  if (inputEmpty) {
    u.fill(u0);
    v.fill(v0);
  } else {
    u.set(uIn.subarray(0, Math.min(n, uIn.length)));
    v.set(vIn.subarray(0, Math.min(n, vIn.length)));
  }
  const uAvg = new Float32Array(n);
  const vAvg = new Float32Array(n);
  const alphaSq = alpha * alpha;

  for (let iter = 0; iter < iterations; iter++) {
    for (let y = 0; y < h; y++) {
      const ym = Math.max(0, y - 1) * w;
      const yp = Math.min(h - 1, y + 1) * w;
      const yc = y * w;
      for (let x = 0; x < w; x++) {
        const xm = Math.max(0, x - 1);
        const xp = Math.min(w - 1, x + 1);
        uAvg[yc + x] = (u[yc + xm] + u[yc + xp] + u[ym + x] + u[yp + x]) * 0.25;
        vAvg[yc + x] = (v[yc + xm] + v[yc + xp] + v[ym + x] + v[yp + x]) * 0.25;
      }
    }
    for (let i = 0; i < n; i++) {
      const gradSq = ix[i] * ix[i] + iy[i] * iy[i];
      const num = ix[i] * uAvg[i] + iy[i] * vAvg[i] + it[i];
      const denom = alphaSq + gradSq;
      u[i] = uAvg[i] - (ix[i] * num) / denom;
      v[i] = vAvg[i] - (iy[i] * num) / denom;
    }
  }
  return { u, v };
}

function upsampleFlow(u: Float32Array, v: Float32Array, w: number, h: number, upW: number, upH: number): { u: Float32Array; v: Float32Array } {
  const outU = new Float32Array(upW * upH);
  const outV = new Float32Array(upW * upH);
  for (let y = 0; y < upH; y++) {
    const sy = Math.min(h - 1, (y + 0.5) * (h / upH) - 0.5);
    const y0 = Math.max(0, Math.floor(sy));
    const y1 = Math.min(h - 1, y0 + 1);
    const fy = Math.max(0, Math.min(1, sy - y0));
    for (let x = 0; x < upW; x++) {
      const sx = Math.min(w - 1, (x + 0.5) * (w / upW) - 0.5);
      const x0 = Math.max(0, Math.floor(sx));
      const x1 = Math.min(w - 1, x0 + 1);
      const fx = Math.max(0, Math.min(1, sx - x0));
      const i00 = y0 * w + x0;
      const i01 = y0 * w + x1;
      const i10 = y1 * w + x0;
      const i11 = y1 * w + x1;
      outU[y * upW + x] = 2 * (u[i00] * (1 - fx) * (1 - fy) + u[i01] * fx * (1 - fy) + u[i10] * (1 - fx) * fy + u[i11] * fx * fy);
      outV[y * upW + x] = 2 * (v[i00] * (1 - fx) * (1 - fy) + v[i01] * fx * (1 - fy) + v[i10] * (1 - fx) * fy + v[i11] * fx * fy);
    }
  }
  return { u: outU, v: outV };
}

export interface WarpedPlane {
  width: number;
  height: number;
  /** RGBA, 4 values per pixel, 0..1. */
  data: Float32Array;
  /** 1 where the sample landed inside the source, 0 outside. */
  valid: Uint8Array;
}

/**
 * Warp an RGBA plane by a flow field scaled by t: each output pixel takes
 * the source colour at (x - t*u, y - t*v). Bilinear, clamped at edges with
 * a validity mask for samples that fell outside.
 */
export function warpByField(
  src: { width: number; height: number; data: Float32Array },
  u: Float32Array,
  v: Float32Array,
  t: number
): WarpedPlane {
  const { width: w, height: h } = src;
  const data = new Float32Array(w * h * 4);
  const valid = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const sx = x - t * u[i];
      const sy = y - t * v[i];
      const o = i * 4;
      if (sx < 0 || sy < 0 || sx > w - 1 || sy > h - 1) {
        valid[i] = 0;
        // Clamp so the frame never shows holes; the mask drives blending.
        const cx = Math.max(0, Math.min(w - 1, sx));
        const cy = Math.max(0, Math.min(h - 1, sy));
        bilinearSample(src, cx, cy, data, o);
        continue;
      }
      valid[i] = 1;
      bilinearSample(src, sx, sy, data, o);
    }
  }
  return { width: w, height: h, data, valid };
}

function bilinearSample(src: { width: number; height: number; data: Float32Array }, x: number, y: number, out: Float32Array, o: number): void {
  const w = src.width;
  const h = src.height;
  const x0 = Math.max(0, Math.min(w - 1, Math.floor(x)));
  const y0 = Math.max(0, Math.min(h - 1, Math.floor(y)));
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = Math.max(0, Math.min(1, x - x0));
  const fy = Math.max(0, Math.min(1, y - y0));
  const i00 = (y0 * w + x0) * 4;
  const i01 = (y0 * w + x1) * 4;
  const i10 = (y1 * w + x0) * 4;
  const i11 = (y1 * w + x1) * 4;
  const d = src.data;
  for (let c = 0; c < 4; c++) {
    out[o + c] =
      d[i00 + c] * (1 - fx) * (1 - fy) +
      d[i01 + c] * fx * (1 - fy) +
      d[i10 + c] * (1 - fx) * fy +
      d[i11 + c] * fx * fy;
  }
}

export interface FlowConfidence {
  /** Per pixel, 0 (do not trust) to 1 (trust). */
  conf: Float32Array;
  /** Mean absolute error of the forward prediction, 0..1-ish. */
  meanError: number;
  /** Fraction of pixels with conf below 0.5. */
  untrusted: number;
}

/**
 * Check the flow two ways before trusting it:
 * 1. Photometric: warp a fully forward and compare with b.
 * 2. Cycle: the backward field, sampled where the forward field lands,
 *    must bring us back (forward + backward ~ 0).
 * Pixels that fail either check get low confidence, so blending fades
 * them instead of smearing.
 */
export function flowConfidence(
  a: { width: number; height: number; data: Float32Array },
  b: { width: number; height: number; data: Float32Array },
  forward: FlowField,
  backward: FlowField
): FlowConfidence {
  const pred = warpByField(a, forward.u, forward.v, 1);
  const { width: w, height: h } = a;
  const n = w * h;
  const conf = new Float32Array(n);
  let errSum = 0;
  let untrusted = 0;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      const o = i * 4;
      let err = 0;
      for (let c = 0; c < 3; c++) {
        const d = pred.data[o + c] - b.data[o + c];
        err += Math.abs(d);
      }
      err /= 3;
      // Cycle check: backward flow at the predicted spot should undo forward.
      const px = x + forward.u[i];
      const py = y + forward.v[i];
      let cycle: number;
      if (px >= 0 && py >= 0 && px <= w - 1 && py <= h - 1) {
        const bi = Math.floor(py) * w + Math.floor(px);
        const ux = backward.u[bi] + forward.u[i];
        const uy = backward.v[bi] + forward.v[i];
        cycle = Math.hypot(ux, uy);
      } else {
        cycle = 2;
      }
      errSum += err;
      // Soft knees: photometric full trust below 0.06, none above 0.22;
      // cycle full trust below 0.75 px, none above 2.5 px.
      const photometric = 1 - smoothStep(0.06, 0.22, err);
      const cyclic = 1 - smoothStep(0.75, 2.5, cycle);
      conf[i] = Math.min(photometric, cyclic);
      if (conf[i] < 0.5) untrusted++;
    }
  }
  return { conf, meanError: errSum / n, untrusted: untrusted / n };
}

function smoothStep(edge0: number, edge1: number, x: number): number {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)));
  return t * t * (3 - 2 * t);
}

export interface BlendOptions {
  /** Confidence per pixel from flowConfidence; optional. */
  conf?: Float32Array;
  /** Extra margin where the warp is invalid. */
  edgeFade?: number;
}

/**
 * One in-between frame between aligned a and b at time t (0..1).
 * Two-way warp and blend where the flow agrees, plain cross-fade where it
 * does not, so untrustworthy regions fade instead of smearing.
 */
export function blendPair(
  a: { width: number; height: number; data: Float32Array },
  b: { width: number; height: number; data: Float32Array },
  t: number,
  forward: FlowField,
  backward: FlowField,
  options: BlendOptions = {}
): { width: number; height: number; data: Float32Array } {
  const w = a.width;
  const h = a.height;
  const n = w * h;
  const out = new Float32Array(n * 4);
  const fwd = warpByField(a, forward.u, forward.v, t);
  // From b's side the content has not arrived yet: warp it back by the
  // remaining time, so both estimates meet in the middle at t = 0.5.
  const bwd = warpByField(b, backward.u, backward.v, 1 - t);
  const conf = options.conf;
  for (let i = 0; i < n; i++) {
    const o = i * 4;
    // Morph: the two warps, each counting most near its own picture, so a film starts and ends on the real shots.
    const bothValid = fwd.valid[i] && bwd.valid[i];
    const c = conf ? conf[i] : bothValid ? 1 : 0;
    for (let ch = 0; ch < 4; ch++) {
      const morph = (1 - t) * fwd.data[o + ch] + t * bwd.data[o + ch];
      let value: number;
      if (!bothValid) {
        // One side missing: use whichever warp is valid, else cross-fade.
        const cross = (1 - t) * a.data[o + ch] + t * b.data[o + ch];
        value = fwd.valid[i] ? fwd.data[o + ch] * 0.5 + cross * 0.5 : bwd.valid[i] ? bwd.data[o + ch] * 0.5 + cross * 0.5 : cross;
      } else {
        value = c * morph + (1 - c) * ((1 - t) * a.data[o + ch] + t * b.data[o + ch]);
      }
      out[o + ch] = value;
    }
  }
  return { width: w, height: h, data: out };
}
