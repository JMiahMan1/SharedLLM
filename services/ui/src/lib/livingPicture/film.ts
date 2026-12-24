/**
 * Shared living picture film preparation: turns options and picture planes
 * into a frame renderer for any output size, used by both the live preview
 * and the saver. Pure except for the typed array maths; no DOM, no network.
 */

import { analyseDepth, renderDepthAt } from './depth';
import { resizeRgbaCover, type RgbaPlane } from './image';
import { analyseMemory, renderMemoryAt } from './memory';
import { analyseMoments, analysePairFast, equalizeBrightness, equalizeSequence, renderPairFrame, type PairMotion } from './render';
import type { LivingPictureOptions, LivingPictureShape } from './types';

export const MIN_DURATION_S = 2;
export const MAX_DURATION_S = 30;
export const MIN_SPEED = 0.5;
export const MAX_SPEED = 2;
/** Seconds one shot takes to flow into the next at normal pace, and one sway of the depth style. */
const FLOW_S = 1.2;
const SWAY_S = 3;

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

/**
 * How often the movement runs through within the chosen length. Shots taken
 * seconds apart look alive only at about the pace they were taken, so a longer
 * film repeats the movement instead of slowing it down. A memory film runs once.
 */
export function passesFor(options: LivingPictureOptions, pictureCount: number): number {
  if (options.style === 'memory') return 1;
  const once = options.style === 'depth' ? SWAY_S / 2 : Math.max(1, pictureCount - 1) * FLOW_S;
  const pass = options.loop === 'back-and-forth' ? 2 * once : once;
  return Math.max(1, Math.round((options.duration * options.speed) / pass));
}

/** Where the movement (0..1) is when the film is at u (0..1). Back-and-forth slows gently at both ends. */
export function phaseAt(u: number, options: LivingPictureOptions, pictureCount: number): number {
  const at = Math.max(0, Math.min(1, u)) * passesFor(options, pictureCount);
  return phaseOf(u >= 1 ? 1 : at % 1, options);
}

/** The same for one pass of the movement. */
export function phaseOf(local: number, options: Pick<LivingPictureOptions, 'loop'>): number {
  return options.loop === 'back-and-forth' ? (1 - Math.cos(2 * Math.PI * local)) / 2 : local;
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

/**
 * Which moment of the movement each frame shows. Frames that show the same
 * moment (every repeat, and the way back) are drawn once and used again.
 */
export function frameMoments(count: number, options: LivingPictureOptions, pictureCount: number): number[] {
  const perPass = Math.max(2, 2 * Math.round(count / passesFor(options, pictureCount) / 2));
  return Array.from({ length: count }, (_, i) => {
    const at = i % perPass;
    return options.loop === 'back-and-forth' ? Math.min(at, perPass - at) / perPass : at / (options.style === 'memory' ? perPass - 1 : perPass);
  });
}

/**
 * Longest side to read and save the pictures at. Every picture is held as
 * floating point numbers while the film is made, so a full-size phone photo
 * would take some 200 MB; many pictures or a small phone get fewer pixels.
 */
export function workingSide(pictureCount: number): number {
  const memory = typeof navigator === 'undefined' ? undefined : (navigator as Navigator & { deviceMemory?: number }).deviceMemory;
  const side = memory !== undefined && memory <= 2 ? 384 : memory !== undefined && memory <= 4 ? 540 : 960;
  return pictureCount > 8 ? Math.min(side, 540) : pictureCount > 4 ? Math.min(side, 720) : side;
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
    const steady: RgbaPlane[] = [sized[0]];
    const motions: PairMotion[] = [];
    // Every shot is lined up with the one before it as already lined up, so the
    // whole film stands still like on a tripod and nothing jumps between shots.
    for (const next of sized.slice(1)) {
      const last = steady[steady.length - 1];
      const motion = analysePairFast(last, next);
      motions.push(motion);
      steady.push(motion.aligned ?? equalizeBrightness(last, next));
    }
    return {
      style: 'moments',
      width,
      height,
      images: steady,
      renderAt: (phase: number) => {
        const at = Math.max(0, Math.min(1, phase)) * motions.length;
        const pair = Math.min(motions.length - 1, Math.floor(at));
        const t = at - pair;
        if (t <= 0) return steady[pair];
        if (t >= 1) return steady[pair + 1];
        return renderPairFrame(steady[pair], steady[pair + 1], motions[pair], t);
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
