/**
 * Style 1 "Moments": shots taken seconds apart flow into each other like a
 * short film. Alignment on a small grey copy decides whether a pair can
 * flow at all, brightness is evened out, coarse-to-fine optical flow finds
 * the in-between, and a two-way warp and blend draws each frame, fading
 * instead of smearing wherever the flow is not trustworthy.
 * Pure functions on RGBA planes, testable without a browser.
 */

import { alignPair, warpBySimilarity } from './align';
import { blendPair, flowConfidence, opticalFlow, type FlowOptions } from './flow';
import { fillInvalidFrom, meanStd, normalizeBrightness, resizeRgbaCover, rgbaToGray, warpRgbaBySimilarity, type RgbaPlane } from './image';
import type { FlowField, ImageDataGray, Transform } from './types';

export interface PairMotionOptions {
  /** Longest side of the small grey copy used for alignment. */
  workSize?: number;
  /** Alignment error above this means the pair is too different to flow. */
  maxAlignError?: number;
  /** Coverage below this means the pair is too different to flow. */
  minCoverage?: number;
  /** Mean photometric error of the flow above this means too different. */
  maxFlowError?: number;
  /** Fraction of untrusted pixels above this means too different. */
  maxUntrusted?: number;
  /** Passed to opticalFlow in both directions. */
  flow?: FlowOptions;
}

export interface PairMotion {
  /** False when the pair is too different for flow; frames then cross-fade. */
  usedFlow: boolean;
  /** Why the flow was not used, so the editor can kindly offer the memory film. */
  reason?: 'too-different';
  /** Best estimate mapping b onto a's frame; meaningful when aligned. */
  transform: Transform;
  /** Normalised residual after alignment, 0 is a perfect match. */
  alignError: number;
  /** Fraction of a's frame covered by the aligned b, 0..1. */
  coverage: number;
  /** Displacement moving a's content towards b; zero when !usedFlow. */
  forward: FlowField;
  /** Displacement moving b's content towards a; zero when !usedFlow. */
  backward: FlowField;
  /** Per pixel trust 0..1; zeros when !usedFlow. */
  confidence: Float32Array;
  /** Mean photometric error of the forward prediction; 0 when !usedFlow. */
  flowError: number;
  /** Fraction of pixels below half trust; 0 when !usedFlow. */
  untrusted: number;
  /** Warped and colour-evened b in a's frame when the pair aligned; used for blending. */
  aligned?: RgbaPlane;
}

function zeroField(width: number, height: number): FlowField {
  const n = width * height;
  return { width, height, u: new Float32Array(n), v: new Float32Array(n) };
}

/**
 * Decide how two pictures of the same scene can be joined: a similarity
 * transform and a two-way flow when they line up well enough, otherwise a
 * plain fade with the reason 'too-different' for the editor to act on.
 */
export function analysePair(a: RgbaPlane, b: RgbaPlane, options: PairMotionOptions = {}): PairMotion {
  if (a.width !== b.width || a.height !== b.height) {
    throw new Error('moments pictures must all be the same size');
  }
  const grayA = rgbaToGray(a);
  const grayB = rgbaToGray(b);
  // Even out brightness before comparing and before the flow, so exposure
  // differences do not read as motion or as untrustworthy flow.
  const grayBEq: ImageDataGray = { width: grayB.width, height: grayB.height, data: Float32Array.from(grayB.data) };
  const stats = meanStd(grayA);
  normalizeBrightness(grayBEq, stats.mean, Math.min(stats.std, 0.35));

  const { transform, error: alignError, coverage } = alignPair(grayA, grayBEq, { workSize: options.workSize ?? 256 });

  const fade = (): PairMotion => ({
    usedFlow: false,
    reason: 'too-different',
    transform,
    alignError,
    coverage,
    forward: zeroField(a.width, a.height),
    backward: zeroField(a.width, a.height),
    confidence: new Float32Array(a.width * a.height),
    flowError: 0,
    untrusted: 0,
  });

  if (alignError > (options.maxAlignError ?? 0.05) || coverage < (options.minCoverage ?? 0.5)) {
    return fade();
  }

  // Apply the similarity alignment to both the grey copy and the colour
  // plane before estimating the residual flow, so flow only has to describe
  // local parallax and motion, not the camera turn, zoom and big shift that
  // alignPair already removed. Invalid edge pixels borrow a's content.
  const warpedGray = warpBySimilarity(grayBEq, transform, a.width, a.height);
  const alignedGray: ImageDataGray = {
    width: a.width,
    height: a.height,
    data: Float32Array.from(warpedGray.data),
  };
  for (let i = 0; i < alignedGray.data.length; i++) {
    if (!warpedGray.valid[i]) alignedGray.data[i] = grayA.data[i];
  }
  const alignedColor = fillInvalidFrom(
    warpRgbaBySimilarity(equalizeBrightness(a, b), transform, a.width, a.height),
    a
  );

  const forward = opticalFlow(grayA, alignedGray, options.flow);
  const backward = opticalFlow(alignedGray, grayA, options.flow);
  const { conf, meanError: flowError, untrusted } = flowConfidence(a, alignedColor, forward, backward);

  if (flowError > (options.maxFlowError ?? 0.1) || untrusted > (options.maxUntrusted ?? 0.4)) {
    return fade();
  }

  return { usedFlow: true, transform, alignError, coverage, forward, backward, confidence: conf, flowError, untrusted, aligned: alignedColor };
}

