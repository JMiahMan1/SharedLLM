/**
 * Alignment maths for living pictures: phase correlation for translation and
 * a coarse-to-fine search for rotation and scale. Pure functions on
 * grayscale planes, testable without a browser.
 */

import { fft2d, hannWindow, nextPow2 } from './fft';
import { downscaleGray, meanStd, normalizeBrightness } from './image';
import type { ImageDataGray, Transform } from './types';

export interface ShiftResult {
  /** Content motion of b relative to a: b(x, y) ~= a(x - dx, y - dy). */
  dx: number;
  dy: number;
  /** Peak strength, 0..1-ish; higher means a confident match. */
  strength: number;
}

/**
 * Phase correlation between two grayscale planes of the same size.
 * Both are windowed and padded to a common power-of-two size.
 * Returns the sub-pixel content motion of b relative to a.
 */
export function phaseCorrelate(a: ImageDataGray, b: ImageDataGray): ShiftResult {
  if (a.width !== b.width || a.height !== b.height) {
    throw new Error('phaseCorrelate needs equal sizes');
  }
  const w = nextPow2(a.width);
  const h = nextPow2(a.height);
  const n = w * h;
  const win = hannWindow(a.width, a.height);

  const reA = new Float64Array(n);
  const imA = new Float64Array(n);
  const reB = new Float64Array(n);
  const imB = new Float64Array(n);
  for (let y = 0; y < a.height; y++) {
    for (let x = 0; x < a.width; x++) {
      const idx = y * w + x;
      const winVal = win[y * a.width + x];
      reA[idx] = (a.data[y * a.width + x] - 0.5) * winVal;
      reB[idx] = (b.data[y * a.width + x] - 0.5) * winVal;
    }
  }
  fft2d(reA, imA, w, h);
  fft2d(reB, imB, w, h);

  const reP = new Float64Array(n);
  const imP = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const re = reA[i] * reB[i] + imA[i] * imB[i];
    const im = imA[i] * imB[i] - reA[i] * imB[i];
    const mag = Math.hypot(re, im) + 1e-9;
    reP[i] = re / mag;
    imP[i] = im / mag;
  }
  fft2d(reP, imP, w, h, true);

  // Find the peak (wrap-aware not needed: shifts are small).
  let best = -Infinity;
  let bestX = 0;
  let bestY = 0;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const v = reP[y * w + x];
      if (v > best) {
        best = v;
        bestX = x;
        bestY = y;
      }
    }
  }

  // Sub-pixel refinement by parabolic fit on each axis.
  const sample = (x: number, y: number) => reP[((y + h) % h) * w + ((x + w) % w)];
  const fx = subPixelPeak(sample(bestX - 1, bestY), best, sample(bestX + 1, bestY));
  const fy = subPixelPeak(sample(bestX, bestY - 1), best, sample(bestX, bestY + 1));

  // The inverse transform peaks at -motion; convert to a signed motion in
  // original pixels.
  let dx = -bestX - fx;
  let dy = -bestY - fy;
  if (dx < -w / 2) dx += w;
  if (dx > w / 2) dx -= w;
  if (dy < -h / 2) dy += h;
  if (dy > h / 2) dy -= h;

  let sum = 0;
  for (let i = 0; i < n; i++) sum += Math.abs(reP[i]);
  const strength = best / (sum / n + 1e-9);
  return { dx, dy, strength };
}

function subPixelPeak(left: number, centre: number, right: number): number {
  const denom = left - 2 * centre + right;
  if (Math.abs(denom) < 1e-12) return 0;
  const delta = (0.5 * (left - right)) / denom;
  return Math.max(-1, Math.min(1, delta));
}

