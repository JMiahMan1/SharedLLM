import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => {
  const native = {
    playAudio: vi.fn() as ReturnType<typeof vi.fn> | undefined,
    stopAudio: vi.fn(),
    stop: vi.fn(),
    stopSpeaking: vi.fn(),
  };
  return {
    native,
    nativePlatform: false,
    voiceSpeak: vi.fn(),
    voiceChatStream: vi.fn(),
    voiceListen: vi.fn(),
  };
});

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => mocks.nativePlatform },
  registerPlugin: () => mocks.native,
}));

vi.mock('../services/api', () => ({
  api: {
    voiceListen: mocks.voiceListen,
    voiceSpeak: mocks.voiceSpeak,
    voiceChatStream: mocks.voiceChatStream,
  },
}));

import { askJarvis, JarvisAssist } from './jarvisAssist';

const audioInstances: FakeAudio[] = [];
const playback: string[] = [];
let endAudioAutomatically = false;

class FakeAudio {
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readonly id: string;
  readonly url: string;
  paused = false;

  constructor(url: string) {
    this.url = url;
    this.id = url.replace('blob:', '');
    audioInstances.push(this);
  }

  play() {
    playback.push(`play:${this.id}`);
    if (endAudioAutomatically) queueMicrotask(() => this.finish());
    return Promise.resolve();
  }

  pause() {
    this.paused = true;
  }

