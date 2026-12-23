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
  ctx.save();
  ctx.translate(destWidth / 2, destHeight / 2);
  ctx.rotate(transform.rotation);
  ctx.scale(transform.scale, transform.scale);
  ctx.translate(transform.tx, transform.ty);
  ctx.drawImage(source, -source.width / 2, -source.height / 2);
  ctx.restore();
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