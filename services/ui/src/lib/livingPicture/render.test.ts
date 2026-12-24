import { describe, expect, it } from 'vitest';
import { invertTransform } from './image';
import { analysePair, renderPairFrame } from './render';
import { fillInvalidFrom, warpRgbaBySimilarity } from './image';
import { makeRgbaTexture, meanAbsError } from './testing';

describe('analysePair alignment', () => {
  it('warps b into a frame before flow and blending, recovering a turn and zoom', () => {
    const ref = makeRgbaTexture(96, 96, 17);
    const known = { tx: 4, ty: -3, rotation: 0.08, scale: 1.08 };
    const moved = fillInvalidFrom(warpRgbaBySimilarity(ref, known, 96, 96), ref);

    const motion = analysePair(ref, moved);
    expect(motion.usedFlow).toBe(true);
    expect(motion.aligned).toBeDefined();

    const expected = invertTransform(known);
    expect(Math.abs(motion.transform.tx - expected.tx)).toBeLessThan(2);
    expect(Math.abs(motion.transform.ty - expected.ty)).toBeLessThan(2);
    expect(Math.abs(motion.transform.rotation - expected.rotation)).toBeLessThan(0.05);
    expect(Math.abs(motion.transform.scale - expected.scale)).toBeLessThan(0.06);

    const alignedError = meanAbsError(motion.aligned!, ref, 12);
    const rawError = meanAbsError(moved, ref, 12);
    expect(alignedError).toBeLessThan(rawError * 0.5);

    const mid = renderPairFrame(ref, moved, motion, 0.5);
    const fade = new Float32Array(ref.data.length);
    for (let i = 0; i < fade.length; i++) fade[i] = (ref.data[i] + moved.data[i]) / 2;
    expect(meanAbsError(mid, ref, 12)).toBeLessThan(meanAbsError({ ...ref, data: fade }, ref, 12) * 0.5);
  });
});
