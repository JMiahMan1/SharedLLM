/**
 * Shared living picture film preparation: turns options and picture planes
 * into a frame renderer for any output size, used by both the live preview
 * and the saver. Pure except for the typed array maths; no DOM, no network.
 */

import { analyseDepth, renderDepthAt } from './depth';
import { resizeRgbaCover, type RgbaPlane } from './image';
import { analyseMemory, renderMemoryAt } from './memory';
import { analyseMoments, equalizeSequence, renderPairFrame } from './render';
import type { LivingPictureOptions, LivingPictureShape } from './types';

export const MIN_DURATION_S = 2;
export const MAX_DURATION_S = 30;
export const MIN_SPEED = 0.5;
export const MAX_SPEED = 2;
export const PREVIEW_FPS = 10;
export const EXPORT_FPS = 12;
export const GIF_FPS = 10;

/** Clamp options to the limits the editor offers. */
export function normaliseOptions(options: LivingPictureOptions): LivingPictureOptions {
  const duration = Number.isFinite(options.duration) ? options.duration : 5;
  const speed = Number.isFinite(options.speed) ? options.speed : 1;
  return {
    ...options,
    duration: Math.max(MIN_DURATION_S, Math.min(MAX_DURATION_S, duration)),
    speed: Math.max(MIN_SPEED, Math.min(MAX_SPEED, speed)),
  };
}

/** Effective film length after speed: speed 2 plays twice as fast, clamped to 2..30 seconds. */
export function effectiveDurationSeconds(options: Pick<LivingPictureOptions, 'duration' | 'speed'>): number {
  const base = Math.max(MIN_DURATION_S, Math.min(MAX_DURATION_S, options.duration));
  const speed = Math.max(MIN_SPEED, Math.min(MAX_SPEED, options.speed));
  return Math.max(MIN_DURATION_S, Math.min(MAX_DURATION_S, base / speed));
}

/** Frame count for a film at a given frames per second (at least 2). */
export function frameCountFor(durationSeconds: number, fps: number): number {
  return Math.max(2, Math.round(durationSeconds * fps));
}

/** Output frame size for a picture and shape, fitted inside maxSide and even for video codecs. */
export function outputDimensions(
  srcW: number,
  srcH: number,
  shape: LivingPictureShape,
  maxSide: number
): { width: number; height: number } {
  const safeW = Math.max(1, srcW);
  const safeH = Math.max(1, srcH);
  const longSide = Math.max(2, Math.round(Math.min(maxSide, Math.max(safeW, safeH))));
  let ratio: number;
  if (shape === 'square') ratio = 1;
  else if (shape === 'tall') ratio = 3 / 4;
  else if (shape === 'wide') ratio = 16 / 9;
  else ratio = safeW / safeH;
  let width: number;
  let height: number;
  if (ratio >= 1) {
    width = longSide;
    height = Math.round(longSide / ratio);
  } else {
    height = longSide;
    width = Math.round(longSide * ratio);
  }
  const even = (n: number) => Math.max(2, Math.round(n / 2) * 2);
  return { width: even(width), height: even(height) };
}

/** Long side budget: fewer pixels on phones with less memory, never above 1080. */
export function defaultMaxSide(): number {
  if (typeof navigator !== 'undefined') {
    const memory = (navigator as Navigator & { deviceMemory?: number }).deviceMemory;
    if (typeof memory === 'number' && Number.isFinite(memory)) {
      if (memory <= 2) return 384;
      if (memory <= 4) return 540;
    }
  }
  return 720;
}

export type LoopMode = LivingPictureOptions['loop'];

/** Timeline phase 0..1 for frame g: round runs 0 to 1, back-and-forth goes to 1 and returns to 0. */
export function phaseForFrame(frameIndex: number, frameCount: number, loop: LoopMode): number {
  const u = frameCount <= 1 ? 0 : Math.max(0, Math.min(1, frameIndex / (frameCount - 1)));
  if (loop === 'back-and-forth') return 1 - Math.abs(2 * u - 1);
  return u;
}

export interface PreparedFilm {
  style: LivingPictureOptions['style'];
  width: number;
  height: number;
  /** The pictures resized into the output frame (for moments they are brightness-evened). */
  images: RgbaPlane[];
  /** Render a frame at timeline phase 0..1. */
  renderAt: (phase: number) => RgbaPlane;
  /** Why the requested style could not be prepared, when it cannot run. */
  unavailableReason?: string;
}

/**
 * Prepare a film for an output size. Style 1 needs two pictures and lines
 * each pair up; style 2 uses soft camera moves; style 3 needs parallax and
 * throws a kind error when the shots do not carry it.
 */
export function prepareLivingPicture(
  images: RgbaPlane[],
  options: LivingPictureOptions,
  width: number,
  height: number
): PreparedFilm {
  if (!images.length) throw new Error('Add at least one picture to bring to life.');
  const sized = images.map((img) => resizeRgbaCover(img, width, height));
  if (options.style === 'moments') {
    if (sized.length < 2) throw new Error('Moments needs at least two pictures. Add another picture or choose Memory film.');
    const eq = equalizeSequence(sized);
    const motions = analyseMoments(eq);
    const pairCount = motions.length;
    return {
      style: 'moments',
      width,
      height,
      images: eq,
      renderAt: (phase: number) => {
        const p = Math.max(0, Math.min(1, phase));
        const pos = p * pairCount;
        let pair = Math.floor(pos);
        if (pair >= pairCount) pair = pairCount - 1;
        if (pair < 0) pair = 0;
        const t = pos - pair;
        if (t <= 0) return eq[pair];
        if (t >= 1) return eq[pair + 1];
        const motion = motions[pair];
        if (!motion.usedFlow) {
          const a = eq[pair];
          const b = eq[pair + 1];
          const data = new Float32Array(width * height * 4);
          for (let i = 0; i < data.length; i++) data[i] = (1 - t) * a.data[i] + t * b.data[i];
          return { width, height, data };
        }
        return renderPairFrame(eq[pair], eq[pair + 1], motion, t);
      },
    };
  }
  if (options.style === 'memory') {
    const analysis = analyseMemory(sized);
    return {
      style: 'memory',
      width,
      height,
      images: analysis.images,
      renderAt: (phase: number) => renderMemoryAt(analysis, phase, width, height, { dissolve: 0.2 }),
    };
  }
  const analysis = analyseDepth(sized);
  if (!analysis.available) {
    return {
      style: 'depth',
      width,
      height,
      images: sized,
      unavailableReason: analysis.reason ?? 'These pictures do not carry usable depth.',
      renderAt: () => {
        throw new Error(analysis.reason ?? 'These pictures do not carry usable depth.');
      },
    };
  }
  return {
    style: 'depth',
    width,
    height,
    images: sized,
    renderAt: (phase: number) => renderDepthAt(analysis, phase, width, height),
  };
}

/** Whether moments can flow a sequence: every pair lines up closely enough. */
export function momentsCanFlow(images: RgbaPlane[], pairOptions?: Parameters<typeof analyseMoments>[1]): { ok: boolean; reason?: string } {
  if (images.length < 2) return { ok: false, reason: 'Moments needs at least two pictures.' };
  const motions = analyseMoments(equalizeSequence(images), pairOptions);
  const firstBad = motions.findIndex((m) => !m.usedFlow);
  if (firstBad < 0) return { ok: true };
  return { ok: false, reason: 'These pictures look quite different. Memory film can still join them gently.' };
}
