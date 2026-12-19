import { registerPlugin, type PluginListenerHandle } from '@capacitor/core';

/** A physical control reported by the kiosk's native hardware bridge. */
export interface KioskHardwareEvent {
  type:
    | 'action_press'
    | 'volume_change'
    | 'mute_change'
    | 'peer_duck'
    | 'peer_ring'
    | 'peer_stop'
    | 'alarm_ringing'
    | 'alarm_stopped';
  muted?: boolean;
  volume?: number;
  active?: boolean;
  peer?: string;
  stopId?: number;
  timerId?: string;
  title?: string;
  kind?: 'alarm' | 'timer';
  /** A rich alarm's ordered content labels, as the ringing screen shows them. */
  labels?: string[];
  /** Live talker level in dBFS reported by the hardware microphone. */
  talkerDb?: number;
}

/** A BLE batch reported by the kiosk's native scanner. */
export interface KioskBleBatchItem {
  address: string;
  rssi: number;
  name?: string;
  manufacturer_data: Record<string, string>;
  service_data: Record<string, string>;
  service_uuids: string[];
  tx_power?: number;
}

export interface KioskBleBatchEvent {
  type: 'kioskBleBatch';
  items: KioskBleBatchItem[];
}

/** The hardware controls exposed to a kiosk browser. */
export interface KioskHardwarePlugin {
  /** Wake the display and turn the screen on. */
  wakeScreen(): Promise<void>;
  /** Keep the display awake while the kiosk is active. */
  setKeepScreenOn(opts: { enabled: boolean }): Promise<void>;
  /** Set display brightness: 0.05..1.0, or -1 to follow the system setting. */
  setBrightness(opts: { level: number }): Promise<void>;
  /** Duck Sendspin/media audio while the assistant is using the speaker. */
  setDucking(opts: { active: boolean; gain?: number }): Promise<void>;
  /** Start the native BLE scanner (Android kiosk only). */
  startBleScan(opts?: { mode?: 'low_power' | 'balanced' }): Promise<{
    running: boolean;
    supported: boolean;
  }>;
  /** Stop the native BLE scanner. */
  stopBleScan(): Promise<{ running: boolean; supported: boolean }>;
  /** Read the native BLE scanner status. */
  getBleScanStatus(): Promise<{ running: boolean; supported: boolean }>;
  /** Start the local alarm/timer ring (labels name a rich alarm's content). */
  startAlarmRing(opts: {
    timerId: string;
    title: string;
    kind: 'alarm' | 'timer';
    labels?: string[];
  }): Promise<void>;
  /** Stop one local ring, or all local rings when no timer id is supplied. */
  stopAlarmRing(opts?: { timerId?: string; broadcastStop?: boolean }): Promise<void>;
  /** Configure the optional local hardware arbitration endpoints. */
  configureArbitration(opts: {
    node: string;
    meshKeyB64?: string;
    kioskPort?: number;
    hmaPort?: number;
  }): Promise<void>;
  /** Read the physical mute/volume state and the available hardware capabilities. */
  getHardwareState(): Promise<{
    muted: boolean;
    volume: number;
    privacySwitchSupported: boolean;
    wakeWordModelReady: boolean;
  }>;
  /** Listen for physical button, mute, volume and peer-ring events. */
  addListener(
    eventName: 'hardware',
    listener: (ev: KioskHardwareEvent) => void,
  ): Promise<PluginListenerHandle>;
  /** Listen for BLE advertisement batches from the native scanner. */
  addListener(
    eventName: 'kioskBleBatch',
    listener: (ev: KioskBleBatchEvent) => void,
  ): Promise<PluginListenerHandle>;
}

type HardwareListener = (event: KioskHardwareEvent) => void;

/**
 * Browser fallback for the native kiosk bridge.
 *
 * Screen wake and brightness belong to the native display, so the web side
 * deliberately treats them as successful no-ops. The alarm still works in a
 * browser through a quiet Web Audio chime, which also makes the kiosk useful
 * during development without pretending that native-only hardware exists.
 */
export class KioskHardwareWeb implements KioskHardwarePlugin {
  private readonly listeners = new Set<HardwareListener>();
  private readonly activeAlarmIds = new Set<string>();
  private keepScreenOn = false;
  private brightness = -1;
  private ducking = false;
  private duckGain = 1;
  private alarmContext: AudioContext | null = null;
  private alarmSources = new Set<OscillatorNode>();
  private alarmTimer: number | null = null;
  private readonly bleListeners = new Set<(ev: KioskBleBatchEvent) => void>();

  async wakeScreen(): Promise<void> {
    // Native-only. A successful no-op is preferable to a browser exception.
  }

  async setKeepScreenOn(opts: { enabled: boolean }): Promise<void> {
    this.keepScreenOn = Boolean(opts.enabled);
  }

  async setBrightness(opts: { level: number }): Promise<void> {
    const level = Number(opts.level);
    if (!Number.isFinite(level)) return;
    if (level === -1) {
      this.brightness = -1;
      return;
    }
    this.brightness = Math.max(0.05, Math.min(1, level));
  }

  async setDucking(opts: { active: boolean; gain?: number }): Promise<void> {
    this.ducking = Boolean(opts.active);
    if (typeof opts.gain === 'number' && Number.isFinite(opts.gain)) {
      this.duckGain = Math.max(0, Math.min(1, opts.gain));
    }
  }

  async startBleScan(): Promise<{
    running: boolean;
    supported: boolean;
  }> {
    // BLE scanning is native-only; the web fallback reports it unsupported.
    return { running: false, supported: false };
  }

