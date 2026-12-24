/**
 * Core types for living pictures.
 * Pure math, no React, no browser APIs (except OffscreenCanvas where noted).
 */

export interface Point {
  x: number;
  y: number;
}

export interface Transform {
  /** Translation in pixels. */
  tx: number;
  ty: number;
  /** Rotation in radians. */
  rotation: number;
  /** Scale factor. */
  scale: number;
}

export interface ImageDataGray {
  width: number;
  height: number;
  data: Float32Array; // Normalized 0-1 grayscale
}

export interface FlowField {
  width: number;
  height: number;
  u: Float32Array; // Horizontal displacement
  v: Float32Array; // Vertical displacement
}

export type LivingPictureStyle = 'moments' | 'memory' | 'depth';
export type LivingPictureLoop = 'back-and-forth' | 'round';
export type LivingPictureShape = 'as-taken' | 'square' | 'tall' | 'wide';

/**
 * One options type shared by the maths, the saver and the editor.
 * Durations are seconds; speed is a multiplier (0.5 to 2).
 */
export interface LivingPictureOptions {
  /** Style to use. */
  style: LivingPictureStyle;
  /** Length in seconds (2 to 30). */
  duration: number;
  /** Playback speed multiplier (0.5 to 2). */
  speed: number;
  /** Loop mode: round repeats forward, back-and-forth reverses on each pass. */
  loop: LivingPictureLoop;
  /** Aspect ratio mode. */
  shape: LivingPictureShape;
  /** Optional text overlay. */
  text?: string;
  /** Optional date label (YYYY-MM-DD or free text). */
  date?: string;
}
