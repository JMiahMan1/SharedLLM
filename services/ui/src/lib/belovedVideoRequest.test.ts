import { describe, expect, it } from 'vitest';
import {
  VIDEO_PIXEL_FRAME_BUDGET,
  imageAspectFromDataUrl,
  prepareVideoRequest,
  safeVideoSize,
  snapVideoFrames,
  type BelovedVideoRequestPayload,
} from './belovedVideoRequest';

function pngDataUrl(width: number, height: number): string {
  const bytes = new Uint8Array(24);
  bytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
  const view = new DataView(bytes.buffer);
  view.setUint32(16, width, false);
  view.setUint32(20, height, false);
  let binary = '';
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  return `data:image/png;base64,${btoa(binary)}`;
}

const PORTRAIT = pngDataUrl(1080, 1301);
const FACES = [[PORTRAIT], [PORTRAIT]];

function base(overrides: Partial<BelovedVideoRequestPayload> = {}): BelovedVideoRequestPayload {
  return {
    mode: 'reference',
    prompt: 'A quiet dance by the window',
    start_image: PORTRAIT,
    face_profiles: FACES,
    finish: 'smooth',
    output_format: 'video',
    duration_seconds: 1,
    ephemeral: true,
    ...overrides,
  };
}

describe('beloved video request preflight', () => {
  it('derives safe frame counts and dimensions for every clip length', () => {
    expect(snapVideoFrames(1)).toBe(25);
    expect(snapVideoFrames(5)).toBe(121);
    expect(snapVideoFrames(10)).toBe(241);
    expect(imageAspectFromDataUrl(PORTRAIT)).toBeCloseTo(1080 / 1301, 5);
  });

  it('fills a safe size so a 10 second portrait clip never exceeds the GPU budget', () => {
    const result = prepareVideoRequest(base({ duration_seconds: 10 }));
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.payload.frames).toBe(241);
    const [width, height] = result.payload.size!.split('x').map(Number);
    expect(width % 8).toBe(0);
    expect(height % 8).toBe(0);
    expect(width * height * 241).toBeLessThanOrEqual(VIDEO_PIXEL_FRAME_BUDGET);
    expect(width).toBeLessThan(height); // keeps the portrait photo's shape
  });

  it('keeps a landscape clip landscape at 5 seconds', () => {
    const landscape = pngDataUrl(1536, 1024);
    const result = prepareVideoRequest(base({
      start_image: landscape,
      face_profiles: [[landscape], [PORTRAIT]],
      duration_seconds: 5,
    }));
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const [width, height] = result.payload.size!.split('x').map(Number);
    expect(width).toBeGreaterThan(height);
    expect(result.payload.frames).toBe(121);
    expect(width * height * 121).toBeLessThanOrEqual(VIDEO_PIXEL_FRAME_BUDGET);
  });

  it('returns specific messages instead of sending invalid settings', () => {
    expect(prepareVideoRequest(base({ prompt: '   ' }))).toMatchObject({ ok: false, message: expect.stringContaining('few words') });
    expect(prepareVideoRequest(base({ face_profiles: [[PORTRAIT]] }))).toMatchObject({ ok: false, message: expect.stringContaining('face profiles') });
    expect(prepareVideoRequest(base({ ref_images: [PORTRAIT] }))).toMatchObject({ ok: false, message: expect.stringContaining('not both') });
    expect(prepareVideoRequest(base({ mode: 'keyframes', start_image: PORTRAIT }))).toMatchObject({ ok: false, message: expect.stringContaining('Start-from-photo') });
    expect(prepareVideoRequest(base({ mode: 'keyframes', start_image: undefined, keyframes: [PORTRAIT] }))).toMatchObject({ ok: false, message: expect.stringContaining('at least two') });
    expect(prepareVideoRequest(base({ output_format: 'gif', with_audio: true }))).toMatchObject({ ok: false, message: expect.stringContaining('Audio') });
    expect(prepareVideoRequest(base({ lora: ['a', 'b', 'c', 'd'] }))).toMatchObject({ ok: false, message: expect.stringContaining('up to 3') });
    expect(prepareVideoRequest(base({ size: '576x704', frames: 241 }))).toMatchObject({ ok: false, message: expect.stringContaining('too long') });
    expect(prepareVideoRequest(base({ duration_seconds: 30 }))).toMatchObject({ ok: false, message: expect.stringContaining('between 1 and 10') });
  });

  it('drops an audio prompt when audio is off and allows a small 10 second clip', () => {
    const silent = prepareVideoRequest(base({ audio_prompt: 'soft music', with_audio: false }));
    expect(silent.ok).toBe(true);
    if (silent.ok) expect(silent.payload.audio_prompt).toBeUndefined();

    const long = prepareVideoRequest(base({ duration_seconds: 10, frames: 241, size: '400x488' }));
    expect(long.ok).toBe(true);
    if (long.ok) expect(long.payload.size).toBe('400x488');
    expect(safeVideoSize(1080 / 1301, 241)).toBe('400x488');
  });
});
