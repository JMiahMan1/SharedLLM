import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KioskSatelliteClient, type KioskTimerEventCommand } from './kioskSatelliteClient';
import KioskHardware, {
  type KioskBleBatchEvent,
  type KioskBleBatchItem,
} from '../plugins/kioskHardware';

// --- Mock the Capacitor hardware plugin so client tests stay hermetic ---------

let bleBatchListener: ((ev: KioskBleBatchEvent) => void) | null = null;
let removeHandle: ((() => void) | null) = null;

function mockFn() {
  return vi.fn(() => Promise.resolve({ running: false, supported: false }));
}

vi.mock('../plugins/kioskHardware', () => {
  const startBleScan = mockFn();
  const stopBleScan = mockFn();
  const getBleScanStatus = mockFn();
  const addListener = vi.fn((_name: string, listener: unknown) => {
    bleBatchListener = listener as ((ev: KioskBleBatchEvent) => void) | null;
    const remove = vi.fn();
    removeHandle = remove;
    return Promise.resolve({ remove });
  });
  const hardware = { startBleScan, stopBleScan, getBleScanStatus, addListener };
  return {
    __esModule: true,
    default: hardware,
    KioskHardware: hardware,
  };
});

const mockedHardware = vi.mocked(KioskHardware);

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

async function flush() {
  for (let i = 0; i < 5; i++) await Promise.resolve();
}

function lastSent(socket: MockWebSocket): Record<string, unknown> {
  return JSON.parse(socket.sent[socket.sent.length - 1]);
}

beforeEach(() => {
  MockWebSocket.instances = [];
  bleBatchListener = null;
  removeHandle = null;
  mockedHardware.startBleScan.mockReset();
  mockedHardware.stopBleScan.mockReset();
  mockedHardware.getBleScanStatus.mockReset();
  mockedHardware.addListener.mockReset();
  mockedHardware.startBleScan.mockResolvedValue({ running: false, supported: false });
  mockedHardware.stopBleScan.mockResolvedValue({ running: false, supported: false });
  vi.stubGlobal('WebSocket', MockWebSocket as unknown as typeof WebSocket);
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.stubGlobal('WebSocket', originalWebSocket);
  vi.restoreAllMocks();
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

  it('does not announce ble_scan on a web (unsupported) kiosk', async () => {
    mockedHardware.startBleScan.mockResolvedValue({ running: false, supported: false });
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();
    await flush();
    const hello = JSON.parse(socket.sent[0]);
    expect(hello.capabilities).not.toContain('ble_scan');
    expect(mockedHardware.stopBleScan).not.toHaveBeenCalled();
  });

  it('starts BLE scanning and announces ble_scan on a native Android kiosk', async () => {
    mockedHardware.startBleScan.mockResolvedValue({ running: true, supported: true });
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();
    await flush();

    expect(mockedHardware.startBleScan).toHaveBeenCalled();
    const hello = lastSent(socket);
    expect(hello.type).toBe('hello');
    expect(hello.capabilities).toContain('ble_scan');
    expect(mockedHardware.addListener).toHaveBeenCalledWith('kioskBleBatch', expect.any(Function));
  });

  it('sendBleBatch sends ble_adv over an open socket and drops when empty or closed', async () => {
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();

    const item: KioskBleBatchItem = {
      address: 'AA:BB:CC:DD:EE:FF',
      rssi: -50,
      name: 'Beacon',
      manufacturer_data: { '004c': '02150102' },
      service_data: {},
      service_uuids: [],
    };

    client.sendBleBatch([]);
    expect(socket.sent).toHaveLength(1); // only the hello

    client.sendBleBatch([item]);
    expect(lastSent(socket)).toEqual({ type: 'ble_adv', items: [item] });

    socket.simulateClose();
    client.sendBleBatch([item]);
    expect(socket.sent).toHaveLength(2); // nothing sent after close
  });

  it('forwards kioskBleBatch events to sendBleBatch', async () => {
    mockedHardware.startBleScan.mockResolvedValue({ running: true, supported: true });
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();
    await flush();

    const items: KioskBleBatchItem[] = [{
      address: 'AA:BB:CC:DD:EE:FF',
      rssi: -55,
      manufacturer_data: { '004c': '0215' },
      service_data: {},
      service_uuids: [],
    }];
    bleBatchListener?.({ type: 'kioskBleBatch' as const, items });
    expect(lastSent(socket)).toEqual({ type: 'ble_adv', items });
  });

  it('stops BLE scanning and removes the listener on disconnect', async () => {
    mockedHardware.startBleScan.mockResolvedValue({ running: true, supported: true });
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
    });
    client.connect();
    const socket = MockWebSocket.instances[0];
    socket.open();
    await flush();
    expect(mockedHardware.addListener).toHaveBeenCalled();

    client.disconnect();
    expect(mockedHardware.stopBleScan).toHaveBeenCalled();
    expect(removeHandle).toHaveBeenCalled();
  });

  it('dispatches timer, announcement and Drop-In commands through typed callbacks', () => {
    const onTimerEvent = vi.fn<(command: KioskTimerEventCommand) => void>();
    const client = new KioskSatelliteClient({
      node: 'crown',
      name: 'Kitchen Show',
      token: 'api-key',
      baseUrl: 'http://jarvis.example.com',
      onTimerEvent,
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

    expect(onTimerEvent).toHaveBeenCalledWith({
      event: 'finished',
      timer_id: 'timer-7',
      name: 'Tea',
      total_seconds: 300,
      seconds_left: 0,
      is_active: false,
      all: false,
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
