import { describe, expect, it, vi } from 'vitest';
import { drawCollage, type CollagePicture } from './render';
import type { CollageLayout, CollageOverlay } from './types';
import { CENTRED_CROP, DEFAULT_LOOK } from './types';

function fakeContext() {
  const calls: string[] = [];
  const track = (name: string) => (...args: unknown[]) => {
    calls.push(name);
    return args;
  };
  const ctx = {
    calls,
    save: vi.fn(track('save')),
    restore: vi.fn(track('restore')),
    fillRect: vi.fn(track('fillRect')),
    beginPath: vi.fn(track('beginPath')),
    moveTo: vi.fn(),
    arcTo: vi.fn(),
    closePath: vi.fn(),
    clip: vi.fn(track('clip')),
    drawImage: vi.fn(track('drawImage')),
    translate: vi.fn(track('translate')),
    rotate: vi.fn(track('rotate')),
    scale: vi.fn(track('scale')),
    fillText: vi.fn(track('fillText')),
    fillStyle: '',
    font: '',
    textAlign: '',
    textBaseline: '',
  };
  return ctx as unknown as CanvasRenderingContext2D & { calls: string[]; fillStyle: string; font: string; textAlign: string; textBaseline: string };
}

const LAYOUT: CollageLayout = {
  count: 2,
  width: 720,
  height: 720,
  cells: [
    { index: 0, x: 0, y: 0, width: 360, height: 720, sourceIndex: 0 },
    { index: 1, x: 360, y: 0, width: 360, height: 720, sourceIndex: 1 },
  ],
};

const PICTURES: CollagePicture[] = [
  { image: {} as CanvasImageSource, width: 100, height: 100 },
  { image: {} as CanvasImageSource, width: 100, height: 100 },
];

const CROPS = [CENTRED_CROP, CENTRED_CROP];

function textOverlay(overrides: Partial<CollageOverlay> = {}): CollageOverlay {
  return { id: 't', type: 'text', x: 0.25, y: 0.5, scale: 1, rotation: 0, content: 'Hello', colour: '#f43f5e', ...overrides };
}

describe('drawCollage overlays', () => {
  it('draws the pictures and no text when there are no overlays', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK);
    expect(ctx.drawImage).toHaveBeenCalledTimes(2);
    expect(ctx.fillText).not.toHaveBeenCalled();
  });

  it('draws text overlays at their place on the canvas, above the pictures', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay()]);
    // The overlay is placed at 25% across, half way down the preview.
    expect(ctx.translate).toHaveBeenCalledWith(720 * 0.25, 720 * 0.5);
    expect(ctx.scale).toHaveBeenCalledWith(1, 1);
    expect(ctx.fillText).toHaveBeenCalledWith('Hello', 0, 0);
    expect(ctx.fillStyle).toBe('#f43f5e');
    expect(ctx.textAlign).toBe('center');
    expect(ctx.textBaseline).toBe('middle');
    // Overlays are drawn after the pictures.
    const pictures = ctx.calls.lastIndexOf('drawImage');
    const text = ctx.calls.lastIndexOf('fillText');
    expect(text).toBeGreaterThan(pictures);
  });

  it('falls back to a deep colour when a text overlay has no colour', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay({ colour: undefined })]);
    expect(ctx.fillStyle).toBe('#0f172a');
  });

  it('draws stickers with their own, larger, font', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay({ type: 'sticker', content: '⭐' })]);
    expect(ctx.fillText).toHaveBeenCalledWith('⭐', 0, 0);
  });

  it('scales the text with the finished picture size, not the screen', () => {
    const preview = fakeContext();
    drawCollage(preview, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay()]);
    const saved = fakeContext();
    const big: CollageLayout = { ...LAYOUT, width: 1440, height: 1440 };
    drawCollage(saved, big, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay()]);
    // Both use the same fraction of the canvas width: 43 px at 720, 86 px at 1440.
    expect(preview.font).toContain('43px');
    expect(saved.font).toContain('86px');
  });

  it('turns and scales the overlay by its own numbers', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay({ rotation: 30, scale: 2 })]);
    expect(ctx.rotate).toHaveBeenCalledWith((30 * Math.PI) / 180);
    expect(ctx.scale).toHaveBeenCalledWith(2, 2);
  });

  it('draws overlays in order, so the last one is on top', () => {
    const ctx = fakeContext();
    drawCollage(ctx, LAYOUT, PICTURES, CROPS, DEFAULT_LOOK, [textOverlay({ content: 'first' }), textOverlay({ id: 's', content: 'second' })]);
    const texts = (ctx.fillText as unknown as { mock: { calls: unknown[][] } }).mock.calls.map((call) => call[0]);
    expect(texts).toEqual(['first', 'second']);
  });
});