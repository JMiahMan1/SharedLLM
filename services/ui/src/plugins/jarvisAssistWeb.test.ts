import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AssistEvent } from './jarvisAssist';

const mocks = vi.hoisted(() => ({
  voiceListen: vi.fn(),
  voiceSpeak: vi.fn(),
  voiceChatStream: vi.fn(),
}));

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => false },
  registerPlugin: () => ({}),
}));

vi.mock('../services/api', () => {
  class MockNdjsonError extends Error {
    status: number;
    code: string;
    offline: string;
    constructor(message: string, status: number, code = '', offline = '') {
      super(message);
      this.name = 'NdjsonError';
      this.status = status;
      this.code = code;
      this.offline = offline;
    }
  }

  return {
    api: {
      voiceListen: mocks.voiceListen,
      voiceSpeak: mocks.voiceSpeak,
      voiceChatStream: mocks.voiceChatStream,
    },
    isLocalAiOfflineError: (error: unknown) => {
      const e = error as { code?: string; offline?: string; response?: { data?: Record<string, unknown> } } | null;
      if (!e) return false;
      if (e.code === 'local_ai_offline' || e.offline === 'local_ai') return true;
      const d = e.response?.data;
      return Boolean(d && (d.error_code === 'local_ai_offline' || d.offline === 'local_ai'));
    },
    localAiOfflineMessage: (error: unknown) => {
      const e = error as { message?: string } | null;
      return (e && typeof e.message === 'string' && e.message) || 'My thinking brain is offline right now.';
    },
    NdjsonError: MockNdjsonError,
  };
});

import { askJarvis, JarvisAssist } from './jarvisAssist';

class FakeMediaRecorder {
  static isTypeSupported() {
    return true;
  }

  readonly mimeType = 'audio/webm';
  state = 'inactive';
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onstop: (() => void) | null = null;
  autoChunk = true;

  constructor() {
    recorders.push(this);
  }

  start() {
    this.state = 'recording';
  }

  emitData(bytes: number) {
    this.ondataavailable?.({
      data: new Blob([new Uint8Array(bytes)], { type: this.mimeType }),
    } as BlobEvent);
  }

  stop() {
    this.state = 'inactive';
    if (this.autoChunk) this.emitData(1000);
    this.onstop?.();
  }
}

const recorders: FakeMediaRecorder[] = [];
let meterLevels: number[] = [];
let meterRead = 0;
let events: AssistEvent[] = [];
let removeListener: (() => Promise<void>) | undefined;

class FakeAudioContext {
  resume = vi.fn(async () => undefined);
  close = vi.fn(async () => undefined);

  createAnalyser() {
    return {
      fftSize: 512,
      frequencyBinCount: 256,
      getByteTimeDomainData: (data: Uint8Array) => {
        const level = meterLevels[Math.min(meterRead, Math.max(0, meterLevels.length - 1))] ?? 0;
        meterRead += 1;
        data.fill(level === 0 ? 128 : Math.round(128 + Math.min(level, 99) * 1.27));
      },
    };
  }