/** Read a coarse grid at full size. */
function enlarge(src: Float32Array, w: number, h: number, outW: number, outH: number, gain = 1): Float32Array {
  const out = new Float32Array(outW * outH);
  for (let y = 0; y < outH; y++) {
    const sy = Math.max(0, Math.min(h - 1, ((y + 0.5) * h) / outH - 0.5));
    const y0 = Math.floor(sy);
    const y1 = Math.min(h - 1, y0 + 1);
    const fy = sy - y0;
    for (let x = 0; x < outW; x++) {
      const sx = Math.max(0, Math.min(w - 1, ((x + 0.5) * w) / outW - 0.5));
      const x0 = Math.floor(sx);
      const x1 = Math.min(w - 1, x0 + 1);
      const fx = sx - x0;
      const top = src[y0 * w + x0] * (1 - fx) + src[y0 * w + x1] * fx;
      const bottom = src[y1 * w + x0] * (1 - fx) + src[y1 * w + x1] * fx;
      out[y * outW + x] = (top * (1 - fy) + bottom * fy) * gain;
    }
  }
  return out;
}

/**
 * analysePair for large pictures: the motion is judged on a smaller copy,
 * which is several times faster and just as good, and used at full size.
 */
export function analysePairFast(a: RgbaPlane, b: RgbaPlane, motionSide = 400): PairMotion {
  const { width, height } = a;
  const long = Math.max(width, height);
  if (long <= motionSide * 1.25) return analysePair(a, b);
  const w = Math.max(2, Math.round((width * motionSide) / long));
  const h = Math.max(2, Math.round((height * motionSide) / long));
  const small = analysePair(resizeRgbaCover(a, w, h), resizeRgbaCover(b, w, h));
  if (!small.usedFlow) return { ...small, forward: zeroField(width, height), backward: zeroField(width, height), confidence: new Float32Array(width * height) };
  const gx = width / w;
  const gy = height / h;
  const field = (f: FlowField): FlowField => ({ width, height, u: enlarge(f.u, w, h, width, height, gx), v: enlarge(f.v, w, h, width, height, gy) });
  const transform = { ...small.transform, tx: small.transform.tx * gx, ty: small.transform.ty * gy };
  return {
    ...small,
    transform,
    forward: field(small.forward),
    backward: field(small.backward),
    confidence: enlarge(small.confidence, w, h, width, height),
    aligned: fillInvalidFrom(warpRgbaBySimilarity(equalizeBrightness(a, b), transform, width, height), a),
  };
}

/** Analyse every consecutive pair of a sequence, in order. */
export function analyseMoments(images: RgbaPlane[], options: PairMotionOptions = {}): PairMotion[] {
  const motions: PairMotion[] = [];
  for (let i = 0; i + 1 < images.length; i++) {
    motions.push(analysePair(images[i], images[i + 1], options));
  }
  return motions;
}

/**
 * One in-between frame between two pictures at time t (0..1). Flow where it
 * is trusted, a plain cross-fade where it is not, and a full cross-fade for
 * pairs that were too different to flow at all.
 */
export function renderPairFrame(a: RgbaPlane, b: RgbaPlane, motion: PairMotion, t: number): RgbaPlane {
  if (!motion.usedFlow) {
    return crossFade(a, b, t);
  }
  // blendPair's backward flow was estimated in the aligned b frame, so it
  // must receive that aligned plane, not the raw unwarped b.
  return blendPair(a, motion.aligned ?? b, t, motion.forward, motion.backward, { conf: motion.confidence });
}

