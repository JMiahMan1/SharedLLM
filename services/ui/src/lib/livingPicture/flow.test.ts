import { describe, expect, it } from 'vitest';
import { blendPair, flowConfidence, opticalFlow, warpByField } from './flow';
import { makeGrayTexture, makeRgbaTexture, meanAbsError, rgbaToGray, shiftGray, shiftRgba } from './testing';

describe('warpByField', () => {
  it('is the identity at t = 0 with a zero field', () => {
    const plane = makeRgbaTexture(64, 48, 2);
    const u = new Float32Array(64 * 48);
    const v = new Float32Array(64 * 48);
    const out = warpByField(plane, u, v, 0);
    let maxDiff = 0;
    for (let i = 0; i < plane.data.length; i++) {
      maxDiff = Math.max(maxDiff, Math.abs(out.data[i] - plane.data[i]));
    }
    expect(maxDiff).toBeLessThan(1e-6);
  });
});

describe('opticalFlow', () => {
  it('finds a known constant shift within one pixel', () => {
    // A small shift, the size the flow sees after global alignment has
    // taken the big camera move out. Large moves are aligned first with
    // phase correlation, which is exact at any distance.
    const a = makeGrayTexture(96, 96, 21);
    const b = shiftGray(a, 3, 2);
    const flow = opticalFlow(a, b);

    // Interior pixels should carry the shift; edges are allowed to disagree.
    let sumU = 0;
    let sumV = 0;
    let count = 0;
    for (let y = 12; y < 84; y++) {
      for (let x = 12; x < 84; x++) {
        const i = y * 96 + x;
        sumU += flow.u[i];
        sumV += flow.v[i];
        count++;
      }
    }
    expect(Math.abs(sumU / count - 3)).toBeLessThan(1);
    expect(Math.abs(sumV / count - 2)).toBeLessThan(1);
  });
});

describe('blendPair', () => {
  it('makes an in-between frame closer to the truth than a plain fade', () => {
    // A small shift, the size residual flow sees after global alignment.
    const aPlane = makeRgbaTexture(96, 96, 31);
    const bPlane = shiftRgba(aPlane, 3, 2);
    const truth = shiftRgba(aPlane, 1.5, 1);
    const a = { width: aPlane.width, height: aPlane.height, data: aPlane.data };
    const b = { width: bPlane.width, height: bPlane.height, data: bPlane.data };

    const forward = opticalFlow(rgbaToGray(a), rgbaToGray(b), { alpha: 1 });
    const backward = opticalFlow(rgbaToGray(b), rgbaToGray(a), { alpha: 1 });
    const conf = flowConfidence(a, b, forward, backward);
    const frame = blendPair(a, b, 0.5, forward, backward, { conf: conf.conf });

    const fade = { width: 96, height: 96, data: new Float32Array(96 * 96 * 4) };
    for (let i = 0; i < a.data.length; i += 4) {
      for (let c = 0; c < 3; c++) {
        fade.data[i + c] = 0.5 * a.data[i + c] + 0.5 * b.data[i + c];
      }
      fade.data[i + 3] = 1;
    }

    const errFrame = meanAbsError(frame, truth, 12);
    const errFade = meanAbsError(fade, truth, 12);
    expect(errFrame).toBeLessThan(errFade * 0.75);
    expect(errFrame).toBeLessThan(0.09);
  });

  it('fades instead of smearing where the flow cannot be trusted', () => {
    const a = makeRgbaTexture(64, 64, 41);
    const b = makeRgbaTexture(64, 64, 99); // Unrelated picture.
    const aPlane = { width: 64, height: 64, data: a.data };
    const bPlane = { width: 64, height: 64, data: b.data };
    const forward = opticalFlow(rgbaToGray(aPlane), rgbaToGray(bPlane), { alpha: 1 });
    const backward = opticalFlow(rgbaToGray(bPlane), rgbaToGray(aPlane), { alpha:1 });
    const conf = flowConfidence(aPlane, bPlane, forward, backward);
    expect(conf.untrusted > 0.4 || conf.meanError > 0.08).toBe(true);

    const frame = blendPair(aPlane, bPlane, 0.5, forward, backward, { conf: conf.conf });
    // With low confidence the middle frame stays close to the cross-fade.
    const cross = { width: 64, height: 64, data: new Float32Array(64 * 64 * 4) };
    for (let i = 0; i < a.data.length; i += 4) {
      for (let c = 0; c < 3; c++) cross.data[i + c] = 0.5 * a.data[i + c] + 0.5 * b.data[i + c];
      cross.data[i + 3] = 1;
    }
    expect(meanAbsError(frame, cross, 4)).toBeLessThan(0.06);
  });
});
