/**
 * Geometry helpers for collage text and sticker overlays.
 * Overlay positions are fractions of the canvas (0..1) so they survive
 * the jump from the live preview to the finished saved picture.
 */
import type { CollageOverlay } from './types';

/** How far in people may scale an overlay. */
export const OVERLAY_SCALE_RANGE = { min: 0.4, max: 3 } as const;

/** How far in people may turn an overlay, in degrees. */
export const OVERLAY_ROTATION_RANGE = { min: -45, max: 45 } as const;

/** How close an overlay may sit to the canvas edge, as a fraction of the canvas. */
export const OVERLAY_MARGIN = 0.06;

/** The size a hit test gives an overlay before scaling, as a fraction of the canvas. */
const HIT_RADIUS = 0.06;

/** Built-in stickers, drawn with the device's own emoji font; nothing is fetched. */
export const COLLAGE_STICKERS: readonly string[] = ['⭐', '❤️', '🌸', '✨', '🌿', '☕', '🎉', '🏡'] as const;

/** Text colours the editor offers, chosen to read against any border colour. */
export const TEXT_COLOURS: ReadonlyArray<readonly [string, string]> = [
  ['#ffffff', 'White'],
  ['#0f172a', 'Deep blue'],
  ['#f43f5e', 'Rose'],
  ['#f59e0b', 'Amber'],
  ['#10b981', 'Green'],
] as const;

/** Keep a position on the canvas: an overlay may not sit in the outer margin. */
export function clampOverlayPosition(x: number, y: number): { x: number; y: number } {
  return {
    x: Math.min(1 - OVERLAY_MARGIN, Math.max(OVERLAY_MARGIN, x)),
    y: Math.min(1 - OVERLAY_MARGIN, Math.max(OVERLAY_MARGIN, y)),
  };
}

/**
 * The topmost overlay under a point given as canvas fractions, or null.
 * Overlays are drawn in array order, so a later overlay is on top and wins.
 */
export function overlayAtPoint(overlays: CollageOverlay[], x: number, y: number): CollageOverlay | null {
  for (let i = overlays.length - 1; i >= 0; i--) {
    const overlay = overlays[i];
    const radius = HIT_RADIUS * overlay.scale;
    if (Math.abs(overlay.x - x) <= radius && Math.abs(overlay.y - y) <= radius) return overlay;
  }
  return null;
}

/** Change one overlay by part of the canvas, keeping it within the margin. */
export function withOverlayMoved(overlays: CollageOverlay[], id: string, dx: number, dy: number): CollageOverlay[] {
  return overlays.map((overlay) => {
    if (overlay.id !== id) return overlay;
    return { ...overlay, ...clampOverlayPosition(overlay.x + dx, overlay.y + dy) };
  });
}

/** Change one overlay (text, colour, scale, rotation), keeping its position on the canvas. */
export function withOverlayUpdated(overlays: CollageOverlay[], id: string, patch: Partial<CollageOverlay>): CollageOverlay[] {
  return overlays.map((overlay) => {
    if (overlay.id !== id) return overlay;
    const next = { ...overlay, ...patch };
    return { ...next, ...clampOverlayPosition(next.x, next.y) };
  });
}

/** Move one overlay one step closer to the front (later in the list draws on top). */
export function bringOverlayForward(overlays: CollageOverlay[], id: string): CollageOverlay[] {
  const index = overlays.findIndex((overlay) => overlay.id === id);
  if (index < 0 || index === overlays.length - 1) return overlays;
  const copy = overlays.slice();
  [copy[index], copy[index + 1]] = [copy[index + 1], copy[index]];
  return copy;
}

/** Move one overlay one step further from the front. */
export function sendOverlayBack(overlays: CollageOverlay[], id: string): CollageOverlay[] {
  const index = overlays.findIndex((overlay) => overlay.id === id);
  if (index <= 0) return overlays;
  const copy = overlays.slice();
  [copy[index], copy[index - 1]] = [copy[index - 1], copy[index]];
  return copy;
}