/** Bilinear sample of a grayscale plane; returns -1 outside. */
function sampleGray(img: ImageDataGray, x: number, y: number): number {
  if (x < 0 || y < 0 || x >= img.width - 1 || y >= img.height - 1) return -1;
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const fx = x - x0;
  const fy = y - y0;
  const i = y0 * img.width + x0;
  const v00 = img.data[i];
  const v10 = img.data[i + 1];
  const v01 = img.data[i + img.width];
  const v11 = img.data[i + img.width + 1];
  return v00 * (1 - fx) * (1 - fy) + v10 * fx * (1 - fy) + v01 * (1 - fx) * fy + v11 * fx * fy;
}

/**
 * Warp `src` by a similarity transform into a canvas of outW x outH.
 * Mapping (same convention as drawing): a point p of src, relative to the
 * src centre, lands at R(rotation) * scale * p + (tx, ty) relative to the
 * out centre. Outside samples become -1 and are excluded from scores.
 */
export function warpBySimilarity(src: ImageDataGray, t: Transform, outW: number, outH: number): ImageDataGray & { valid: Uint8Array } {
  const out: ImageDataGray = { width: outW, height: outH, data: new Float32Array(outW * outH) };
  const valid = new Uint8Array(outW * outH);
  const cos = Math.cos(-t.rotation);
  const sin = Math.sin(-t.rotation);
  const invS = 1 / t.scale;
  const srcCx = src.width / 2;
  const srcCy = src.height / 2;
  const outCx = outW / 2;
  const outCy = outH / 2;
  for (let y = 0; y < outH; y++) {
    const qy = y + 0.5 - outCy;
    for (let x = 0; x < outW; x++) {
      const qx = x + 0.5 - outCx;
      // Undo translation, then rotation, then scale.
      const rx = qx - t.tx;
      const ry = qy - t.ty;
      const ux = (cos * rx - sin * ry) * invS + srcCx;
      const uy = (sin * rx + cos * ry) * invS + srcCy;
      const v = sampleGray(src, ux, uy);
      const idx = y * outW + x;
      if (v >= 0) {
        out.data[idx] = v;
        valid[idx] = 1;
      }
    }
  }
  return { ...out, valid };
}

/** Mean squared difference over pixels valid in both planes. */
export function maskedSsd(a: ImageDataGray, b: ImageDataGray, validA: Uint8Array, validB: Uint8Array): { ssd: number; count: number } {
  let ssd = 0;
  let count = 0;
  const n = Math.min(a.data.length, b.data.length);
  for (let i = 0; i < n; i++) {
    if (validA[i] && validB[i]) {
      const d = a.data[i] - b.data[i];
      ssd += d * d;
      count++;
    }
  }
  return { ssd, count };
}

export interface AlignResult {
  /** Transform that maps the moving image onto the reference frame. */
  transform: Transform;
  /** Normalised residual after alignment (0 is a perfect match). */
  error: number;
  /** Fraction of the reference frame covered by the warped image (0..1). */
  coverage: number;
}

export interface AlignOptions {
  /** Working size for the search; the longest side is capped to this. */
  workSize?: number;
  /** Max absolute rotation to try, radians. */
  maxRotation?: number;
  /** Scale range to try, e.g. [0.8, 1.25]. */
  scaleRange?: [number, number];
}

/**
 * Estimate the similarity transform (translation, rotation, scale) that maps
 * `mov` onto `ref`. Coarse-to-fine: a grid of rotation/scale candidates,
 * each scored after phase-correlation translation, then refined.
 */
