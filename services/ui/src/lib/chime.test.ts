import { describe, it, expect, vi, beforeEach } from 'vitest';

class FakeParam {
  setValueAtTime = vi.fn();
  exponentialRampToValueAtTime = vi.fn();
}
class FakeNode {
  frequency = new FakeParam();
  gain = new FakeParam();
  type = '';
  connect = vi.fn((next: unknown) => next);
  start = vi.fn();
  stop = vi.fn();
}

let created: FakeContext[] = [];
class FakeContext {
  state: AudioContextState = 'running';
  currentTime = 0;
  destination = {};
  oscillators: FakeNode[] = [];
  resume = vi.fn(async () => { this.state = 'running'; });
  constructor() { created.push(this); }
  createOscillator() { const n = new FakeNode(); this.oscillators.push(n); return n; }
  createGain() { return new FakeNode(); }
}

describe('chime', () => {
  beforeEach(() => {
    created = [];
    vi.resetModules();
    Object.defineProperty(window, 'AudioContext', { configurable: true, writable: true, value: FakeContext });
  });

  it('plays two tones from one shared audio context', async () => {
    const { playChime } = await import('./chime');
    playChime();
    playChime();
    expect(created).toHaveLength(1);
    expect(created[0].oscillators).toHaveLength(4);
    for (const osc of created[0].oscillators) expect(osc.start).toHaveBeenCalled();
  });

  it('stays silent while the browser has audio suspended', async () => {
    const { playChime } = await import('./chime');
    FakeContext.prototype.resume = vi.fn(async () => {});
    const ctx = Object.assign(new FakeContext(), { state: 'suspended' as AudioContextState });
    created = [];
    Object.defineProperty(window, 'AudioContext', { configurable: true, writable: true, value: vi.fn(() => ctx) });
    playChime();
    expect(ctx.oscillators).toHaveLength(0);
  });

  it('does nothing where Web Audio does not exist', async () => {
    Object.defineProperty(window, 'AudioContext', { configurable: true, writable: true, value: undefined });
    const { playChime } = await import('./chime');
    expect(() => playChime()).not.toThrow();
  });

  it('loops the alarm and speaks its content lines between rings', async () => {
    vi.useFakeTimers();
    const speak = vi.fn();
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      writable: true,
      value: { speak, cancel: vi.fn() },
    });
    Object.defineProperty(window, 'SpeechSynthesisUtterance', {
      configurable: true,
      writable: true,
      value: class {
        text: string;
        onend: (() => void) | null = null;
        onerror: (() => void) | null = null;
        constructor(text: string) {
          this.text = text;
          // Resolve at once so the loop's await does not hang the test.
          queueMicrotask(() => this.onend?.());
        }
      },
    });

    const { startLoopingAlarm, stopLoopingAlarm } = await import('./chime');
    startLoopingAlarm('classic_alarm', undefined, 'School Run', {
      labels: ['Weather', 'Chime'],
    });

    // The first ring happens at once; the labels are said on the first round.
    await vi.advanceTimersByTimeAsync(2300);
    await Promise.resolve();
    expect(speak).toHaveBeenCalled();

    stopLoopingAlarm();
    vi.useRealTimers();
  });
});