  createMediaStreamSource() {
    return { connect: () => undefined };
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function flush() {
  await vi.advanceTimersByTimeAsync(0);
}

beforeEach(async () => {
  vi.useFakeTimers();
  recorders.length = 0;
  meterLevels = [];
  meterRead = 0;
  events = [];
  mocks.voiceListen.mockReset().mockResolvedValue({ text: '' });
  mocks.voiceSpeak.mockReset().mockResolvedValue({ audio_b64: '', mime: 'audio/wav', voice: null });
  mocks.voiceChatStream.mockReset().mockImplementation(async (_question, options) => {
    options.onReply?.('answer');
    return 'answer';
  });
  globalThis.MediaRecorder = FakeMediaRecorder as unknown as typeof MediaRecorder;
  Object.defineProperty(window, 'AudioContext', {
    configurable: true,
    writable: true,
    value: FakeAudioContext,
  });
  Object.assign(window.navigator, {
    mediaDevices: {
      getUserMedia: vi.fn(async () => ({
        getTracks: () => [{ stop: vi.fn() }],
      })),
    },
  });
  const handle = await JarvisAssist.addListener('assist', (event) => events.push(event));
  removeListener = () => handle.remove();
});

afterEach(async () => {
  await JarvisAssist.stop();
  JarvisAssist.resetConversation?.();
  await removeListener?.();
  removeListener = undefined;
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('adaptive microphone noise floor', () => {
  it('detects speech that starts with the first meter reading', async () => {
    meterLevels = [30, 30, 30, 30, 0];
    await JarvisAssist.start({ wake: false });

    await vi.advanceTimersByTimeAsync(1700);

    expect(recorders[0].state).toBe('inactive');
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);
    expect(mocks.voiceChatStream).not.toHaveBeenCalled();
  });

  it('does not treat a steady noisy room as speech or wait for the hard cap', async () => {
    meterLevels = [10];
    await JarvisAssist.start({ wake: false });

    await vi.advanceTimersByTimeAsync(6600);

    expect(recorders[0].state).toBe('inactive');
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);
    expect(mocks.voiceChatStream).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each([20, 25])(
    'treats a steady level of %i above the starting threshold as room noise',
    async (level) => {
      meterLevels = [level];
      await JarvisAssist.start({ wake: false });

      // The first samples read as speech, then the steady band raises the floor
      // above them. The stale speech latch must be dropped, so the take is not
      // ended by the post-speech silence timer...
      await vi.advanceTimersByTimeAsync(3000);
      expect(recorders[0].state).toBe('recording');

      // ...and it ends at the no-speech timeout, not the 15 s hard cap.
      await vi.advanceTimersByTimeAsync(3600);
      expect(recorders[0].state).toBe('inactive');
      expect(mocks.voiceListen).toHaveBeenCalledTimes(1);
      expect(mocks.voiceChatStream).not.toHaveBeenCalled();
      expect(vi.getTimerCount()).toBe(0);
    },
  );

  it('detects speech over a steady noisy room after re-baselining', async () => {
    meterLevels = [
      ...Array(25).fill(20),
      40, 70, 45, 65, 50, 60, 42, 68, 48, 62, 55,
      20, 20,
    ];
    mocks.voiceListen.mockResolvedValue({ text: 'what is on the news' });
    await JarvisAssist.start({ wake: false });

    // The TV is steady and re-baselines at 20 (threshold ~47). The varying
    // 40-70 that follows is a voice over it, so the turn ends after the
    // post-speech silence instead of running to the hard cap.
    await vi.advanceTimersByTimeAsync(6000);

    expect(recorders[0].state).toBe('inactive');
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);
    expect(mocks.voiceChatStream).toHaveBeenCalledTimes(1);
    expect(mocks.voiceChatStream.mock.calls[0][0]).toBe('what is on the news');
  });

  it('detects quiet speech above a low ambient floor', async () => {
    meterLevels = [1, 1, 1, 1, 8, 8, 8, 8, 1];
    await JarvisAssist.start({ wake: false });

    await vi.advanceTimersByTimeAsync(2600);

    expect(recorders[0].state).toBe('inactive');
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);
  });
});

describe('recording cancellation', () => {
  it('does not answer or report an error when a finished listen resolves after Cancel', async () => {
    meterLevels = [30];
    const pending = deferred<{ text: string }>();
    mocks.voiceListen.mockReturnValue(pending.promise);
    await JarvisAssist.start({ wake: false });
    await JarvisAssist.finish?.();
    await flush();
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);

    await JarvisAssist.stop();
    events = [];
    pending.resolve({ text: 'turn off the office' });
    await flush();

    expect(mocks.voiceChatStream).not.toHaveBeenCalled();
    expect(events.filter((event) => event.type === 'error')).toEqual([]);
  });

  it('keeps a replacement take recording when the old transcription settles', async () => {
    const firstStop = vi.fn();
    const secondStop = vi.fn();
    vi.mocked(window.navigator.mediaDevices.getUserMedia)
      .mockResolvedValueOnce({ getTracks: () => [{ stop: firstStop }] } as unknown as MediaStream)
      .mockResolvedValueOnce({ getTracks: () => [{ stop: secondStop }] } as unknown as MediaStream);
    const pending = deferred<{ text: string }>();
    mocks.voiceListen.mockReturnValue(pending.promise);

    await JarvisAssist.start({ wake: false });
    await JarvisAssist.finish?.();
    await flush();
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);

    await JarvisAssist.start({ wake: false });
    expect(recorders[1].state).toBe('recording');
    pending.resolve({ text: 'old question' });
    await flush();

    expect(secondStop).not.toHaveBeenCalled();
    expect(firstStop).toHaveBeenCalledTimes(1);
    expect(recorders[1].state).toBe('recording');
    expect((await JarvisAssist.status()).state).toBe('listening');
  });

  it('aborts an in-flight partial when recording stops, then finishes one listen', async () => {
    const signals: Array<AbortSignal | undefined> = [];
    let active = 0;
    let mostActive = 0;
    mocks.voiceListen.mockImplementation(async (_audio, _mime, signal?: AbortSignal) => {
      signals.push(signal);
      active += 1;
      mostActive = Math.max(mostActive, active);
      return new Promise<{ text: string }>((resolve, reject) => {
        const done = () => {
          active -= 1;
        };
        signal?.addEventListener('abort', () => {
          done();
          reject(new DOMException('Aborted', 'AbortError'));
        }, { once: true });
        if (signals.length === 2) {
          queueMicrotask(() => {
            done();
            resolve({ text: 'turn off the office' });
          });
        }
      });
    });
    await JarvisAssist.start({ wake: false });
    recorders[0].autoChunk = false;
    recorders[0].emitData(7000);
    await vi.advanceTimersByTimeAsync(1500);
    await flush();
    expect(mocks.voiceListen).toHaveBeenCalledTimes(1);

    await JarvisAssist.finish?.();
    await flush();

    expect(signals[0]?.aborted).toBe(true);
    expect(mocks.voiceListen).toHaveBeenCalledTimes(2);
    expect(mostActive).toBe(1);
    expect(mocks.voiceChatStream).toHaveBeenCalledTimes(1);
    expect(mocks.voiceChatStream.mock.calls[0][0]).toBe('turn off the office');
  });
});

