import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  applyServerBelovedUiState,
  clearAllVideoSessions,
  clearVideoSession,
  getBelovedTabSpot,
  getVideoSession,
  hasOpenVideoSession,
  isGallerySpotOpen,
  moveVideoPhoto,
  openVideoSession,
  removeVideoPhoto,
  resumeVideoSession,
  setBelovedTabSpot,
  setGallerySpotOpen,
  startVideoGeneration,
  stopVideoGeneration,
  updateVideoSession,
} from './belovedVideoSession';
import { lockAll } from './privateChatSession';

const createVideoJob = vi.hoisted(() => vi.fn());
const readClip = vi.hoisted(() => vi.fn());
const waitForVideoJob = vi.hoisted(() => vi.fn());
const setBelovedUiState = vi.hoisted(() => vi.fn());

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    waitForVideoJob,
    api: {
      ...(actual.api as Record<string, unknown>),
      createVideoJob,
      setBelovedUiState,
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
    waitForVideoJob.mockReset();
    setBelovedUiState.mockReset().mockResolvedValue({});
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

    // Signing back in returns to the remembered place and open studio.
    openVideoSession('chatSignOut', [{ id: 0, blob: 'b0', mime: 'image/png', name: 'One' }]);
    setGallerySpotOpen('chatSignOut', true);
    setBelovedTabSpot('chatSignOut', 'chat');
    expect(isGallerySpotOpen('chatSignOut')).toBe(true);
    expect(getBelovedTabSpot('chatSignOut')).toBe('chat');

    lockAll();
    expect(hasOpenVideoSession('chatSignOut')).toBe(true);
    expect(isGallerySpotOpen('chatSignOut')).toBe(true);
    expect(getBelovedTabSpot('chatSignOut')).toBe('chat');
  });

  it('syncs the active job id and reattaches on another device', async () => {
    let started: ((jobId: string) => void) | undefined;
    createVideoJob.mockImplementation((_payload: unknown, opts?: { onJobStarted?: (jobId: string) => void }) => {
      started = opts?.onJobStarted;
      return new Promise(() => {});
    });
    openVideoSession('chatDeviceA', [{ id: 0, blob: 'b0', mime: 'image/png', name: 'One' }]);
    void startVideoGeneration(
      'chatDeviceA',
      { mode: 'reference', prompt: 'Wave', output_format: 'video', duration_seconds: 3 },
      { outputFormat: 'video', withAudio: false },
    );
    started?.('a'.repeat(32));
    expect(setBelovedUiState).toHaveBeenCalledWith(
      'chatDeviceA',
      expect.objectContaining({ studio_open: true, active_job: expect.objectContaining({ job_id: 'a'.repeat(32) }) }),
    );

    // Simulate a fresh device: no local place or cached snapshot, only the server state.
    clearAllVideoSessions();
    applyServerBelovedUiState('chatDeviceB', {
      tab: 'chat',
      gallery_open: true,
      studio_open: true,
      active_job: { job_id: 'a'.repeat(32), output_format: 'video', with_audio: false, started_at: Math.floor(Date.now() / 1000) },
    });
    expect(getBelovedTabSpot('chatDeviceB')).toBe('chat');
    expect(isGallerySpotOpen('chatDeviceB')).toBe(true);
    expect(hasOpenVideoSession('chatDeviceB')).toBe(true);
    expect(getVideoSession('chatDeviceB')?.generating).toBe(true);

    waitForVideoJob.mockResolvedValue({ status: 'SUCCESS', data: [{ b64_json: 'QUJD' }], mime: 'video/mp4' });
    resumeVideoSession('chatDeviceB');
    await vi.waitFor(() => expect(getVideoSession('chatDeviceB')?.generating).toBe(false));
    expect(getVideoSession('chatDeviceB')?.result).toMatchObject({ kind: 'video', mime: 'video/mp4' });
  });

  it('keeps selected live add-ons and warnings, and adopts job metadata', async () => {
    openVideoSession('chatLora', [{ id: 0, blob: 'b0', mime: 'image/png', name: 'One' }]);
    updateVideoSession('chatLora', {
      addons: [{ name: 'synthetic_motion', label: 'Synthetic motion', strength: 0.5 }],
      warnings: ['Requested add-on is not available.'],
    });
    expect(getVideoSession('chatLora')?.addons).toEqual([
      { name: 'synthetic_motion', label: 'Synthetic motion', strength: 0.5 },
    ]);
    expect(getVideoSession('chatLora')?.warnings).toEqual(['Requested add-on is not available.']);

    createVideoJob.mockResolvedValue({
      status: 'SUCCESS',
      data: [{ b64_json: 'QUJD' }],
      mime: 'video/mp4',
      lora: ['live_motion'],
      lora_details: [{ name: 'live_motion', label: 'Live motion', about: 'Natural movement.', strength: 0.5 }],
      warnings: ['One add-on was skipped.'],
    });
    await startVideoGeneration(
      'chatLora',
      { mode: 'reference', prompt: 'Walk together', output_format: 'video', duration_seconds: 3 },
      { outputFormat: 'video', withAudio: false },
    );
    const snap = getVideoSession('chatLora');
    expect(snap?.addons).toEqual([
      { name: 'live_motion', label: 'Live motion', about: 'Natural movement.', strength: 0.5, words: undefined },
    ]);
    expect(snap?.warnings).toEqual(['One add-on was skipped.']);
  });
});
