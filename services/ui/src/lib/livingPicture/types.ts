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

export interface LivingPictureOptions {
  /** Output width (max 1080). */
  width: number;
  /** Output height (max 1080). */
  height: number;
  /** Duration in seconds (2-30). */
  duration: number;
  /** Frames per second. */
  fps: number;
  /** Loop mode. */
  loop: 'pingpong' | 'loop';
  /** Speed multiplier. */
  speed: number;
  /** Aspect ratio mode. */
  shape: 'original' | 'square' | 'tall' | 'wide';
  /** Optional text overlay. */
  text?: string;
  /** Optional date overlay. */
  date?: number; // Unix timestamp
  /** Style to use. */
  style: 'moments' | 'memory' | 'depth';
}

export interface SourceImage {
  /** Image bitmap or OffscreenCanvas. */
  bitmap: ImageBitmap | OffscreenCanvas;
  /** When the photo was taken (Unix seconds). */
  takenAt: number;
  /** Original width. */
  width: number;
  /** Original height. */
  height: number;
}

export interface AlignedImage {
  bitmap: ImageBitmap | OffscreenCanvas;
  transform: Transform;
  /** Quality of alignment (0-1, lower is better). */
  alignmentError: number;
}

export interface StyleCapabilities {
  /** Whether moments style can work (images are similar enough). */
  moments: boolean;
  /** Whether depth style can work (images have parallax). */
  depth: boolean;
  /** Why moments might not work. */
  momentsReason?: string;
}