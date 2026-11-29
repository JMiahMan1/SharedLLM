/**
 * When the phone player must repair Android's audio route, decided without
 * React or Capacitor so every case is unit-tested. A Bluetooth speaker that
 * suspends during a pause leaves the WebView's AudioContext rendering into a
 * dead sink; a finished call or voice session can leave Android in
 * communication mode, which sends media to the earpiece and blocks A2DP.
 * `useMAWebPlayer` asks these rules what to do.
 */
import type { PhoneAudioFocusEvent, PhoneAudioRoute } from '../../../plugins/mediaSession';

/** A pause at least this long may have let Android re-route the audio. */
export const REBUILD_AFTER_PAUSE_MS = 3_000;
/** Volume while another app ducks us, out of 100. */
export const DUCK_VOLUME = 30;

/** How long the player was paused when it tries to resume (null: never paused). */
export interface RebuildInput {
  pausedForMs: number | null;
  routeChanged: boolean;
}

/** Recreate Sendspin's AudioContext instead of only resuming it. */
export function shouldRebuildAudioContext({ pausedForMs, routeChanged }: RebuildInput): boolean {
  return routeChanged || (pausedForMs !== null && pausedForMs >= REBUILD_AFTER_PAUSE_MS);
}

/**
 * A communication mode left behind by a finished call must be reset before
 * media resumes; a live call must never be touched.
 */
export function shouldResetCommunicationMode(route: PhoneAudioRoute | null, callActive: boolean): boolean {
  return Boolean(route && route.mode === 'inCommunication' && !callActive);
}

export interface FocusDecision {
  action: 'pause' | 'resume' | 'duck' | 'none';
  /** Whether a later gain should carry on playing (a transient interruption). */
  resumeOnGain: boolean;
}

/** What the player does for each Android audio-focus change. */
export function focusDecision(event: PhoneAudioFocusEvent | string): FocusDecision {
  switch (event) {
    // Another app took the audio for good: stop, and do not fight it later.
    case 'loss':
      return { action: 'pause', resumeOnGain: false };
    // A call, a notification or Jarvis speaking: pause briefly, then carry on.
    case 'lossTransient':
      return { action: 'pause', resumeOnGain: true };
    case 'lossTransientCanDuck':
      return { action: 'duck', resumeOnGain: true };
    case 'gain':
      return { action: 'resume', resumeOnGain: false };
    default:
      return { action: 'none', resumeOnGain: false };
  }
}

const BLUETOOTH_TYPES = new Set(['bluetoothA2dp', 'bluetoothSco', 'bleHeadset', 'bleSpeaker', 'hearingAid']);

/** The route in the person's words: "Bluetooth: Sony WH-1000XM4", "Phone speaker". */
export function routeLabel(route: PhoneAudioRoute | null): string {
  const output = route?.activeOutput;
  if (!output) return 'Unknown output';
  const name = output.name?.trim();
  if (BLUETOOTH_TYPES.has(output.type)) return name ? `Bluetooth: ${name}` : 'Bluetooth';
  switch (output.type) {
    case 'speaker':
      return 'Phone speaker';
    case 'earpiece':
      return 'Phone earpiece';
    case 'wiredHeadset':
    case 'wiredHeadphones':
      return name ? `Wired: ${name}` : 'Wired headphones';
    case 'usbHeadset':
    case 'usb':
      return name ? `USB: ${name}` : 'USB audio';
    case 'hdmi':
      return name ? `HDMI: ${name}` : 'HDMI';
    case 'aux':
      return name ? `Aux: ${name}` : 'Aux cable';
    default:
      return name || 'Unknown output';
  }
}

/** One line for the debug log: route, Android mode, communication device, A2DP. */
export function routeSummary(route: PhoneAudioRoute | null): string {
  if (!route) return 'route unknown';
  const output = route.activeOutput;
  return [
    `output=${output ? `${output.type}:${output.name || '?'}` : 'none'}`,
    `mode=${route.mode}`,
    `communicationDevice=${route.communicationDevice || 'none'}`,
    `a2dp=${route.a2dpConnected ? 'yes' : 'no'}`,
    `focus=${route.focusHeld ? 'held' : 'none'}`,
    route.wakeMic ? `wakeMic=${route.wakeMic}` : 'wakeMic=unknown',
  ].join(' ');
}
