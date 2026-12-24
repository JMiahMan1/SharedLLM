/**
 * Image processing utilities for living pictures.
 * Pure functions working on ImageData, OffscreenCanvas, ImageBitmap.
 */

import type { ImageDataGray, Transform } from './types';

/** Luma coefficients (BT.709). */
const LUMA_R = 0.2126;
const LUMA_G = 0.7152;
const LUMA_B = 0.0722;

/** An RGBA plane of floats in 0..1, four values per pixel. */
export interface RgbaPlane {
  width: number;
  height: number;
  data: Float32Array;
}

/** Luma of an RGBA plane as a grayscale plane, for flow estimation. */
export function rgbaToGray(p: RgbaPlane): ImageDataGray {
  const data = new Float32Array(p.width * p.height);
  for (let i = 0; i < data.length; i++) {
    const o = i * 4;
    data[i] = LUMA_R * p.data[o] + LUMA_G * p.data[o + 1] + LUMA_B * p.data[o + 2];
  }
  return { width: p.width, height: p.height, data };
}

/**
 * Convert an ImageBitmap or OffscreenCanvas to normalized grayscale Float32Array.
 * @param source - Source image
 * @param targetWidth - Optional target width for downscaling
 * @param targetHeight - Optional target height for downscaling
 */
export async function toGrayscale(
  source: ImageBitmap | OffscreenCanvas,
  targetWidth?: number,
  targetHeight?: number
): Promise<ImageDataGray> {
  const width = targetWidth ?? source.width;
  const height = targetHeight ?? source.height;

  const canvas = new OffscreenCanvas(width, height);
  const ctx = canvas.getContext('2d', { willReadFrequently: true })!;
  ctx.drawImage(source, 0, 0, width, height);
  const imageData = ctx.getImageData(0, 0, width, height);

  const data = new Float32Array(width * height);
  const src = imageData.data;
  let idx = 0;
  for (let i = 0; i < src.length; i += 4) {
    data[idx++] = (src[i] * LUMA_R + src[i + 1] * LUMA_G + src[i + 2] * LUMA_B) / 255;
  }

  return { width, height, data };
}

/**
 * Downscale an ImageDataGray by a factor (e.g., 0.25 for 4x smaller).
 * Uses box filter for speed.
 */
export function downscaleGray(image: ImageDataGray, factor: number): ImageDataGray {
  const srcW = image.width;
  const srcH = image.height;
  const dstW = Math.max(1, Math.round(srcW * factor));
  const dstH = Math.max(1, Math.round(srcH * factor));
  const data = new Float32Array(dstW * dstH);

  const invFactor = 1 / factor;
  for (let y = 0; y < dstH; y++) {
    const srcY = Math.floor(y * invFactor);
    const srcYNext = Math.min(srcH - 1, Math.floor((y + 1) * invFactor));
    for (let x = 0; x < dstW; x++) {
      const srcX = Math.floor(x * invFactor);
      const srcXNext = Math.min(srcW - 1, Math.floor((x + 1) * invFactor));
      let sum = 0;
      let count = 0;
      for (let sy = srcY; sy <= srcYNext; sy++) {
        const row = sy * srcW;
        for (let sx = srcX; sx <= srcXNext; sx++) {
          sum += image.data[row + sx];
          count++;
        }
      }
      data[y * dstW + x] = sum / count;
    }
  }

  return { width: dstW, height: dstH, data };
}

/**
 * Compute the mean and standard deviation of a grayscale image.
 */
export function meanStd(image: ImageDataGray): { mean: number; std: number } {
  let sum = 0;
  const n = image.data.length;
  for (let i = 0; i < n; i++) sum += image.data[i];
  const mean = sum / n;
  let varSum = 0;
  for (let i = 0; i < n; i++) {
    const d = image.data[i] - mean;
    varSum += d * d;
  }
  return { mean, std: Math.sqrt(varSum / n) };
}