  finish() {
    playback.push(`end:${this.id}`);
    this.onended?.();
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

function audio(text: string) {
  return { audio_b64: btoa(text), mime: 'audio/wav', voice: null };
}

async function flush() {
  await new Promise<void>((resolve) => setImmediate(resolve));
}

beforeEach(() => {
  audioInstances.length = 0;
  playback.length = 0;
  endAudioAutomatically = false;
  mocks.nativePlatform = false;
  mocks.voiceListen.mockReset().mockResolvedValue({ text: '' });
  mocks.voiceSpeak.mockReset();
  mocks.voiceChatStream.mockReset();
  mocks.native.playAudio = vi.fn(async () => undefined);
  mocks.native.stopAudio.mockReset().mockResolvedValue(undefined);
  mocks.native.stop.mockReset().mockResolvedValue(undefined);
  mocks.native.stopSpeaking.mockReset().mockResolvedValue(undefined);
  vi.stubGlobal('Audio', FakeAudio);
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => `blob:${blob instanceof Blob ? blob.size : 0}`);
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});

afterEach(async () => {
  await JarvisAssist.stop();
  JarvisAssist.resetConversation?.();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('ordered parallel speech', () => {
  it('prefetches every sentence but plays 1, 2, 3 when later synthesis resolves first', async () => {
    const first = deferred<ReturnType<typeof audio>>();
    const second = deferred<ReturnType<typeof audio>>();
    const third = deferred<ReturnType<typeof audio>>();
    const pending = [first, second, third];
    mocks.voiceSpeak.mockImplementation((text: string) => {
      const index = ['One.', 'Two.', 'Three.'].indexOf(text);
      return pending[index].promise;
    });
    mocks.voiceChatStream.mockImplementation(async (_question, options) => {
      options.onSentence({ text: 'One.', voice: null });
      options.onSentence({ text: 'Two.', voice: null });
      options.onSentence({ text: 'Three.', voice: null });
      options.onReply?.('One. Two. Three.');
      return 'One. Two. Three.';
    });

    const asking = askJarvis('tell me three things');
    await flush();
    expect(mocks.voiceSpeak.mock.calls.map((call) => call[0])).toEqual(['One.', 'Two.', 'Three.']);
    expect(mocks.voiceSpeak.mock.calls.every((call) => call[2] instanceof AbortSignal)).toBe(true);

    second.resolve(audio('22'));
    third.resolve(audio('333'));
    await flush();
    expect(audioInstances).toHaveLength(0);

    first.resolve(audio('1'));
    await flush();
    expect(playback).toEqual(['play:1']);

    audioInstances[0].finish();
    await flush();
    expect(playback).toEqual(['play:1', 'end:1', 'play:2']);

    audioInstances[1].finish();
    await flush();
    expect(playback).toEqual(['play:1', 'end:1', 'play:2', 'end:2', 'play:3']);

    audioInstances[2].finish();
    await asking;
    expect(playback).toEqual(['play:1', 'end:1', 'play:2', 'end:2', 'play:3', 'end:3']);
  });

  it('stops the old answer audio when a new typed question starts', async () => {
    mocks.voiceSpeak.mockImplementation(async (text: string) => audio(text === 'Old.' ? '1' : '22'));
    mocks.voiceChatStream.mockImplementation(async (question, options) => {
      const line = question === 'old question' ? 'Old.' : 'New.';
      options.onSentence({ text: line, voice: null });
      options.onReply?.(line);
      return line;
    });

    const oldAsk = askJarvis('old question');
    await flush();
    expect(playback).toEqual(['play:1']);

    const newAsk = askJarvis('new question');
    await flush();
    const oldPaused = audioInstances[0].paused;
    audioInstances.forEach((instance) => instance.finish());
    await Promise.all([oldAsk, newAsk]);

    expect(oldPaused).toBe(true);
    expect(playback).toContain('play:2');
  });

  it('Stop aborts prefetch, prevents later playback, and leaves no unhandled rejection', async () => {
    const unhandled = vi.fn();
    process.on('unhandledRejection', unhandled);
    try {
      mocks.voiceSpeak.mockImplementation((text: string, _voice, signal?: AbortSignal) => {
        if (text === 'One.') return Promise.resolve(audio('1'));
        return new Promise((_resolve, reject) => {
          signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        });
      });
      mocks.voiceChatStream.mockImplementation(async (_question, options) => {
        options.onSentence({ text: 'One.', voice: null });
        options.onSentence({ text: 'Two.', voice: null });
        options.onSentence({ text: 'Three.', voice: null });
        options.onReply?.('One. Two. Three.');
        return 'One. Two. Three.';
      });

      const asking = askJarvis('tell me three things');
      await flush();
      expect(playback).toEqual(['play:1']);
      await JarvisAssist.stop();
      await asking;
      await flush();

      expect(mocks.voiceSpeak.mock.calls.every((call) => call[2]?.aborted)).toBe(true);
      expect(audioInstances).toHaveLength(1);
      expect(audioInstances[0].paused).toBe(true);
      expect(playback).toEqual(['play:1']);
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      process.off('unhandledRejection', unhandled);
    }
  });
});

describe('browser audio cleanup', () => {
  it('revokes the object URL when an answer is stopped before it ends', async () => {
    mocks.voiceSpeak.mockResolvedValue(audio('1'));
    const speaking = JarvisAssist.speak({ text: 'One.' });
    await flush();
    expect(playback).toEqual(['play:1']);

    await JarvisAssist.stop();
    await speaking;

    expect(audioInstances[0].paused).toBe(true);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:1');
  });
});

describe('native assistant audio', () => {
  beforeEach(() => {
    mocks.nativePlatform = true;
    endAudioAutomatically = true;
    mocks.voiceSpeak.mockResolvedValue(audio('1'));
    mocks.voiceChatStream.mockImplementation(async (_question, options) => {
      options.onSentence({ text: 'One.', voice: null });
      options.onReply?.('One.');
      return 'One.';
    });
  });

  it('uses playAudio when the native player is available', async () => {
    await askJarvis('say one');

    expect(mocks.native.playAudio).toHaveBeenCalledWith({ audioB64: btoa('1') });
    expect(audioInstances).toHaveLength(0);
  });

  it('falls back to playBase64 when playAudio is missing', async () => {
    mocks.native.playAudio = undefined;

    await askJarvis('say one');

    expect(audioInstances).toHaveLength(1);
    expect(playback).toEqual(['play:1', 'end:1']);
  });

  it('falls back to playBase64 when playAudio rejects', async () => {
    const playAudio = mocks.native.playAudio;
    expect(playAudio).toBeDefined();
    playAudio!.mockRejectedValue(new Error('older APK'));

    await askJarvis('say one');

    expect(mocks.native.playAudio).toHaveBeenCalled();
    expect(audioInstances).toHaveLength(1);
    expect(playback).toEqual(['play:1', 'end:1']);
  });

  it('stopSpeech also stops the native player', async () => {
    await JarvisAssist.stopSpeaking();

    expect(mocks.native.stopAudio).toHaveBeenCalledTimes(1);
  });

  it('does not restart stopped native audio in the WebView', async () => {
    const nativePlayback = deferred<void>();
    mocks.native.playAudio!.mockReturnValue(nativePlayback.promise);
    const asking = askJarvis('say one');
    await flush();
    expect(mocks.native.playAudio).toHaveBeenCalled();

    await JarvisAssist.stopSpeaking();
    nativePlayback.reject(new Error('playback stopped'));
    await asking;

    expect(audioInstances).toHaveLength(0);
    expect(playback).toEqual([]);
  });
});