describe('voice conversation memory', () => {
  it('reuses one conversation within an overlay and starts fresh after it closes', async () => {
    await askJarvis('what is the weather today');
    await askJarvis('what about tomorrow');
    const first = mocks.voiceChatStream.mock.calls[0][1].conversationId as string;
    const second = mocks.voiceChatStream.mock.calls[1][1].conversationId as string;
    expect(first).toBeTruthy();
    expect(second).toBe(first);

    JarvisAssist.resetConversation?.();
    await askJarvis('what is on my calendar');
    const next = mocks.voiceChatStream.mock.calls[2][1].conversationId as string;
    expect(next).toBeTruthy();
    expect(next).not.toBe(first);
  });
});

describe('quick question turns', () => {
  it('does not let an aborted older question mark the newer question idle', async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    mocks.voiceChatStream
      .mockImplementationOnce(async () => first.promise)
      .mockImplementationOnce(async (_question, options) => {
        options.onReply?.('new answer');
        return second.promise;
      });

    const oldAsk = askJarvis('old question');
    const newAsk = askJarvis('new question');
    first.reject(new DOMException('Aborted', 'AbortError'));
    await oldAsk;

    expect((await JarvisAssist.status()).state).toBe('thinking');

    second.resolve('new answer');
    await newAsk;
  });

  it('does not show a reply callback from an aborted older question', async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    let oldOptions: { onReply?: (full: string) => void };
    mocks.voiceChatStream
      .mockImplementationOnce(async (_question, options) => {
        oldOptions = options;
        return first.promise;
      })
      .mockImplementationOnce(async (_question, options) => {
        options.onReply?.('new answer');
        return second.promise;
      });

    const oldAsk = askJarvis('old question');
    const newAsk = askJarvis('new question');
    events = [];
    oldOptions!.onReply?.('stale answer');
    first.resolve('old answer');
    second.resolve('new answer');
    await Promise.all([oldAsk, newAsk]);

    expect(events.filter((event) => event.type === 'reply')).toEqual([]);
  });
});

describe('local AI offline handling', () => {
  it('reports local AI offline as a calm limitation (no generic error)', async () => {
    const err = Object.assign(new Error("My thinking brain is offline right now."), {
      name: 'NdjsonError',
      status: 503,
      code: 'local_ai_offline',
      offline: 'local_ai',
    });
    mocks.voiceChatStream.mockReset().mockRejectedValue(err);

    await askJarvis('what is the weather tomorrow', 'u1');

    const errorEvents = events.filter((event) => event.type === 'error');
    expect(errorEvents).toHaveLength(1);
    expect(errorEvents[0]).toMatchObject({
      type: 'error',
      code: 'local_ai_offline',
      text: "My thinking brain is offline right now.",
    });
    // No generic "did not work" error.
    expect(events.some((event) => event.type === 'error' && event.code !== 'local_ai_offline')).toBe(false);
  });

  it('keeps real errors as real errors', async () => {
    mocks.voiceChatStream.mockReset().mockRejectedValue(new Error('network broke'));

    await askJarvis('hello', 'u1');

    const errorEvents = events.filter((event) => event.type === 'error');
    expect(errorEvents).toHaveLength(1);
    expect(errorEvents[0]).toMatchObject({ type: 'error', text: 'network broke' });
    expect(errorEvents[0].code).toBeUndefined();
  });
});
