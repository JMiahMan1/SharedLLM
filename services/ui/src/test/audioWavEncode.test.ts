import { describe, expect, it } from 'vitest';
import { encodePcm16Wav } from '../lib/audioWav';

const bytesOf = async (blob: Blob) => new Uint8Array(await blob.arrayBuffer());

describe('encodePcm16Wav', () => {
  it('writes the 16 kHz mono 16-bit PCM header', async () => {
    const data = await bytesOf(encodePcm16Wav(new Float32Array([0, 0.5, -0.5])));
    const text = (start: number, length: number) => String.fromCharCode(...data.slice(start, start + length));
    const view = new DataView(data.buffer);
    expect(text(0, 4)).toBe('RIFF');
    expect(text(8, 4)).toBe('WAVE');
    expect(text(12, 4)).toBe('fmt ');
    expect(view.getUint16(20, true)).toBe(1);
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(16000);
    expect(view.getUint32(28, true)).toBe(32000);
    expect(view.getUint16(32, true)).toBe(2);
    expect(view.getUint16(34, true)).toBe(16);
    expect(text(36, 4)).toBe('data');
    expect(view.getUint32(40, true)).toBe(6);
    expect(data.length).toBe(44 + 6);
  });

  it('clamps samples to the signed 16-bit range', async () => {
    const data = await bytesOf(encodePcm16Wav(new Float32Array([2, -2])));
    const view = new DataView(data.buffer);
    expect(view.getInt16(44, true)).toBe(32767);
    expect(view.getInt16(46, true)).toBe(-32768);
  });
});
