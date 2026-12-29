import { describe, expect, it } from 'vitest';
import type { CollageOverlay } from './types';
import {
  OVERLAY_MARGIN,
  OVERLAY_ROTATION_RANGE,
  OVERLAY_SCALE_RANGE,
  bringOverlayForward,
  clampOverlayPosition,
  overlayAtPoint,
  sendOverlayBack,
  withOverlayMoved,
  withOverlayUpdated,
} from './overlays';

function overlay(overrides: Partial<CollageOverlay> = {}): CollageOverlay {
  return { id: 'a', type: 'text', x: 0.5, y: 0.5, scale: 1, rotation: 0, content: 'Hello', ...overrides };
}

describe('clampOverlayPosition', () => {
  it('keeps positions on the canvas and inside the margin', () => {
    expect(clampOverlayPosition(0.5, 0.5)).toEqual({ x: 0.5, y: 0.5 });
    expect(clampOverlayPosition(-2, 2)).toEqual({ x: OVERLAY_MARGIN, y: 1 - OVERLAY_MARGIN });
  });

  it('keeps a position that is already within the margin', () => {
    expect(clampOverlayPosition(OVERLAY_MARGIN, 1 - OVERLAY_MARGIN)).toEqual({ x: OVERLAY_MARGIN, y: 1 - OVERLAY_MARGIN });
  });
});

describe('overlayAtPoint', () => {
  it('finds the overlay under the point', () => {
    const overlays = [overlay({ id: 'a', x: 0.3, y: 0.3 }), overlay({ id: 'b', x: 0.7, y: 0.7 })];
    expect(overlayAtPoint(overlays, 0.32, 0.28)?.id).toBe('a');
    expect(overlayAtPoint(overlays, 0.7, 0.7)?.id).toBe('b');
  });

  it('returns null when nothing is under the point', () => {
    expect(overlayAtPoint([overlay({ x: 0.3, y: 0.3 })], 0.9, 0.1)).toBeNull();
    expect(overlayAtPoint([], 0.5, 0.5)).toBeNull();
  });

  it('prefers the topmost overlay and grows the hit area with scale', () => {
    const overlays = [overlay({ id: 'back', x: 0.5, y: 0.5 }), overlay({ id: 'front', x: 0.5, y: 0.5 })];
    expect(overlayAtPoint(overlays, 0.5, 0.5)?.id).toBe('front');
    const small = [overlay({ id: 'small', x: 0.3, y: 0.5, scale: 0.4 })];
    const big = [overlay({ id: 'big', x: 0.3, y: 0.5, scale: 3 })];
    expect(overlayAtPoint(small, 0.42, 0.5)).toBeNull();
    expect(overlayAtPoint(big, 0.42, 0.5)?.id).toBe('big');
  });
});

describe('withOverlayMoved', () => {
  it('moves only the named overlay and clamps it on the canvas', () => {
    const overlays = [overlay({ id: 'a', x: 0.5, y: 0.5 }), overlay({ id: 'b', x: 0.2, y: 0.2 })];
    const moved = withOverlayMoved(overlays, 'a', 0.1, 0.1);
    expect(moved[0]).toMatchObject({ id: 'a', x: 0.6, y: 0.6 });
    expect(moved[1]).toMatchObject({ id: 'b', x: 0.2, y: 0.2 });
    const clamped = withOverlayMoved(overlays, 'a', -1, -1);
    expect(clamped[0]).toMatchObject({ x: OVERLAY_MARGIN, y: OVERLAY_MARGIN });
  });
});

describe('withOverlayUpdated', () => {
  it('changes text, colour, scale and rotation', () => {
    const updated = withOverlayUpdated([overlay({ id: 'a' })], 'a', { content: 'New', colour: '#f43f5e', scale: 2, rotation: 15 });
    expect(updated[0]).toMatchObject({ id: 'a', content: 'New', colour: '#f43f5e', scale: 2, rotation: 15 });
  });

  it('keeps the overlay on the canvas', () => {
    const updated = withOverlayUpdated([overlay({ id: 'a', x: 0.5, y: 0.5 })], 'a', { x: 3, y: -3 });
    expect(updated[0]).toMatchObject({ x: 1 - OVERLAY_MARGIN, y: OVERLAY_MARGIN });
  });

  it('leaves other overlays alone', () => {
    const overlays = [overlay({ id: 'a' }), overlay({ id: 'b', content: 'Other' })];
    const updated = withOverlayUpdated(overlays, 'a', { content: 'New' });
    expect(updated[1]).toMatchObject({ id: 'b', content: 'Other' });
  });
});

describe('layer order', () => {
  it('brings an overlay forward and sends it back', () => {
    const overlays = [overlay({ id: 'a' }), overlay({ id: 'b' }), overlay({ id: 'c' })];
    expect(bringOverlayForward(overlays, 'a').map((o) => o.id)).toEqual(['b', 'a', 'c']);
    expect(sendOverlayBack(overlays, 'c').map((o) => o.id)).toEqual(['a', 'c', 'b']);
  });

  it('does nothing at the edges', () => {
    const overlays = [overlay({ id: 'a' }), overlay({ id: 'b' })];
    expect(bringOverlayForward(overlays, 'b')).toBe(overlays);
    expect(sendOverlayBack(overlays, 'a')).toBe(overlays);
    expect(bringOverlayForward(overlays, 'missing')).toBe(overlays);
  });
});

describe('ranges', () => {
  it('offers a scale and rotation range people can actually use', () => {
    expect(OVERLAY_SCALE_RANGE).toEqual({ min: 0.4, max: 3 });
    expect(OVERLAY_ROTATION_RANGE).toEqual({ min: -45, max: 45 });
  });
});