/**
 * Normalize image brightness to match a target mean/std.
 */
export function normalizeBrightness(image: ImageDataGray, targetMean: number, targetStd: number): void {
  const { mean, std } = meanStd(image);
  if (std === 0) return;
  const scale = targetStd / std;
  const shift = targetMean - mean * scale;
  for (let i = 0; i < image.data.length; i++) {
    const v = image.data[i] * scale + shift;
    image.data[i] = v < 0 ? 0 : v > 1 ? 1 : v;
  }
}

/**
 * Apply a transform to draw source onto destination canvas.
 */
export function drawTransformed(
  ctx: OffscreenCanvasRenderingContext2D,
  source: ImageBitmap | OffscreenCanvas,
  transform: Transform,
  destWidth: number,
  destHeight: number
): void {
  // Match warpBySimilarity: a source point p (from its centre) lands at
  // R(rotation) * scale * p + (tx, ty) from the destination centre, so the
  // translation is applied after rotation and scale.
  ctx.save();
  ctx.translate(destWidth / 2 + transform.tx, destHeight / 2 + transform.ty);
  ctx.rotate(transform.rotation);
  ctx.scale(transform.scale, transform.scale);
  ctx.drawImage(source, -source.width / 2, -source.height / 2);
  ctx.restore();
}

function sampleRgba(src: RgbaPlane, x: number, y: number, out: Float32Array, o: number): boolean {
  const w = src.width;
  const h = src.height;
  if (x < 0 || y < 0 || x > w - 1 || y > h - 1) return false;
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = x - x0;
  const fy = y - y0;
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
  return true;
}

/**
 * Warp a colour plane by a similarity transform into a canvas of outW x outH.
 * Mapping (same convention as drawing and warpBySimilarity): a source point
 * p, relative to the source centre, lands at R(rotation) * scale * p +
 * (tx, ty) relative to the output centre. Invalid output pixels are zeroed
 * and marked in valid, so callers can fill them from a reference plane.
 */
export function warpRgbaBySimilarity(
  src: RgbaPlane,
  t: Transform,
  outW: number,
  outH: number
): RgbaPlane & { valid: Uint8Array } {
  const data = new Float32Array(outW * outH * 4);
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
    const ry = qy - t.ty;
    for (let x = 0; x < outW; x++) {
      const qx = x + 0.5 - outCx;
      const rx = qx - t.tx;
      const ux = (cos * rx - sin * ry) * invS + srcCx;
      const uy = (sin * rx + cos * ry) * invS + srcCy;
      const idx = y * outW + x;
      const o = idx * 4;
      if (sampleRgba(src, ux, uy, data, o)) valid[idx] = 1;
    }
  }
  return { width: outW, height: outH, data, valid };
}

/** Fill invalid pixels of a warped plane from a same-sized reference. */
export function fillInvalidFrom(warped: RgbaPlane & { valid: Uint8Array }, ref: RgbaPlane): RgbaPlane {
  const data = Float32Array.from(warped.data);
  for (let i = 0; i < warped.valid.length; i++) {
    if (!warped.valid[i]) {
      const o = i * 4;
      data[o] = ref.data[o];
      data[o + 1] = ref.data[o + 1];
      data[o + 2] = ref.data[o + 2];
      data[o + 3] = ref.data[o + 3];
    }
  }
  return { width: warped.width, height: warped.height, data };
}

/** Cover-fit scale and offset: maps src into outW x outH filling it, centred. */
export function coverTransform(srcW: number, srcH: number, outW: number, outH: number): { scale: number; tx: number; ty: number } {
  const scale = Math.max(outW / srcW, outH / srcH);
  return { scale, tx: 0, ty: 0 };
}


/**
 * Compose two transforms: apply b then a.
 */
