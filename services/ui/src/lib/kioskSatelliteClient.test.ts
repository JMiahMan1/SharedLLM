import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  KioskSatelliteClient,
  type KioskAnnounceCommand,
  type KioskStartDropInCommand,
  type KioskTimerEventCommand,
} from './kioskSatelliteClient';

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];

  readonly url: string;
  readyState = MockWebSocket.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  sent: string[] = [];

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string | ArrayBuffer | Blob | ArrayBufferView): void {
    this.sent.push(String(data));
  }

  close(code = 1000, reason = ''): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close', { code, reason }));
  }

  open(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  message(payload: Record<string, unknown>): void {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
  }

  simulateClose(code = 1006): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close', { code, reason: '' }));
  }
}

const originalWebSocket = globalThis.WebSocket;

beforeEach(() => {
  MockWebSocket.instances = [];
  vi.stubGlobal('WebSocket', MockWebSocket as unknown as typeof WebSocket);
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.stubGlobal('WebSocket', originalWebSocket);
});

describe('KioskSatelliteClient', () => {
  it('sends the hello handshake when the socket opens', () => {
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      area: 'Kitchen',
      sendspinClientId: 'sendspin-1',
      token: 'api-key',
      baseUrl: 'https://jarvis.example.com',
    });

    client.connect();
    const socket = MockWebSocket.instances[0];
    expect(socket.url).toBe('wss://jarvis.example.com/api/homehub/kiosk/ws?token=api-key');

    socket.open();
    expect(JSON.parse(socket.sent[0])).toEqual({
      type: 'hello',
      node: 'crown',
      name: 'Kitchen Show',
      area: 'Kitchen',
      sendspin_client_id: 'sendspin-1',
      capabilities: ['wake', 'timers', 'announce', 'drop_in', 'video_call'],
    });
  });

  it('dispatches timer, announcement and Drop-In commands through typed callbacks', () => {
    const onTimerEvent = vi.fn<(command: KioskTimerEventCommand) => void>();
    const onAnnounce = vi.fn<(command: KioskAnnounceCommand) => void>();
    const onSetDnd = vi.fn<(enabled: boolean) => void>();
    const onStartDropIn = vi.fn<(command: KioskStartDropInCommand) => void>();
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
      onTimerEvent,
      onAnnounce,
      onSetDnd,
      onStartDropIn,
    });

    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();

    socket.message({
      type: 'timer_event',
      event: 'finished',
      timer_id: 'timer-7',
      name: 'Tea',
      total_seconds: 300,
      seconds_left: 0,
      is_active: false,
      all: false,
    });
    socket.message({
      type: 'announce',
      message: 'Dinner is ready',
      media_id: 'media-1',
      preannounce: true,
    });
    socket.message({ type: 'set_dnd', enabled: true });
    socket.message({
      type: 'start_drop_in',
      target: 'echo-node',
      target_kind: 'echo',
      room: 'living-room',
    });

    expect(onTimerEvent).toHaveBeenCalledWith({
      event: 'finished',
      timer_id: 'timer-7',
      name: 'Tea',
      total_seconds: 300,
      seconds_left: 0,
      is_active: false,
      all: false,
    });
    expect(onAnnounce).toHaveBeenCalledWith({
      message: 'Dinner is ready',
      media_id: 'media-1',
      preannounce: true,
    });
    expect(onSetDnd).toHaveBeenCalledWith(true);
    expect(onStartDropIn).toHaveBeenCalledWith({
      target: 'echo-node',
      target_kind: 'echo',
      room: 'living-room',
    });
  });

  it('sends timer-stop-all and kiosk state frames', () => {
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();

    client.sendTimerStopAll();
    client.sendState({
      assist_state: 'listening',
      dnd: true,
      muted: false,
      drop_in_state: 'connected',
      drop_in_with: 'Echo Office',
    });

    expect(JSON.parse(socket.sent[1])).toEqual({ type: 'timer_stop_all' });
    expect(JSON.parse(socket.sent[2])).toEqual({
      type: 'state',
      assist_state: 'listening',
      dnd: true,
      muted: false,
      drop_in_state: 'connected',
      drop_in_with: 'Echo Office',
    });
  });

  it('reconnects after one second and keeps the client alive', () => {
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const first = MockWebSocket.instances[0];
    first.open();

    first.simulateClose?.();
    expect(MockWebSocket.instances).toHaveLength(1);

    vi.advanceTimersByTime(1_000);
    expect(MockWebSocket.instances).toHaveLength(2);
    expect(MockWebSocket.instances[1].url).toContain('/api/homehub/kiosk/ws?token=api-key');
  });
});
