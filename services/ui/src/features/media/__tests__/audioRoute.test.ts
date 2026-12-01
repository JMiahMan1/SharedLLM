import { describe, expect, it } from 'vitest';
import {
  DUCK_VOLUME,
  REBUILD_AFTER_PAUSE_MS,
  focusDecision,
  routeLabel,
  routeSummary,
  shouldRebuildAudioContext,
  shouldResetCommunicationMode,
} from '../engine/audioRoute';
import type { PhoneAudioRoute } from '../../../plugins/mediaSession';

function route(over: Partial<PhoneAudioRoute> = {}): PhoneAudioRoute {
  return {
    mode: 'normal',
    modeRaw: 0,
    outputs: [],
    activeOutput: { type: 'speaker', typeRaw: 2, name: 'Speaker' },
    communicationDevice: null,
    a2dpConnected: false,
    bluetoothName: null,
    volume: 50,
    maxVolume: 100,
    focusHeld: true,
    wakeMic: 'input=Built-in Mic type=builtinMic pinned=yes mediaRecent=no',
    ...over,
  };
}

describe('phone audio rebuild rules', () => {
  it('keeps a short pause or a fresh route playing without a rebuild', () => {
    expect(shouldRebuildAudioContext({ pausedForMs: 0, routeChanged: false })).toBe(false);
    expect(shouldRebuildAudioContext({ pausedForMs: REBUILD_AFTER_PAUSE_MS - 1, routeChanged: false })).toBe(false);
    expect(shouldRebuildAudioContext({ pausedForMs: null, routeChanged: false })).toBe(false);
  });

  it('rebuilds after a long pause or any output change', () => {
    expect(shouldRebuildAudioContext({ pausedForMs: REBUILD_AFTER_PAUSE_MS, routeChanged: false })).toBe(true);
    expect(shouldRebuildAudioContext({ pausedForMs: null, routeChanged: true })).toBe(true);
    expect(shouldRebuildAudioContext({ pausedForMs: 0, routeChanged: true })).toBe(true);
  });
});

describe('communication mode leftovers', () => {
  it('resets a stale communication mode but never a live call', () => {
    const stale = route({ mode: 'inCommunication' });
    expect(shouldResetCommunicationMode(stale, false)).toBe(true);
    expect(shouldResetCommunicationMode(stale, true)).toBe(false);
    expect(shouldResetCommunicationMode(route({ mode: 'normal' }), false)).toBe(false);
    expect(shouldResetCommunicationMode(null, false)).toBe(false);
  });
});

describe('audio focus handling', () => {
  it('pauses on a permanent loss and does not fight back', () => {
    expect(focusDecision('loss')).toEqual({ action: 'pause', resumeOnGain: false });
  });

  it('pauses on a transient loss and carries on when focus comes back', () => {
    expect(focusDecision('lossTransient')).toEqual({ action: 'pause', resumeOnGain: true });
    expect(focusDecision('gain')).toEqual({ action: 'resume', resumeOnGain: false });
  });

  it('ducks while another app is allowed to play over us', () => {
    expect(focusDecision('lossTransientCanDuck')).toEqual({ action: 'duck', resumeOnGain: true });
    expect(DUCK_VOLUME).toBeLessThan(100);
    expect(focusDecision('gainTransient')).toEqual({ action: 'none', resumeOnGain: false });
    expect(focusDecision('unknown')).toEqual({ action: 'none', resumeOnGain: false });
  });
});

describe('phone audio labels', () => {
  it('names a Bluetooth sink and the phone speaker in the person\'s words', () => {
    expect(routeLabel(route({
      activeOutput: { type: 'bluetoothA2dp', typeRaw: 8, name: 'Sony WH-1000XM4' },
      a2dpConnected: true,
    }))).toBe('Bluetooth: Sony WH-1000XM4');
    expect(routeLabel(route({ activeOutput: null }))).toBe('Unknown output');
    expect(routeLabel(route())).toBe('Phone speaker');
    expect(routeLabel(route({ activeOutput: { type: 'wiredHeadphones', typeRaw: 4, name: 'Headphones' } })))
      .toBe('Wired: Headphones');
    expect(routeLabel(route({ activeOutput: { type: 'bleSpeaker', typeRaw: 27, name: '' } }))).toBe('Bluetooth');
  });

  it('summarises the route for the debug log', () => {
    const line = routeSummary(route({
      activeOutput: { type: 'bluetoothA2dp', typeRaw: 8, name: 'Car' },
      mode: 'inCommunication',
      communicationDevice: 'earpiece',
      a2dpConnected: true,
      focusHeld: false,
    }));
    expect(line).toContain('output=bluetoothA2dp:Car');
    expect(line).toContain('mode=inCommunication');
    expect(line).toContain('communicationDevice=earpiece');
    expect(line).toContain('a2dp=yes');
    expect(line).toContain('focus=none');
    expect(line).toContain('wakeMic=input=Built-in Mic type=builtinMic pinned=yes mediaRecent=no');
    expect(routeSummary(route({ wakeMic: null }))).toContain('wakeMic=unknown');
    expect(routeSummary(null)).toBe('route unknown');
  });
});