export function composeTransforms(a: Transform, b: Transform): Transform {
  // a after b: first b, then a
  const cosA = Math.cos(a.rotation);
  const sinA = Math.sin(a.rotation);

  // Combined rotation
  const rotation = a.rotation + b.rotation;

  // Combined scale
  const scale = a.scale * b.scale;

  // Combined translation (a's translation + a's rotation/scale applied to b's translation)
  const tx = a.tx + a.scale * (cosA * b.tx - sinA * b.ty);
  const ty = a.ty + a.scale * (sinA * b.tx + cosA * b.ty);

  return { tx, ty, rotation, scale };
}

/**
 * Invert a transform.
 */
export function invertTransform(t: Transform): Transform {
  const cos = Math.cos(-t.rotation);
  const sin = Math.sin(-t.rotation);
  const invScale = 1 / t.scale;
  return {
    tx: invScale * (cos * -t.tx - sin * -t.ty),
    ty: invScale * (sin * -t.tx + cos * -t.ty),
    rotation: -t.rotation,
    scale: invScale,
  };
}

/**
 * Create an identity transform.
 */
export function identityTransform(): Transform {
  return { tx: 0, ty: 0, rotation: 0, scale: 1 };
}

/**
 * Interpolate between two transforms.
 */
export function lerpTransform(a: Transform, b: Transform, t: number): Transform {
  return {
    tx: a.tx + (b.tx - a.tx) * t,
    ty: a.ty + (b.ty - a.ty) * t,
    rotation: a.rotation + (b.rotation - a.rotation) * t,
    scale: a.scale + (b.scale - a.scale) * t,
  };
}

/** Cover-fit a colour plane into outW x outH (fills the frame, centred, cropped). */
export function resizeRgbaCover(src: RgbaPlane, outW: number, outH: number): RgbaPlane {
  if (src.width === outW && src.height === outH) return { width: outW, height: outH, data: Float32Array.from(src.data) };
  const data = new Float32Array(outW * outH * 4);
  const scale = Math.max(outW / src.width, outH / src.height);
  const srcCx = src.width / 2;
  const srcCy = src.height / 2;
  const outCx = outW / 2;
  const outCy = outH / 2;
  for (let y = 0; y < outH; y++) {
    const uy = (y + 0.5 - outCy) / scale + srcCy;
    for (let x = 0; x < outW; x++) {
      const ux = (x + 0.5 - outCx) / scale + srcCx;
      sampleRgbaClamped(src, ux - 0.5, uy - 0.5, data, (y * outW + x) * 4);
    }
  }
  return { width: outW, height: outH, data };
}

function sampleRgbaClamped(src: RgbaPlane, x: number, y: number, out: Float32Array, o: number): void {
  const w = src.width;
  const h = src.height;
  if (x <= 0 || y <= 0 || x >= w - 1 || y >= h - 1) {
    const cx = Math.max(0, Math.min(w - 1, x));
    const cy = Math.max(0, Math.min(h - 1, y));
    // Edge clamp keeps the picture filled when a shape crop or camera move meets the border.
    const ix = Math.round(cx);
    const iy = Math.round(cy);
    const so = (iy * w + ix) * 4;
    out[o] = src.data[so];
    out[o + 1] = src.data[so + 1];
    out[o + 2] = src.data[so + 2];
    out[o + 3] = src.data[so + 3];
    return;
  }
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const x1 = Math.min(w - 1, x0 + 1);
  const y1 = Math.min(h - 1, y0 + 1);
  const fx = x - x0;
  const fy = y - y0;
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

/** Convert a plane of 0..1 floats to the RGBA bytes ImageData and gifenc expect. */
export function planeToBytes(plane: RgbaPlane): Uint8ClampedArray<ArrayBuffer> {
  const out = new Uint8ClampedArray(plane.width * plane.height * 4);
  for (let i = 0; i < out.length; i++) {
    const v = plane.data[i];
    out[i] = Math.round((v < 0 ? 0 : v > 1 ? 1 : v) * 255);
  }
  return out;
}
