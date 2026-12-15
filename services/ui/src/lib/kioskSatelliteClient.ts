import { directRequestConfig } from '../services/api';
import { storageGetSync } from './storage';
import { type PluginListenerHandle } from '@capacitor/core';
import KioskHardware, { type KioskBleBatchItem } from '../plugins/kioskHardware';

/** The assistant state shared with the Home Hub satellite. */
export type KioskAssistState = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface KioskAnnounceCommand {
  message: string;
  media_id: string;
  preannounce: boolean;
}

export interface KioskStartConversationCommand {
  start_message: string;
  preannounce: boolean;
}

export interface KioskTimerEventCommand {
  event: 'started' | 'updated' | 'cancelled' | 'finished';
  timer_id: string;
  name: string;
  total_seconds: number;
  seconds_left: number;
  is_active: boolean;
  all?: boolean;
}

export interface KioskStartDropInCommand {
  target: string;
  target_kind: 'echo' | 'family' | 'kiosk' | string;
  room: string;
}

export interface KioskEndDropInCommand {
  target?: string;
  room?: string;
}

export interface KioskTimerStopAllCommand {
  from?: string;
}

export interface KioskDuckCommand {
  active: boolean;
  from?: string;
}

export interface KioskSatelliteState {
  assist_state: KioskAssistState;
  dnd: boolean;
  muted: boolean;
  drop_in_state: string | null;
  drop_in_with: string | null;
}

export interface KioskSatelliteClientOptions {
  /** Stable node id used by Home Hub to address this kiosk. */
  node: string;
  /** Human-readable room/device name shown to the household. */
  name: string;
  /** Optional room/area label. */
  area?: string;
  /** Sendspin/Music Assistant client id, when this kiosk exposes one. */
  sendspinClientId?: string;
  /** API key used in the WebSocket query string. */
  token?: string;
  /** Alias for token, useful when the caller already calls it an API key. */
  apiKey?: string;
  /** Override the API origin (primarily for tests and kiosk deployments). */
  baseUrl?: string;

  onAnnounce?: (command: KioskAnnounceCommand) => void;
  onStartConversation?: (command: KioskStartConversationCommand) => void;
  onTimerEvent?: (command: KioskTimerEventCommand) => void;
  onSetDnd?: (enabled: boolean) => void;
  onSetMute?: (muted: boolean) => void;
  onStartDropIn?: (command: KioskStartDropInCommand) => void;
  onEndDropIn?: (command: KioskEndDropInCommand) => void;
  onTimerStopAll?: (command: KioskTimerStopAllCommand) => void;
  onDuck?: (command: KioskDuckCommand) => void;
  onOpen?: () => void;
  onClose?: () => void;
  onError?: (error: Error) => void;
}

export type KioskSatelliteConnectionState =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'disconnected';

const KIOSK_SATELLITE_PATH = '/api/homehub/kiosk/ws';
const HEARTBEAT_INTERVAL_MS = 25_000;
const RECONNECT_BASE_MS = 1_000;
const RECONNECT_MAX_MS = 30_000;

const CAPABILITIES = ['wake', 'timers', 'announce', 'drop_in', 'video_call'] as const;

