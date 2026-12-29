import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearAllVideoSessions,
  clearVideoSession,
  getBelovedTabSpot,
  getVideoSession,
  hasOpenVideoSession,
  isGallerySpotOpen,
  moveVideoPhoto,
  openVideoSession,
  removeVideoPhoto,
  setBelovedTabSpot,
  setGallerySpotOpen,
  startVideoGeneration,
  stopVideoGeneration,
  updateVideoSession,
} from './belovedVideoSession';
import { lockAll } from './privateChatSession';

const createVideoJob = vi.hoisted(() => vi.fn());
const readClip = vi.hoisted(() => vi.fn());

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      createVideoJob,
    },
  };
});
vi.mock('./privateVideoMedia', () => ({ readClip }));
vi.mock('./privateChatCrypto', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    fromBase64: (text: string) => new TextEncoder().encode(text),
  };
});

describe('belovedVideoSession', () => {
  beforeEach(() => {
    clearAllVideoSessions();
    createVideoJob.mockReset();
    readClip.mockReset().mockResolvedValue({ duration: 4, width: 768, height: 512, poster: new Uint8Array([1, 2]) });
  });

  afterEach(() => {
    clearAllVideoSessions();
  });

  it('tracks open studio state, photo order, removals, and form choices per chat token', () => {
    openVideoSession('chatA', [
      { id: 0, blob: 'b0', mime: 'image/jpeg', name: 'Lake' },
      { id: 1, blob: 'b1', mime: 'image/jpeg', name: 'Hill' },
      { id: 2, blob: 'b2', mime: 'image/jpeg', name: 'Field' },
    ]);
    expect(hasOpenVideoSession('chatA')).toBe(true);
    expect(hasOpenVideoSession('chatB')).toBe(false);

    updateVideoSession('chatA', { mode: 'keyframes', prompt: 'Day to night', duration: 3, withAudio: true, audioPrompt: 'Soft rain' });
    moveVideoPhoto('chatA', 0, 2);
    expect(getVideoSession('chatA')?.sequence).toEqual([1, 2, 0]);

    removeVideoPhoto('chatA', 1);
    expect(getVideoSession('chatA')?.photoRefs.map((r) => r.blob)).toEqual(['b0', 'b2']);
    expect(getVideoSession('chatA')?.sequence).toEqual([2, 0]);
    expect(getVideoSession('chatA')?.mode).toBe('keyframes');

    // Dropping below 2 photos switches keyframes back to reference.
    removeVideoPhoto('chatA', 2);
    expect(getVideoSession('chatA')?.mode).toBe('reference');
    expect(getVideoSession('chatA')?.photoRefs.map((r) => r.blob)).toEqual(['b0']);
  });

  it('keeps an in-flight generation alive until finished and stores the finished clip', async () => {
    let resolveJob!: (value: unknown) => void;
    createVideoJob.mockImplementation(() => new Promise((resolve) => {
      resolveJob = resolve;
    }));

    openVideoSession('chatRun', [
      { id: 0, blob: 'b0', mime: 'image/png', name: 'Day' },
      { id: 1, blob: 'b1', mime: 'image/png', name: 'Night' },
    ]);
    const run = startVideoGeneration(
      'chatRun',
      { mode: 'keyframes', prompt: 'Sunset transition', output_format: 'video', duration_seconds: 3, keyframes: ['data:a', 'data:b'] },
      { outputFormat: 'video', withAudio: false },
    );

    expect(getVideoSession('chatRun')?.generating).toBe(true);
    resolveJob({ status: 'SUCCESS', data: [{ b64_json: 'QUJD' }], mime: 'video/mp4' });
    await run;

    const snap = getVideoSession('chatRun');
    expect(snap?.generating).toBe(false);
    expect(snap?.result).toMatchObject({ kind: 'video', mime: 'video/mp4', duration: 4, width: 768, height: 512 });
  });

  it('aborts in-flight generation on stop or explicit clear, and wipes everything on lockAll', async () => {
    let seenSignal: AbortSignal | undefined;
    createVideoJob.mockImplementation((_payload: unknown, opts?: { signal?: AbortSignal }) => {
      seenSignal = opts?.signal;
      return new Promise(() => {});
    });

    openVideoSession('chatStop', [{ id: 0, blob: 'b0', mime: 'image/png', name: 'One' }]);
    void startVideoGeneration('chatStop', { mode: 'reference', prompt: 'Wave', output_format: 'video', duration_seconds: 3 }, { outputFormat: 'video', withAudio: false });
    expect(seenSignal?.aborted).toBe(false);
    stopVideoGeneration('chatStop');
    expect(seenSignal?.aborted).toBe(true);
    expect(getVideoSession('chatStop')?.generating).toBe(false);
    expect(hasOpenVideoSession('chatStop')).toBe(true);

    clearVideoSession('chatStop');
    expect(hasOpenVideoSession('chatStop')).toBe(false);

    // lockAll (sign-out) wipes sessions and remembered gallery/tab spots.
    openVideoSession('chatSignOut', [{ id: 0, blob: 'b0', mime: 'image/png', name: 'One' }]);
    setGallerySpotOpen('chatSignOut', true);
    setBelovedTabSpot('chatSignOut', 'chat');
    expect(isGallerySpotOpen('chatSignOut')).toBe(true);
    expect(getBelovedTabSpot('chatSignOut')).toBe('chat');

    lockAll();
    expect(hasOpenVideoSession('chatSignOut')).toBe(false);
    expect(isGallerySpotOpen('chatSignOut')).toBe(false);
    expect(getBelovedTabSpot('chatSignOut')).toBeNull();
  });
});
