import { Capacitor, registerPlugin } from '@capacitor/core';
import type { PluginListenerHandle } from '@capacitor/core';
import { phoneCallActive } from '../lib/callSession';

/* What other apps are playing right now (YouTube, Spotify, podcasts, browser
   media). Android only exposes this to an app granted Notification access, so
   this never prompts -- the person flips the toggle in Settings. */

export interface MediaSessionItem {
  app: string;
  title: string;
  artist: string;
  album: string;
  playing: boolean;
  durationMs: number;
  positionMs: number;
}

export interface MediaSessionAccess {
  granted: boolean;
}

/** One output Android can send media to right now. */
export interface PhoneAudioOutput {
  type: string;
  typeRaw: number;
  name: string;
}

/**
 * Android's view of the phone's audio route. The web player cannot read any of
 * this from a WebView: the output picker chooses a Music Assistant player, not
 * an Android route, and a Bluetooth sink that sleeps during a pause is
 * invisible to the page.
 */
export interface PhoneAudioRoute {
  mode: string;
  modeRaw: number;
  outputs: PhoneAudioOutput[];
  activeOutput: PhoneAudioOutput | null;
  communicationDevice: string | null;
  a2dpConnected: boolean;
  bluetoothName: string | null;
  volume: number | null;
  maxVolume: number | null;
  focusHeld: boolean;
  /** What the wake-word recorder is reading from, and whether media was recent. */
  wakeMic: string | null;
}

export type PhoneAudioFocusEvent =
  | 'gain'
  | 'loss'
  | 'lossTransient'
  | 'lossTransientCanDuck'
  | 'gainTransient'
  | 'gainTransientMayDuck'
  | 'unknown';

export interface MediaSessionPluginInterface {
  hasAccess(): Promise<MediaSessionAccess>;
  openSettings(): Promise<void>;
  getActive(): Promise<{ sessions: MediaSessionItem[] }>;
  /** An APK whose notification listener reports plays itself (older APKs reject this). */
  nativeReports(): Promise<{ media: boolean }>;
  /** Where media is going now: Android's mode, communication device and outputs. */
  getAudioRoute(): Promise<PhoneAudioRoute>;
  /** Android's own output switcher (Bluetooth/speaker/USB). */
  openOutputSwitcher(): Promise<void>;
  requestMediaFocus(): Promise<{ granted: boolean }>;
  releaseMediaFocus(): Promise<void>;
  /**
   * Put the phone back to MODE_NORMAL after a call or voice session left it in
   * communication mode. `callActive` says whether one of the app's own calls is
   * live, so a genuine call is never cut.
   */
  resetCommunicationMode(options: { callActive: boolean; microphoneActive?: boolean }): Promise<{
    reset: boolean;
    mode?: string;
    modeBefore?: string;
  }>;
  /** A one-line diagnostic in the app's normal debug log (logcat). */
  logDiagnostics(options: { detail: string }): Promise<void>;
  addListener(event: 'audioRouteChanged', cb: (route: PhoneAudioRoute) => void): Promise<PluginListenerHandle>;
  addListener(event: 'audioFocusChanged', cb: (data: { event: PhoneAudioFocusEvent; focusHeld: boolean }) => void): Promise<PluginListenerHandle>;
}

const NO_ROUTE: PhoneAudioRoute = {
  mode: 'unknown',
  modeRaw: -1,
  outputs: [],
  activeOutput: null,
  communicationDevice: null,
  a2dpConnected: false,
  bluetoothName: null,
  volume: null,
  maxVolume: null,
  focusHeld: false,
  wakeMic: null,
};

/* On the web (and old APKs without the plugin) there is simply nothing to
   read -- never fabricate a session or an audio route. */
const webFallback: MediaSessionPluginInterface = {
  hasAccess: async () => ({ granted: false }),
  openSettings: async () => undefined,
  getActive: async () => ({ sessions: [] }),
  nativeReports: async () => ({ media: false }),
  getAudioRoute: async () => NO_ROUTE,
  openOutputSwitcher: async () => undefined,
  requestMediaFocus: async () => ({ granted: false }),
  releaseMediaFocus: async () => undefined,
  resetCommunicationMode: async () => ({ reset: false }),
  logDiagnostics: async () => undefined,
  addListener: async () => ({ remove: async () => undefined }),
};

const MediaSession = registerPlugin<MediaSessionPluginInterface>('MediaSession', {
  web: () => webFallback,
});

/** Native-only: on the web there is no Android audio route to read or repair. */
export function phoneAudioAvailable(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

/**
 * Repair Android's audio mode (if an ended call or voice turn left it in
 * MODE_IN_COMMUNICATION) and request media focus before playing audio/video.
 */
export async function prepareMediaPlayback(callActive = phoneCallActive()): Promise<void> {
  if (!phoneAudioAvailable()) return;
  try {
    await MediaSession.resetCommunicationMode({ callActive });
  } catch {
    // Older APK or web fallback.
  }
  try {
    await MediaSession.requestMediaFocus();
  } catch {
    // No focus is better than no playback.
  }
}

export default MediaSession;