function toWsUrl(baseUrl: string): string {
  if (baseUrl.startsWith('https://')) return `wss://${baseUrl.slice(8)}`;
  if (baseUrl.startsWith('http://')) return `ws://${baseUrl.slice(7)}`;
  return baseUrl;
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function asBoolean(value: unknown, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

/**
 * Persistent Home Hub Kiosk Satellite WebSocket client.
 *
 * The browser WebSocket API cannot send an Authorization header, so the API
 * key is carried in the query string exactly as the Echo Drop-In client does.
 * The key is never included in errors or log messages.
 */
export class KioskSatelliteClient {
  private readonly options: KioskSatelliteClientOptions;
  private readonly token: string;
  private readonly baseUrl: string;

  private ws: WebSocket | null = null;
  private heartbeatTimer: number | null = null;
  private reconnectTimer: number | null = null;
  private reconnectAttempt = 0;
  private shouldRun = false;
  private state: KioskSatelliteConnectionState = 'idle';
  private capabilities: string[] = [...CAPABILITIES];
  private bleScanActive = false;
  private bleListener: PluginListenerHandle | null = null;

  constructor(options: KioskSatelliteClientOptions) {
    this.options = options;
    this.token = options.token ?? options.apiKey ?? storageGetSync('jarvis_api_key') ?? '';
    this.baseUrl = options.baseUrl ?? directRequestConfig().baseURL;
  }

  getState(): KioskSatelliteConnectionState {
    return this.state;
  }

  isConnected(): boolean {
    return this.state === 'connected';
  }

  /** Open the socket. Calling connect again while connected is harmless. */
  connect(): void {
    this.shouldRun = true;
    if (
      this.ws
      && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    this.clearReconnectTimer();
    this.openSocket();
  }

  /** Close the socket and stop reconnecting/heartbeats. */
  disconnect(): void {
    this.shouldRun = false;
    this.clearReconnectTimer();
    this.stopHeartbeat();
    this.state = 'disconnected';
    const socket = this.ws;
    this.ws = null;
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onerror = null;
      socket.onclose = null;
      try {
        if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
          socket.close(1000, 'kiosk client disconnected');
        }
      } catch {
        // The socket may already be closed.
      }
    }
    this.options.onClose?.();
    // Stop BLE scanning and drop the batch listener on teardown.
    if (this.bleListener) {
      try {
        this.bleListener.remove();
      } catch {
        // Ignore.
      }
      this.bleListener = null;
    }
    void KioskHardware.stopBleScan();
    this.bleScanActive = false;
  }

  /** Share the kiosk's visible state with Home Hub. */
  sendState(state: KioskSatelliteState): void {
    this.send({
      type: 'state',
      assist_state: state.assist_state,
      dnd: state.dnd,
      muted: state.muted,
      drop_in_state: state.drop_in_state,
      drop_in_with: state.drop_in_with,
    });
  }

  /** Ask the hub to stop every timer/alarm owned by this kiosk. */
  sendTimerStopAll(): void {
    this.send({ type: 'timer_stop_all' });
  }

  /** Tell peer satellites whether local media should be ducked. */
  sendDuck(active: boolean): void {
    this.send({ type: 'duck', active });
  }

  /** Start the native BLE scanner on Android kiosks, best-effort. */
  private async initBleScan(): Promise<void> {
    try {
      const status = await KioskHardware.startBleScan();
      if (status.supported && !this.bleScanActive) {
        this.bleScanActive = true;
        if (!this.capabilities.includes('ble_scan')) {
          this.capabilities.push('ble_scan');
        }
        // Re-announce so the hub registers the kiosk as a BLE scanner.
        this.sendHello();
        this.bleListener = await KioskHardware.addListener('kioskBleBatch', (ev) => {
          this.sendBleBatch(ev.items);
        });
      }
    } catch {
      // Permission not granted or Bluetooth off: keep the voice kiosk running
      // normally without surfacing errors to the person.
    }
  }

  /** Send a BLE advertisement batch to the hub over the WS. */
  sendBleBatch(items: KioskBleBatchItem[]): void {
    if (!items || items.length === 0) return;
    this.send({ type: 'ble_adv', items });
  }

  /** Update the capabilities announced to the hub (re-sends hello when connected). */
  setCapabilities(capabilities: string[]): void {
    this.capabilities = [...capabilities];
    if (this.isConnected()) this.sendHello();
  }

  private openSocket(): void {
    this.state = this.reconnectAttempt === 0 ? 'connecting' : 'reconnecting';
    let socket: WebSocket;
    try {
      const url = `${toWsUrl(this.baseUrl)}${KIOSK_SATELLITE_PATH}`
        + `?token=${encodeURIComponent(this.token)}`;
      socket = new WebSocket(url);
    } catch (error) {
      const failure = error instanceof Error ? error : new Error(String(error));
      this.options.onError?.(failure);
      this.scheduleReconnect();
      return;
    }

    this.ws = socket;
    socket.onopen = () => {
      if (this.ws !== socket) return;
      this.state = 'connected';
      this.reconnectAttempt = 0;
      this.sendHello();
      this.startHeartbeat();
      this.options.onOpen?.();
      // Native Android kiosks double as room BLE listeners; web/browsers report
      // unsupported and the voice kiosk keeps running unchanged.
      this.initBleScan();
    };

    socket.onmessage = (event: MessageEvent) => {
      if (this.ws !== socket) return;
      this.handleMessage(event.data);
    };

    socket.onerror = () => {
      if (this.ws !== socket) return;
      this.options.onError?.(new Error('Kiosk satellite WebSocket error'));
    };

    socket.onclose = () => {
      if (this.ws !== socket) return;
      this.ws = null;
      this.stopHeartbeat();
      if (!this.shouldRun) {
        this.state = 'disconnected';
        return;
      }
      this.state = 'reconnecting';
      this.options.onClose?.();
      this.scheduleReconnect();
    };
  }

  private sendHello(): void {
    this.send({
      type: 'hello',
      node: this.options.node,
      name: this.options.name,
      area: this.options.area ?? '',
      sendspin_client_id: this.options.sendspinClientId ?? '',
      capabilities: [...this.capabilities],
    });
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    this.heartbeatTimer = window.setInterval(() => {
      this.send({ type: 'ping' });
    }, HEARTBEAT_INTERVAL_MS);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      window.clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (!this.shouldRun || this.reconnectTimer !== null) return;
    const delay = Math.min(
      RECONNECT_MAX_MS,
      RECONNECT_BASE_MS * (2 ** this.reconnectAttempt),
    );
    this.reconnectAttempt += 1;
    this.state = 'reconnecting';
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      if (this.shouldRun) this.openSocket();
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private send(payload: Record<string, unknown>): void {
    const socket = this.ws;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    try {
      socket.send(JSON.stringify(payload));
    } catch {
      // The close handler owns reconnection; a failed send must not expose data.
    }
  }

  private handleMessage(raw: unknown): void {
    if (typeof raw !== 'string') return;
    let message: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object') return;
      message = parsed as Record<string, unknown>;
    } catch {
      return;
    }

    switch (asString(message.type)) {
      case 'announce':
        this.options.onAnnounce?.({
          message: asString(message.message),
          media_id: asString(message.media_id),
          preannounce: asBoolean(message.preannounce),
        });
        break;
      case 'start_conversation':
        this.options.onStartConversation?.({
          start_message: asString(message.start_message),
          preannounce: asBoolean(message.preannounce),
        });
        break;
      case 'timer_event': {
        const event = asString(message.event);
        if (
          event !== 'started'
          && event !== 'updated'
          && event !== 'cancelled'
          && event !== 'finished'
        ) {
          break;
        }
        this.options.onTimerEvent?.({
          event,
          timer_id: asString(message.timer_id),
          name: asString(message.name),
          total_seconds: asNumber(message.total_seconds),
          seconds_left: asNumber(message.seconds_left),
          is_active: asBoolean(message.is_active),
          all: typeof message.all === 'boolean' ? message.all : undefined,
        });
        break;
      }
      case 'set_dnd':
        this.options.onSetDnd?.(asBoolean(message.enabled));
        break;
      case 'set_mute':
        this.options.onSetMute?.(asBoolean(message.muted));
        break;
      case 'start_drop_in':
        this.options.onStartDropIn?.({
          target: asString(message.target),
          target_kind: asString(message.target_kind),
          room: asString(message.room),
        });
        break;
      case 'end_drop_in':
        this.options.onEndDropIn?.({
          target: typeof message.target === 'string' ? message.target : undefined,
          room: typeof message.room === 'string' ? message.room : undefined,
        });
        break;
      case 'timer_stop_all':
        this.options.onTimerStopAll?.({
          from: typeof message.from === 'string' ? message.from : undefined,
        });
        break;
      case 'duck':
        this.options.onDuck?.({
          active: asBoolean(message.active),
          from: typeof message.from === 'string' ? message.from : undefined,
        });
        break;
      default:
        break;
    }
  }
}

export default KioskSatelliteClient;
