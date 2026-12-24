import { describe, expect, it } from 'vitest';
import { dateLabel, wrapLines } from './caption';
import { frameMoments, outputDimensions, passesFor, phaseAt, prepareLivingPicture } from './film';
import { makeRgbaTexture, meanAbsError } from './testing';
import type { LivingPictureOptions } from './types';

const options: LivingPictureOptions = { style: 'moments', duration: 6, speed: 1, loop: 'back-and-forth', shape: 'as-taken' };

describe('the pace of a film', () => {
  it('repeats the movement in a longer film instead of slowing it down', () => {
    expect(passesFor({ ...options, duration: 30 }, 2)).toBeGreaterThan(passesFor(options, 2));
    expect(passesFor({ ...options, speed: 2 }, 2)).toBeGreaterThan(passesFor(options, 2));
    expect(passesFor({ ...options, style: 'memory', duration: 30 }, 5)).toBe(1);
  });

  it('ends back-and-forth where it began, without a jump between passes', () => {
    expect(phaseAt(0, options, 2)).toBeCloseTo(0);
    expect(phaseAt(1, options, 2)).toBeCloseTo(0);
    let last = 0;
    for (let i = 1; i <= 600; i++) {
      const now = phaseAt(i / 600, options, 2);
      expect(Math.abs(now - last)).toBeLessThan(0.05);
      last = now;
    }
  });

  it('draws the way back and every repeat only once', () => {
    const long = frameMoments(720, { ...options, duration: 30 }, 2);
    expect(long).toHaveLength(720);
    expect(new Set(long).size).toBeLessThan(80);
    expect(frameMoments(48, { ...options, style: 'memory', loop: 'round' }, 3).at(-1)).toBe(1);
  });

  it('runs forward when it starts again', () => {
    const round = { ...options, style: 'memory' as const, loop: 'round' as const };
    expect(phaseAt(0.25, round, 4)).toBeCloseTo(0.25);
    expect(phaseAt(1, round, 4)).toBe(1);
  });
});

describe('the shape and the caption', () => {
  it('gives every shape an even size within the limit', () => {
    expect(outputDimensions(4000, 3000, 'as-taken', 960)).toEqual({ width: 960, height: 720 });
    expect(outputDimensions(4000, 3000, 'tall', 960)).toEqual({ width: 720, height: 960 });
    expect(outputDimensions(3000, 4000, 'square', 540)).toEqual({ width: 540, height: 540 });
  });

  it('wraps words and breaks one that is longer than a line', () => {
    const fits = (line: string) => line.length <= 8;
    expect(wrapLines('our day at the lake', fits)).toEqual(['our day', 'at the', 'lake']);
    expect(wrapLines('Donaudampfschiff', fits)).toEqual(['Donaudam', 'pfschiff']);
  });

  it('writes a date the way people do and leaves other text alone', () => {
    expect(dateLabel('2026-12-24')).toMatch(/2026/);
    expect(dateLabel('2026-12-24')).not.toBe('2026-12-24');
    expect(dateLabel('Summer')).toBe('Summer');
    expect(dateLabel(undefined)).toBe('');
  });
});

describe('the pictures in a film', () => {
  it('keep their own light in a memory film', () => {
    const day = makeRgbaTexture(48, 32, 2);
    const night = { ...day, data: day.data.map((value, i) => (i % 4 === 3 ? 1 : value * 0.2)) };
    const film = prepareLivingPicture([day, night], { ...options, style: 'memory' }, 48, 32);
    expect(film.images[1].data).toEqual(night.data);
  });

  it('do not jump from one shot to the next in moments', () => {
    const scene = makeRgbaTexture(120, 90, 4);
    const shot = (dx: number) => {
      const data = new Float32Array(96 * 72 * 4);
      for (let y = 0; y < 72; y++) data.set(scene.data.subarray(((y + 8) * 120 + 8 + dx) * 4, ((y + 8) * 120 + 104 + dx) * 4), y * 96 * 4);
      return { width: 96, height: 72, data };
    };
    const film = prepareLivingPicture([shot(0), shot(3), shot(6)], options, 96, 72);
    const before = film.renderAt(0.499);
    const after = film.renderAt(0.501);
    expect(meanAbsError(before, after, 4)).toBeLessThan(0.02);
  });
});