/** Plain cross-fade between two same-sized planes. */
export function crossFade(a: RgbaPlane, b: RgbaPlane, t: number): RgbaPlane {
  const data = new Float32Array(a.width * a.height * 4);
  for (let i = 0; i < data.length; i++) {
    data[i] = (1 - t) * a.data[i] + t * b.data[i];
  }
  return { width: a.width, height: a.height, data };
}

/**
 * Match one picture's brightness and contrast to another's, per channel, so
 * a film of shots does not flicker as exposure changes. The reference is
 * left alone; the target is scaled and shifted into its range and clamped.
 */
export function equalizeBrightness(ref: RgbaPlane, target: RgbaPlane): RgbaPlane {
  if (ref.width !== target.width || ref.height !== target.height) {
    throw new Error('moments pictures must all be the same size');
  }
  const data = Float32Array.from(target.data);
  const n = ref.width * ref.height;
  for (let c = 0; c < 3; c++) {
    let refSum = 0;
    let tgtSum = 0;
    for (let i = 0; i < n; i++) {
      refSum += ref.data[i * 4 + c];
      tgtSum += target.data[i * 4 + c];
    }
    const refMean = refSum / n;
    const tgtMean = tgtSum / n;
    let refVar = 0;
    let tgtVar = 0;
    for (let i = 0; i < n; i++) {
      const dr = ref.data[i * 4 + c] - refMean;
      const dt = target.data[i * 4 + c] - tgtMean;
      refVar += dr * dr;
      tgtVar += dt * dt;
    }
    const refStd = Math.sqrt(refVar / n);
    const tgtStd = Math.sqrt(tgtVar / n);
    if (tgtStd < 1e-6) continue;
    const wantStd = Math.min(refStd, 0.35);
    const scale = wantStd / tgtStd;
    const shift = refMean - tgtMean * scale;
    for (let i = 0; i < n; i++) {
      const o = i * 4 + c;
      const v = data[o] * scale + shift;
      data[o] = v < 0 ? 0 : v > 1 ? 1 : v;
    }
  }
  return { width: target.width, height: target.height, data };
}

/**
 * Even out brightness across a sequence: the first picture is the reference
 * and every other one is matched to it. Returns new planes; the input is
 * not modified.
 */
export function equalizeSequence(images: RgbaPlane[]): RgbaPlane[] {
  if (images.length === 0) return [];
  return images.map((img, i) => (i === 0 ? img : equalizeBrightness(images[0], img)));
}

/**
 * Where frame g of a timeline sits: which pair of pictures and how far into
 * the transition (0..1). Frame 0 is the first picture, the last frame the
 * last one, and every picture in between gets a frame of its own.
 */
export function timelineSlot(g: number, frameCount: number, pairCount: number): { pair: number; t: number } {
  const u = frameCount <= 1 ? 0 : g / (frameCount - 1);
  const pos = u * pairCount;
  let pair = Math.floor(pos);
  if (pair >= pairCount) pair = pairCount - 1;
  if (pair < 0) pair = 0;
  return { pair, t: pos - pair };
}

export interface RenderMomentsOptions {
  /** Total frames to render, at least 2. */
  frames: number;
  /** Passed to analysePair for every consecutive pair. */
  pair?: PairMotionOptions;
}

export interface RenderedMoments {
  /** Rendered frames, frameCount of them, first and last are real pictures. */
  frames: RgbaPlane[];
  /** One motion per consecutive pair, in order. */
  motions: PairMotion[];
}

/**
 * Render a whole moments timeline in one go. Brightness is evened out
 * across the sequence first. For frame-by-frame rendering (a worker feeding
 * a recorder) call equalizeSequence, analyseMoments, then timelineSlot and
 * renderPairFrame per frame instead.
 */
export function renderMomentsFrames(images: RgbaPlane[], options: RenderMomentsOptions): RenderedMoments {
  if (images.length < 2) {
    throw new Error('a moments film needs at least two pictures');
  }
  const frameCount = Math.max(2, Math.floor(options.frames));
  const eq = equalizeSequence(images);
  const motions = analyseMoments(eq, options.pair);
  const pairCount = motions.length;
  const frames: RgbaPlane[] = [];
  for (let g = 0; g < frameCount; g++) {
    const { pair, t } = timelineSlot(g, frameCount, pairCount);
    const a = eq[pair];
    const b = eq[pair + 1];
    if (t <= 0) {
      frames.push(a);
    } else if (t >= 1) {
      frames.push(b);
    } else {
      frames.push(renderPairFrame(a, b, motions[pair], t));
    }
  }
  return { frames, motions };
}
