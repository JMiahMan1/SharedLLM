import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { CallProvider } from '../context/CallContext';

/**
 * A phone that joined someone else's call never stays in an empty room with its microphone open:
 * a Drop In whose caller has gone leaves at once (and rings nobody), and once everyone else has left
 * a call the phone hangs up after a short wait.
 *
 * After an explicit hangup (peer sent "leave"), the app ends the call ~1.5 s later.
 * After a lost connection (peer dropped without "leave"), the app waits 15 s showing
 * "Reconnecting to <name>", so a brief network change (Wi-Fi to mobile) can recover.
 */

const native = vi.hoisted(() => ({
  onJoin: null as null | ((room: string, name: string) => void),
  ended: vi.fn(),
}));

vi.mock('../lib/dropIn', () => ({
  listenForDropIn: (onJoin: (room: string, name: string) => void) => {
    native.onJoin = onJoin;
    return () => {};
  },
  reportDropInEnded: native.ended,
  reportDropInJoined: vi.fn(),
  nativeDropInStatus: () => Promise.resolve({ overOtherApps: true }),
}));

const rang = vi.hoisted(() => ({ calls: [] as string[], signedIn: false }));
vi.mock('../services/api', async (original) => {
  const real = await original<typeof import('../services/api')>();
  return {
    ...real,
    api: {
      ...real.api,
      ringCall: (room: string) => { rang.calls.push(room); return Promise.resolve({ ringing: [] }); },
      getCallList: () => Promise.resolve({ calls: [], deviceDropIn: true }),
      getFamilyDirectory: () => Promise.resolve([]),
      getMe: () => { rang.signedIn = true; return Promise.resolve({ username: 'mom', is_admin: true }); },
    },
  };
});

class FakeSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static last: FakeSocket | null = null;
  static welcomePeers: unknown[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;
  readyState = 0;
  closed = false;
  sent: string[] = [];
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeSocket.last = this;
    setTimeout(() => {
      this.readyState = 1;
      this.onopen?.();
      this.receive({ type: 'welcome', self: { id: 'me' }, peers: FakeSocket.welcomePeers, ice_servers: [], room: 'room-1' });
    }, 0);
  }
  receive(message: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  send(data: string) { this.sent.push(data); }
  close() { this.closed = true; this.readyState = 3; }
}

class FakePeerConnection {
  signalingState = 'stable';
  connectionState = 'new';
  localDescription = null;
  onicecandidate = null;
  ontrack = null;
  onnegotiationneeded = null;
  onconnectionstatechange = null;
  addTrack() { return {}; }
  getSenders() { return []; }
  getTransceivers() { return []; }
  addTransceiver() { return {}; }
  setLocalDescription() { return Promise.resolve(); }
  setRemoteDescription() { return Promise.resolve(); }
  addIceCandidate() { return Promise.resolve(); }
  close() {}
}