  async stopBleScan(): Promise<{ running: boolean; supported: boolean }> {
    return { running: false, supported: false };
  }

  async getBleScanStatus(): Promise<{ running: boolean; supported: boolean }> {
    return { running: false, supported: false };
  }

  async startAlarmRing(opts: {
    timerId: string;
    title: string;
    kind: 'alarm' | 'timer';
    labels?: string[];
  }): Promise<void> {
    const timerId = opts.timerId.trim();
    if (!timerId) return;
    void opts.labels;
    this.activeAlarmIds.add(timerId);
    this.ensureAlarmChime();
  }

  async stopAlarmRing(opts?: { timerId?: string; broadcastStop?: boolean }): Promise<void> {
    const timerId = opts?.timerId?.trim();
    if (timerId) {
      if (!this.activeAlarmIds.has(timerId)) return;
      this.activeAlarmIds.delete(timerId);
    } else {
      this.activeAlarmIds.clear();
    }

    if (this.activeAlarmIds.size === 0) this.stopAlarmChime();
    this.emit({ type: 'alarm_stopped', timerId });
  }

  async configureArbitration(opts: {
    node: string;
    meshKeyB64?: string;
    kioskPort?: number;
    hmaPort?: number;
  }): Promise<void> {
    void opts;
    // Native-only. No credentials are retained or logged by the web fallback.
  }

  async getHardwareState(): Promise<{
    muted: boolean;
    volume: number;
    privacySwitchSupported: boolean;
    wakeWordModelReady: boolean;
  }> {
    return {
      muted: false,
      volume: 1,
      privacySwitchSupported: false,
      wakeWordModelReady: false,
    };
  }

  /** Inspect the web fallback's tracked settings without exposing a native API. */
  getFallbackState(): {
    keepScreenOn: boolean;
    brightness: number;
    ducking: boolean;
    duckGain: number;
  } {
    return {
      keepScreenOn: this.keepScreenOn,
      brightness: this.brightness,
      ducking: this.ducking,
      duckGain: this.duckGain,
    };
  }

  async addListener(
    eventName: 'hardware',
    listener: HardwareListener,
  ): Promise<PluginListenerHandle>;
  async addListener(
    eventName: 'kioskBleBatch',
    listener: (ev: KioskBleBatchEvent) => void,
  ): Promise<PluginListenerHandle>;
  // `any` is intentional here: the implementation signature must be a common
  // supertype of the two overloads' listener param types for overload
  // compatibility (TS2394). Callers are typed by the overloads above.
  async addListener(
    eventName: string,
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    listener: (ev: any) => void,
  ): Promise<PluginListenerHandle> {
    if (eventName === 'kioskBleBatch') {
      this.bleListeners.add(listener as (ev: KioskBleBatchEvent) => void);
    } else {
      this.listeners.add(listener as HardwareListener);
    }
    return {
      remove: async () => {
        if (eventName === 'kioskBleBatch') {
          this.bleListeners.delete(listener as (ev: KioskBleBatchEvent) => void);
        } else {
          this.listeners.delete(listener as HardwareListener);
        }
      },
    };
  }

  private emit(event: KioskHardwareEvent): void {
    for (const listener of [...this.listeners]) {
      try {
        listener(event);
      } catch {
        // A broken UI listener must not stop the hardware bridge.
      }
    }
  }

  private ensureAlarmChime(): void {
    if (this.alarmTimer !== null) return;

    const playChime = () => {
      try {
        const Ctx = window.AudioContext
          ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
        if (!Ctx) return;
        if (!this.alarmContext || this.alarmContext.state === 'closed') {
          this.alarmContext = new Ctx();
        }
        const context = this.alarmContext;
        void Promise.resolve(context.resume?.()).catch(() => undefined);
        const now = context.currentTime;
        [659.25, 783.99].forEach((frequency, index) => {
          const oscillator = context.createOscillator();
          const gain = context.createGain();
          const startsAt = now + index * 0.16;
          oscillator.type = 'sine';
          oscillator.frequency.setValueAtTime(frequency, startsAt);
          gain.gain.setValueAtTime(0.0001, startsAt);
          gain.gain.exponentialRampToValueAtTime(0.12, startsAt + 0.025);
          gain.gain.exponentialRampToValueAtTime(0.0001, startsAt + 0.14);
          oscillator.connect(gain);
          gain.connect(context.destination);
          this.alarmSources.add(oscillator);
          oscillator.onended = () => {
            this.alarmSources.delete(oscillator);
            try {
              oscillator.disconnect();
              gain.disconnect();
            } catch {
              // The context may already have closed.
            }
          };
          oscillator.start(startsAt);
          oscillator.stop(startsAt + 0.15);
        });
      } catch {
        // Audio is a fallback nicety; the visual alarm remains visible.
      }
    };

    playChime();
    this.alarmTimer = window.setInterval(playChime, 2_000);
  }

  private stopAlarmChime(): void {
    if (this.alarmTimer !== null) {
      window.clearInterval(this.alarmTimer);
      this.alarmTimer = null;
    }
    for (const source of this.alarmSources) {
      try {
        source.stop();
      } catch {
        // The oscillator may have ended already.
      }
      try {
        source.disconnect();
      } catch {
        // The context may already have closed.
      }
    }
    this.alarmSources.clear();
    const context = this.alarmContext;
    this.alarmContext = null;
    if (context) {
      void Promise.resolve(context.close()).catch(() => undefined);
    }
  }
}

/** Native kiosk hardware bridge, with a complete browser fallback. */
export const KioskHardware = registerPlugin<KioskHardwarePlugin>('KioskHardware', {
  web: () => new KioskHardwareWeb(),
});

export default KioskHardware;