export function alignPair(ref: ImageDataGray, mov: ImageDataGray, options: AlignOptions = {}): AlignResult {
  const workSize = options.workSize ?? 256;
  const maxRotation = options.maxRotation ?? 0.3;
  const [scaleMin, scaleMax] = options.scaleRange ?? [0.8, 1.25];

  const refW = downscaleToWork(ref, workSize);
  const movW = downscaleToWork(mov, workSize);
  // Even out brightness before comparing.
  const refStats = meanStd(refW);
  const movCopy: ImageDataGray = { width: movW.width, height: movW.height, data: Float32Array.from(movW.data) };
  normalizeBrightness(movCopy, refStats.mean, Math.min(refStats.std, 0.35));

  let best: AlignResult | null = null;
  // Coarse grid, then two refinement rounds with shrinking steps.
  let rotStep = maxRotation / 2;
  let scaleStep = (scaleMax - scaleMin) / 4;
  let rotCentre = 0;
  let scaleCentre = 1;

  for (let round = 0; round < 3; round++) {
    const rotations = gridPoints(rotCentre, rotStep, 3);
    const scales = gridPoints(scaleCentre, scaleStep, 3);
    let roundBest: AlignResult | null = null;
    for (const rot of rotations) {
      for (const scale of scales) {
        if (scale <= 0.05) continue;
        const candidate = scoreCandidate(refW, movCopy, rot, scale);
        if (!roundBest || candidate.error < roundBest.error) roundBest = candidate;
      }
    }
    if (!roundBest) break;
    if (!best || roundBest.error < best.error) best = roundBest;
    rotCentre = roundBest.transform.rotation;
    scaleCentre = roundBest.transform.scale;
    rotStep /= 4;
    scaleStep /= 4;
  }

  if (!best) {
    return { transform: { tx: 0, ty: 0, rotation: 0, scale: 1 }, error: 1, coverage: 0 };
  }

  // Scale the working-size transform back to full reference size.
  const factor = ref.width / refW.width;
  const transform: Transform = {
    tx: best.transform.tx * factor,
    ty: best.transform.ty * factor,
    rotation: best.transform.rotation,
    scale: best.transform.scale,
  };
  return { transform, error: best.error, coverage: best.coverage };
}

function gridPoints(centre: number, step: number, count: number): number[] {
  const pts: number[] = [];
  for (let i = -(count >> 1); i <= count >> 1; i++) pts.push(centre + i * step);
  return pts;
}

function scoreCandidate(ref: ImageDataGray, mov: ImageDataGray, rotation: number, scale: number): AlignResult {
  // First pass: translation only, to seed the search.
  const shift = phaseCorrelate(ref, mov);
  let t: Transform = { tx: -shift.dx, ty: -shift.dy, rotation, scale };
  let bestScore = Infinity;
  let bestT = t;
  let bestWarped: (ImageDataGray & { valid: Uint8Array }) | null = null;
  const allValid = new Uint8Array(ref.width * ref.height).fill(1);

  for (let iter = 0; iter < 2; iter++) {
    const warped = warpBySimilarity(mov, t, ref.width, ref.height);
    const plane = maskedToPlane(warped, ref);
    const { ssd, count } = maskedSsd(ref, { width: warped.width, height: warped.height, data: plane }, allValid, warped.valid);
    const err = count > 0 ? ssd / count : 1;
    if (err < bestScore) {
      bestScore = err;
      bestT = { ...t };
      bestWarped = warped;
    }
    // Re-estimate the remaining translation on the warped image.
    const shift2 = phaseCorrelate(ref, { width: warped.width, height: warped.height, data: plane });
    t = { tx: t.tx - shift2.dx, ty: t.ty - shift2.dy, rotation, scale };
  }

  let covered = 0;
  if (bestWarped) {
    for (let i = 0; i < bestWarped.valid.length; i++) {
      if (bestWarped.valid[i]) covered++;
    }
  }
  return {
    transform: bestT,
    error: bestScore,
    coverage: covered / (ref.width * ref.height),
  };
}

/** Replace invalid pixels of a warped plane with the reference values. */
function maskedToPlane(warped: ImageDataGray & { valid: Uint8Array }, ref: ImageDataGray): Float32Array {
  const data = Float32Array.from(warped.data);
  for (let i = 0; i < data.length; i++) {
    if (!warped.valid[i]) data[i] = ref.data[i];
  }
  return data;
}

/** Downscale a grayscale plane so its longest side is at most workSize. */
export function downscaleToWork(img: ImageDataGray, workSize: number): ImageDataGray {
  const longest = Math.max(img.width, img.height);
  if (longest <= workSize) return img;
  const factor = workSize / longest;
  return downscaleGray(img, factor);
}