function renderCalls() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <AuthProvider>
          <CallProvider><div /></CallProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('a phone never stays alone in a call it did not start', () => {
  beforeEach(() => {
    FakeSocket.last = null;
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'mom', is_admin: true }));
    rang.calls = [];
    rang.signedIn = false;
    native.ended.mockReset();
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('RTCPeerConnection', FakePeerConnection);
    const track = { stop: vi.fn(), enabled: true, kind: 'audio' };
    const stream = { getTracks: () => [track], getAudioTracks: () => [track], getVideoTracks: () => [] };
    const devices = navigator.mediaDevices as unknown as Record<string, unknown> | undefined;
    if (devices) devices.getUserMedia = vi.fn().mockResolvedValue(stream);
    else Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: vi.fn().mockResolvedValue(stream) } });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    localStorage.clear();
  });

  it('leaves a Drop In at once when its caller has already gone, ringing nobody', async () => {
    FakeSocket.welcomePeers = [];
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });  // the session is in place
    act(() => native.onJoin?.('room-1', 'Dad'));
    await waitFor(() => expect(FakeSocket.last?.closed).toBe(true));
    expect(rang.calls).toEqual([]);
  });

  it('ends promptly (~1.5 s) after the other party explicitly hangs up (reason=hangup)', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    act(() => native.onJoin?.('room-1', 'Dad'));
    await waitFor(() => expect(FakeSocket.last?.sent.length).toBeGreaterThan(0));
    vi.useFakeTimers();
    // Peer explicitly hung up: sent "leave" before closing, so reason="hangup"
    act(() => FakeSocket.last?.receive({ type: 'peer-left', from: 'dad-1', id: 'dad-1', reason: 'hangup' }));
    expect(FakeSocket.last?.closed).toBe(false);
    // After ~1.5 s the call should end
    await act(async () => { vi.advanceTimersByTime(1_500); });
    expect(FakeSocket.last?.closed).toBe(true);
  });

  it('waits 15 s showing "Reconnecting" after the other party loses connection (reason=lost)', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    act(() => native.onJoin?.('room-1', 'Dad'));
    await waitFor(() => expect(FakeSocket.last?.sent.length).toBeGreaterThan(0));
    vi.useFakeTimers();
    // Peer lost connection: no "leave" sent, so reason="lost"
    act(() => FakeSocket.last?.receive({ type: 'peer-left', from: 'dad-1', id: 'dad-1', reason: 'lost' }));
    expect(FakeSocket.last?.closed).toBe(false);
    // After 1.5 s the call should still be open (reconnecting)
    await act(async () => { vi.advanceTimersByTime(1_500); });
    expect(FakeSocket.last?.closed).toBe(false);
    // After 10 s still open
    await act(async () => { vi.advanceTimersByTime(10_000); });
    expect(FakeSocket.last?.closed).toBe(false);
    // After 15 s total, the call ends
    await act(async () => { vi.advanceTimersByTime(3_500); });
    expect(FakeSocket.last?.closed).toBe(true);
  });

  it('treats older clients that send no reason as lost (15 s wait)', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    act(() => native.onJoin?.('room-1', 'Dad'));
    await waitFor(() => expect(FakeSocket.last?.sent.length).toBeGreaterThan(0));
    vi.useFakeTimers();
    // Older client: no reason field at all
    act(() => FakeSocket.last?.receive({ type: 'peer-left', from: 'dad-1', id: 'dad-1' }));
    expect(FakeSocket.last?.closed).toBe(false);
    await act(async () => { vi.advanceTimersByTime(1_500); });
    expect(FakeSocket.last?.closed).toBe(false);
    await act(async () => { vi.advanceTimersByTime(13_500); });
    expect(FakeSocket.last?.closed).toBe(true);
  });

  it('does not end the call if the peer reconnects within 6 s (comes back after lost)', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    act(() => native.onJoin?.('room-1', 'Dad'));
    await waitFor(() => expect(FakeSocket.last?.sent.length).toBeGreaterThan(0));
    vi.useFakeTimers();
    // Peer lost connection
    act(() => FakeSocket.last?.receive({ type: 'peer-left', from: 'dad-1', id: 'dad-1', reason: 'lost' }));
    expect(FakeSocket.last?.closed).toBe(false);
    // Wait 6 s (peer comes back)
    await act(async () => { vi.advanceTimersByTime(6_000); });
    expect(FakeSocket.last?.closed).toBe(false);
    // Simulate peer rejoining (new peer-joined message)
    act(() => FakeSocket.last?.receive({ type: 'peer-joined', from: 'dad-2', id: 'dad-2', peer: { id: 'dad-2', username: 'dad', name: 'Dad', muted: false, camera: false } }));
    // Call should still be alive
    expect(FakeSocket.last?.closed).toBe(false);
    // Advance past the 15 s mark - call should still be alive because peer rejoined
    await act(async () => { vi.advanceTimersByTime(10_000); });
    expect(FakeSocket.last?.closed).toBe(false);
  });
});
