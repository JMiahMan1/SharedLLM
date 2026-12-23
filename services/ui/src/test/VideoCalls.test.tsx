import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useEffect } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../context/AuthContext';
import { CallProvider, useCall } from '../context/CallContext';

/**
 * Video calls: one started as video rings as video with the camera on; a video Drop In shows the
 * camera only on a device switched to "camera on for a video Drop In", and connects with the
 * microphone alone everywhere else.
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

const rang = vi.hoisted(() => ({
  calls: [] as { room: string; video?: boolean }[],
  signedIn: false,
  list: [] as unknown[],
  videoDropIn: false,
  directory: [] as { username: string; display_name: string; nextcloud_user: string | null; avatar: string | null }[],
}));
vi.mock('../services/api', async (original) => {
  const real = await original<typeof import('../services/api')>();
  return {
    ...real,
    api: {
      ...real.api,
      ringCall: (room: string, opts: { video?: boolean } = {}) => {
        rang.calls.push({ room, video: opts.video });
        return Promise.resolve({ ringing: ['dad'] });
      },
      getCallList: () => Promise.resolve({ calls: rang.list, deviceDropIn: true, deviceDropInVideo: rang.videoDropIn }),
      getFamilyDirectory: () => Promise.resolve(rang.directory),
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

/** A sender as the call code uses it: it carries a track and can replace it. */
class FakeSender {
  track: unknown;
  replaceTrackCalls: unknown[] = [];
  constructor(track: unknown) { this.track = track; }
  replaceTrack(next: unknown): Promise<void> {
    this.replaceTrackCalls.push(next);
    this.track = next;
    return Promise.resolve();
  }
}

class FakePeerConnection {
  signalingState = 'stable';
  connectionState: RTCPeerConnectionState = 'new';
  localDescription = null;
  onicecandidate = null;
  ontrack: ((event: unknown) => void) | null = null;
  onnegotiationneeded = null;
  onconnectionstatechange: (() => void) | null = null;
  senders: FakeSender[] = [];
  static instances: FakePeerConnection[] = [];
  static stats: Record<string, unknown>[] = [];
  constructor() { FakePeerConnection.instances.push(this); }
  addTrack(track: unknown) { const sender = new FakeSender(track); this.senders.push(sender); return sender; }
  getSenders() { return this.senders; }
  removeTrack(sender: FakeSender) { this.senders = this.senders.filter((s) => s !== sender); }
  getTransceivers() { return []; }
  addTransceiver() { return {}; }
  setLocalDescription() { return Promise.resolve(); }
  setRemoteDescription() { return Promise.resolve(); }
  addIceCandidate() { return Promise.resolve(); }
  getStats() {
    const entries = FakePeerConnection.stats;
    return Promise.resolve({
      forEach: (cb: (value: unknown) => void) => entries.forEach(cb),
      values: () => entries.values(),
    });
  }
  close() {}
  setConnectionState(state: RTCPeerConnectionState) {
    this.connectionState = state;
    this.onconnectionstatechange?.();
  }
}



/** A track as a browser's behaves: it can be stopped, and may report its settings. */
type FakeTrack = { kind: string; stop: () => void; enabled: boolean; getSettings?: () => { deviceId?: string } };

/** A media stream as a browser's behaves: tracks can be added and listed by kind. */
class FakeStream {
  tracks: FakeTrack[];
  constructor(tracks: FakeTrack[] = []) { this.tracks = [...tracks]; }
  addTrack(track: FakeTrack) { this.tracks.push(track); }
  removeTrack(track: unknown) { this.tracks = this.tracks.filter((t) => t !== track); }
  getTracks() { return [...this.tracks]; }
  getAudioTracks() { return this.tracks.filter((t) => t.kind === 'audio'); }
  getVideoTracks() { return this.tracks.filter((t) => t.kind === 'video'); }
}

let calls: ReturnType<typeof useCall> = {} as unknown as ReturnType<typeof useCall>;
function Grab() {
  const current = useCall();
  // Hand the hook's value to the test from an effect: writing a module
  // variable during render is a side effect React may repeat or skip.
  useEffect(() => {
    calls = current;
  });
  return null;
}

function renderCalls() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <AuthProvider>
          <CallProvider><Grab /></CallProvider>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const asked: { video: boolean }[] = [];

describe('video calls', () => {
  beforeEach(() => {
    FakeSocket.last = null;
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: true }];
    FakePeerConnection.instances = [];
    FakePeerConnection.stats = [];
    calls = {} as unknown as ReturnType<typeof useCall>;
    asked.length = 0;
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'mom', is_admin: true }));
    rang.calls = [];
    rang.signedIn = false;
    rang.list = [];
    rang.videoDropIn = false;
    rang.directory = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('RTCPeerConnection', FakePeerConnection);
    const getUserMedia = vi.fn((constraints: { video?: unknown }) => {
      asked.push({ video: Boolean(constraints.video) });
      const track = { stop: vi.fn(), enabled: true, kind: constraints.video ? 'video' : 'audio' };
      return Promise.resolve(new FakeStream([track]));
    });
    vi.stubGlobal('MediaStream', FakeStream);
    // jsdom checks a video element's stream is a real MediaStream; showing it is not what is tested here.
    Object.defineProperty(HTMLMediaElement.prototype, 'srcObject', { configurable: true, get: () => null, set: () => {} });
    const devices = navigator.mediaDevices as unknown as Record<string, unknown> | undefined;
    if (devices) devices.getUserMedia = getUserMedia;
    else Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  async function ready() {
    renderCalls();
    await waitFor(() => expect(native.onJoin).toBeTypeOf('function'));
    await waitFor(() => expect(rang.signedIn).toBe(true));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }

  /**
   * A getUserMedia stub that records what a camera switch does: every video open is
   * numbered (``open:cam-N``) and every track reports its own stop (``stop:cam-N``).
   * ``failFromVideoOpen`` makes the Nth video open, and every later one, fail; an
   * array fails exactly the opens it lists. A failure is the error a camera the
   * hardware will not open again gives. The device list stays empty, so a switch
   * falls to the facingMode toggle.
   */
  function recordingMedia(failFromVideoOpen?: number | number[]) {
    const events: string[] = [];
    let videoOpens = 0;
    const gum = vi.fn((constraints: { video?: unknown }) => {
      if (constraints.video) {
        videoOpens += 1;
        const fails = Array.isArray(failFromVideoOpen)
          ? failFromVideoOpen.includes(videoOpens)
          : failFromVideoOpen !== undefined && videoOpens >= failFromVideoOpen;
        if (fails) {
          events.push('open-failed');
          return Promise.reject(Object.assign(new Error('Cannot open the camera.'), { name: 'NotReadableError' }));
        }
        const id = `cam-${videoOpens}`;
        events.push(`open:${id}`);
        return Promise.resolve(new FakeStream([{
          stop: () => events.push(`stop:${id}`),
          enabled: true,
          kind: 'video',
          getSettings: () => ({ deviceId: id }),
        }]));
      }
      return Promise.resolve(new FakeStream([{ stop: vi.fn(), enabled: true, kind: 'audio' }]));
    });
    const devices = navigator.mediaDevices as unknown as Record<string, unknown> | undefined;
    if (devices) {
      devices.getUserMedia = gum;
      devices.enumerateDevices = async () => [];
    } else {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: { getUserMedia: gum, enumerateDevices: async () => [] },
      });
    }
    return events;
  }

  it('a call started as video rings as video and turns the camera on', async () => {
    FakeSocket.welcomePeers = [];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(rang.calls).toEqual([{ room: 'room-1', video: true }]));
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    expect(asked.some((a) => a.video)).toBe(true);
  });

  it('an ordinary call rings as audio and leaves the camera off', async () => {
    FakeSocket.welcomePeers = [];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(rang.calls).toEqual([{ room: 'room-1', video: undefined }]));
    expect(calls!.cameraOn).toBe(false);
    expect(asked.some((a) => a.video)).toBe(false);
  });

  it('a video Drop In shows the camera on a device switched to video', async () => {
    rang.videoDropIn = true;
    rang.list = [{ token: 'room-1', name: 'Dad', started_at: 1, participants: [], ringing: true, drop_in: true, video: true }];
    await ready();
    await waitFor(() => expect(FakeSocket.last).not.toBeNull());
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
  });

  it('a video Drop In on a device not switched to video connects with the microphone only', async () => {
    rang.videoDropIn = false;
    rang.list = [{ token: 'room-1', name: 'Dad', started_at: 1, participants: [], ringing: true, drop_in: true, video: true }];
    await ready();
    await waitFor(() => expect(FakeSocket.last?.sent.length ?? 0).toBeGreaterThan(0));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(calls!.cameraOn).toBe(false);
    expect(asked.some((a) => a.video)).toBe(false);
  });

  it('a camera switch stops the current track before opening the next one', async () => {
    FakeSocket.welcomePeers = [];
    const events = recordingMedia();
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    events.length = 0;

    await act(async () => { await calls!.switchCamera(); });

    // Android WebView (Camera2) lets only one camera be open at a time, so the
    // switch stops the track that is on before getUserMedia opens the next one.
    expect(events).toEqual(['stop:cam-1', 'open:cam-2']);
    const video = calls!.localStream?.getVideoTracks() ?? [];
    expect(video).toHaveLength(1);
    expect(video[0].getSettings?.().deviceId).toBe('cam-2');
  });

  it('a camera switch replaces the outgoing track so peers keep receiving', async () => {
    const events = recordingMedia();
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    const oldTrack = calls!.localStream?.getVideoTracks()[0];
    const pc = FakePeerConnection.instances.at(-1);
    expect(pc?.senders.some((s) => s.track === oldTrack)).toBe(true);
    events.length = 0;

    await act(async () => { await calls!.switchCamera(); });

    expect(events).toEqual(['stop:cam-1', 'open:cam-2']);
    expect(calls!.cameraOn).toBe(true);
    const video = calls!.localStream?.getVideoTracks() ?? [];
    expect(video).toHaveLength(1);
    expect(video[0]).not.toBe(oldTrack);
    // The peer's video sender carries the new track: replaced, never dropped.
    const sender = pc?.senders.find((s) => s.track === video[0]);
    expect(sender).toBeDefined();
    expect(sender?.replaceTrackCalls).toEqual([video[0]]);
    expect(pc?.senders.some((s) => s.track === oldTrack)).toBe(false);
  });

  it('a camera switch that cannot open the next camera reopens the one that was on', async () => {
    // The next camera will not open, but the camera that was on reopens after the
    // failed attempt: the call keeps its video instead of ending it.
    const events = recordingMedia([2]);
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    events.length = 0;

    await act(async () => { await calls!.switchCamera(); });

    expect(events).toEqual(['stop:cam-1', 'open-failed', 'open:cam-3']);
    expect(calls!.cameraOn).toBe(true);
    const video = calls!.localStream?.getVideoTracks() ?? [];
    expect(video).toHaveLength(1);
    expect(video[0].getSettings?.().deviceId).toBe('cam-3');
  });

  it('a camera switch that cannot reopen any camera ends with the camera off, cleanly', async () => {
    // The first video open (the call's own camera) succeeds; the switch's open and
    // the reopen of the camera that was on both fail, like hardware that is gone.
    const events = recordingMedia(2);
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    const oldTrack = calls!.localStream?.getVideoTracks()[0];
    const pc = FakePeerConnection.instances.at(-1);
    expect(pc?.senders.some((s) => s.track === oldTrack)).toBe(true);
    events.length = 0;

    await act(async () => { await calls!.switchCamera(); });

    // The stopped track comes before every open attempt that follows the switch.
    expect(events[0]).toBe('stop:cam-1');
    expect(events.filter((e) => e === 'open-failed')).toHaveLength(2);
    // The panel follows the session: the camera is off, the local stream has no
    // video, and the stopped track is released from the senders, not left dead.
    await waitFor(() => expect(calls!.cameraOn).toBe(false));
    expect(calls!.localStream?.getVideoTracks() ?? []).toHaveLength(0);
    expect(pc?.senders.some((s) => s.track === oldTrack)).toBe(false);
  });

  it('shows an enumerated camera selector when more than one camera exists and switches to the selected camera', async () => {
    const events: string[] = [];
    let videoOpens = 0;
    const gum = vi.fn((constraints: { video?: unknown; audio?: unknown }) => {
      if (constraints.video) {
        videoOpens += 1;
        const requested = (constraints.video as { deviceId?: { exact?: string } })?.deviceId?.exact;
        const id = requested || (videoOpens === 1 ? 'front-cam' : `cam-${videoOpens}`);
        events.push(`open:${id}`);
        return Promise.resolve(new FakeStream([{
          stop: () => events.push(`stop:${id}`),
          enabled: true,
          kind: 'video',
          getSettings: () => ({ deviceId: id }),
        }]));
      }
      return Promise.resolve(new FakeStream([{ stop: vi.fn(), enabled: true, kind: 'audio' }]));
    });
    const devices = navigator.mediaDevices as unknown as Record<string, unknown>;
    devices.getUserMedia = gum;
    devices.enumerateDevices = async () => [
      { kind: 'videoinput', deviceId: 'front-cam', label: 'Front Camera' },
      { kind: 'videoinput', deviceId: 'back-cam', label: 'Back Camera' },
      { kind: 'audioinput', deviceId: 'mic-1', label: 'Mic' },
    ];

    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const select = await screen.findByTestId('call-camera-select');
    const options = Array.from((select as HTMLSelectElement).options).map((o) => ({ value: o.value, label: o.textContent }));
    expect(options).toEqual([
      { value: 'front-cam', label: 'Front Camera' },
      { value: 'back-cam', label: 'Back Camera' },
    ]);

    events.length = 0;
    await act(async () => {
      fireEvent.change(select, { target: { value: 'back-cam' } });
    });

    await waitFor(() => expect(calls!.activeVideoDeviceId).toBe('back-cam'));
    expect(events).toContain('open:back-cam');
    expect(events).toContain('stop:front-cam');
    const pc = FakePeerConnection.instances.at(-1);
    const videoTrack = calls!.localStream?.getVideoTracks()[0];
    expect(videoTrack?.getSettings?.().deviceId).toBe('back-cam');
    expect(pc?.senders.some((s) => s.track === videoTrack)).toBe(true);
  });

  it('shows clear mic and connection state in the call overlay', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-overlay')).toBeInTheDocument());

    expect(screen.getByTestId('call-mic-state')).toHaveTextContent('Mic on');
    expect(screen.getByTestId('call-connection-state')).toHaveTextContent('Connected');

    await act(async () => { calls!.toggleMute(); });
    await waitFor(() => expect(screen.getByTestId('call-mic-state')).toHaveTextContent('Mic muted'));
    expect(screen.getByTestId('call-mute-toggle')).toHaveAttribute('aria-pressed', 'true');
  });

  it('shows a connection quality badge from WebRTC stats while connected', async () => {
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.042, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'host' },
    ];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-overlay')).toBeInTheDocument());

    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('Good'));
    expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('42 ms');
    expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('Direct');
  });

  it('shows relay/high-latency connections as poor quality in the badge', async () => {
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.62, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'relay' },
    ];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-overlay')).toBeInTheDocument());

    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('Poor'));
    expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('620 ms');
    expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('Relay');
  });

  it('local PiP toggles between minimized and expanded on tap during a video call', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: true }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const pip = await screen.findByTestId('call-local-pip');
    expect(pip.tagName.toLowerCase()).toBe('button');
    expect(pip).toHaveAttribute('data-pip-minimized', 'false');
    expect(pip).toHaveAttribute('aria-label', 'Minimize self view');
    // Expanded state has min-h-16, not min-h-11
    expect(pip.className).toMatch(/min-h-16/);
    expect(pip.className).toMatch(/min-w-16/);

    fireEvent.click(pip);
    const minimized = await screen.findByTestId('call-local-pip');
    expect(minimized).toHaveAttribute('data-pip-minimized', 'true');
    expect(minimized).toHaveAttribute('aria-label', 'Expand self view');
    expect(minimized.className).toMatch(/min-h-11/);
    expect(minimized.className).toMatch(/min-w-11/);

    fireEvent.click(minimized);
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-minimized', 'false'));
  });

  it('tapping the call stage toggles the bottom control bar during a video call', async () => {
    FakeSocket.welcomePeers = [];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const controls = screen.getByTestId('call-controls');
    expect(controls).toHaveAttribute('data-visible', 'true');

    fireEvent.click(screen.getByTestId('call-stage'));
    await waitFor(() => expect(screen.getByTestId('call-controls')).toHaveAttribute('data-visible', 'false'));

    fireEvent.click(screen.getByTestId('call-stage'));
    await waitFor(() => expect(screen.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true'));
  });

  it('tapping a control does not toggle the auto-hidden control bar', async () => {
    FakeSocket.welcomePeers = [];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    // hide controls by tapping the stage
    fireEvent.click(screen.getByTestId('call-stage'));
    await waitFor(() => expect(screen.getByTestId('call-controls')).toHaveAttribute('data-visible', 'false'));

    // controls are hidden (opacity/pointer-events) but still in DOM; the stage tap brought them back when clicked
    // show them again and click mute (a button) -- should not toggle visibility
    fireEvent.click(screen.getByTestId('call-stage'));
    await waitFor(() => expect(screen.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true'));

    fireEvent.click(screen.getByTestId('call-mute-toggle'));
    expect(screen.getByTestId('call-controls')).toHaveAttribute('data-visible', 'true');
  });


  it('shows a live call timer while connected', async () => {
    FakeSocket.welcomePeers = [];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-timer')).toBeInTheDocument());
    expect(screen.getByTestId('call-timer').textContent).toMatch(/\d+:\d{2}/);
  });

  it('shows packet loss from WebRTC stats in the quality badge', async () => {
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.042, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'host' },
      { id: 'inbound1', type: 'inbound-rtp', packetsReceived: 80, packetsLost: 20 },
    ];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('20% loss'));
  });

  it('shows a graceful reconnecting banner when a peer is not connected', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    // The fake peer's connection is never 'connected', so the banner shows.
    await waitFor(() => expect(screen.getByTestId('call-reconnecting-banner')).toBeInTheDocument());
  });

  it('swaps the self view onto the main stage from a dedicated control', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const swap = await screen.findByTestId('call-swap-stage');
    fireEvent.click(swap);

    const pip = await screen.findByTestId('call-local-pip');
    expect(pip).toHaveAttribute('data-pip-swapped', 'true');
    // The main stage now shows the self view, and the corner PiP shows the remote peer.
    expect(screen.getByTestId('call-main-stage').textContent).toContain('You');
    expect(pip.textContent).toContain('Dad');
    // Exit the swap via the dedicated swap-back control.
    fireEvent.click(screen.getByTestId('call-swap-back'));
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-swapped', 'false'));
    expect(screen.getByTestId('call-main-stage').textContent).toContain('Dad');
  });

  it('pins a spotlight peer to the main stage', async () => {
    FakeSocket.welcomePeers = [
      { id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false },
      { id: 'mom-1', username: 'mom', name: 'Mom', muted: false, camera: false },
    ];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-main-stage')).toBeInTheDocument());
    // Set peer connections to 'connected' state
    act(() => {
      for (const pc of FakePeerConnection.instances) {
        pc.setConnectionState('connected');
      }
    });

    // Default: the first peer (Dad, no video) is on the main stage; Mom is in the grid.
    // With more than one person the stage's name and pin live in the overlay above
    // the control bar, the one layer that always receives taps.
    await waitFor(() => expect(screen.getByTestId('call-main-stage-overlay')).toHaveTextContent('Dad'));
    await waitFor(() => expect(screen.getByTestId('call-other-peers').textContent).toContain('Mom'));
    await waitFor(() => expect(screen.getByTestId('call-other-peers').textContent).not.toContain('Dad'));

    // Pin Mom from the grid: the main stage follows the pin.
    fireEvent.click(screen.getByTestId('call-pin-mom-1'));
    await waitFor(() => expect(screen.getByTestId('call-main-stage-overlay')).toHaveTextContent('Mom'));
    await waitFor(() => expect(screen.getByTestId('call-other-peers').textContent).toContain('Dad'));

    // Unpin from the main stage overlay: back to the default picker. The overlay's
    // pin is the only call-pin-mom-1 on screen while Mom holds the stage.
    fireEvent.click(screen.getByTestId('call-pin-mom-1'));
    await waitFor(() => expect(screen.getByTestId('call-main-stage-overlay')).toHaveTextContent('Dad'));
  });

  it('mounts each stream exactly once in every state', async () => {
    FakeSocket.welcomePeers = [
      { id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false },
      { id: 'mom-1', username: 'mom', name: 'Mom', muted: false, camera: false },
    ];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    // Set peer connections to 'connected' state
    act(() => {
      for (const pc of FakePeerConnection.instances) {
        pc.setConnectionState('connected');
      }
    });

    // Simulate the remote side delivering video for both peers: each pc gets one
    // live video track, so every peer reports hasVideo and gets a stream.
    act(() => {
      let i = 0;
      for (const pc of FakePeerConnection.instances) {
        i += 1;
        const track = { id: `remote-${i}`, kind: 'video', readyState: 'live', muted: false, enabled: true, stop: vi.fn(), addEventListener: vi.fn() };
        pc.ontrack?.({ streams: [new FakeStream([track])], track });
      }
    });

    const count = () => ({
      total: document.querySelectorAll('video').length,
      stage: screen.getByTestId('call-main-stage').querySelectorAll('video').length,
      pip: screen.getByTestId('call-local-pip').querySelectorAll('video').length,
      grid: screen.getByTestId('call-other-peers').querySelectorAll('video').length,
    });

    // Default (Dad on stage, Mom in grid, self in PiP): one video per stream.
    expect(count()).toEqual({ total: 3, stage: 1, pip: 1, grid: 1 });

    // Minimized: still exactly three mounted videos, one per stream.
    fireEvent.click(screen.getByTestId('call-local-pip'));
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-minimized', 'true'));
    expect(count()).toEqual({ total: 3, stage: 1, pip: 1, grid: 1 });

    // Un-minimize, then swap self onto the stage: self on stage, Dad in PiP.
    fireEvent.click(screen.getByTestId('call-local-pip'));
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-minimized', 'false'));
    fireEvent.click(screen.getByTestId('call-swap-stage'));
    await waitFor(() => expect(screen.getByTestId('call-main-stage').textContent).toContain('You'));
    expect(count()).toEqual({ total: 3, stage: 1, pip: 1, grid: 1 });

    // Swap back: Dad on stage, self in PiP.
    fireEvent.click(screen.getByTestId('call-swap-back'));
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-swapped', 'false'));
    expect(count()).toEqual({ total: 3, stage: 1, pip: 1, grid: 1 });

    // Pinned: Mom on stage (her name in the overlay above the control bar), Dad in grid.
    fireEvent.click(screen.getByTestId('call-pin-mom-1'));
    await waitFor(() => expect(screen.getByTestId('call-main-stage-overlay')).toHaveTextContent('Mom'));
    expect(count()).toEqual({ total: 3, stage: 1, pip: 1, grid: 1 });
    expect(screen.getByTestId('call-other-peers').textContent).toContain('Dad');
  });

  it('mounts the remote streams exactly once when peers have no video', async () => {
    // Peers report camera: false. Simulate their side delivering audio-only tracks:
    // the streams exist but carry no video, so each one must still be mounted (hidden).
    FakeSocket.welcomePeers = [
      { id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false },
      { id: 'mom-1', username: 'mom', name: 'Mom', muted: false, camera: false },
    ];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));
    // Set peer connections to 'connected' state
    act(() => {
      for (const pc of FakePeerConnection.instances) {
        pc.setConnectionState('connected');
      }
    });

    act(() => {
      let i = 0;
      for (const pc of FakePeerConnection.instances) {
        i += 1;
        const track = { id: `remote-audio-${i}`, kind: 'audio', readyState: 'live', muted: false, enabled: true, stop: vi.fn(), addEventListener: vi.fn() };
        pc.ontrack?.({ streams: [new FakeStream([track])], track });
      }
    });

    expect(screen.getByTestId('call-main-stage').querySelectorAll('video')).toHaveLength(1);
    expect(screen.getByTestId('call-local-pip').querySelectorAll('video')).toHaveLength(1);
    expect(screen.getByTestId('call-other-peers').querySelectorAll('video')).toHaveLength(1);
    expect(document.querySelectorAll('video')).toHaveLength(3);
  });

  it('a plain tap on the self view never fixes its position, a real drag does', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: true }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const pip = await screen.findByTestId('call-local-pip');
    const slot = pip.parentElement as HTMLElement;
    // Default corner: positioned with right/bottom, never left/top.
    expect(slot.style.right).not.toBe('');
    expect(slot.style.left).toBe('');

    // A tap is a press with no travel: the position must stay at the default
    // corner, so showing the control bar again cannot bury it under the bar.
    fireEvent.pointerDown(pip, { clientX: 120, clientY: 200, pointerId: 1 });
    fireEvent.pointerUp(pip, { clientX: 121, clientY: 201, pointerId: 1 });
    expect(slot.style.left).toBe('');
    expect(slot.style.top).toBe('');

    // A real drag (over 4px) fixes the position and keeps it after release.
    fireEvent.pointerDown(pip, { clientX: 120, clientY: 200, pointerId: 2 });
    fireEvent.pointerMove(window, { clientX: 260, clientY: 340, pointerId: 2 });
    await waitFor(() => expect(slot.style.left).not.toBe(''));
    fireEvent.pointerUp(window, { clientX: 260, clientY: 340, pointerId: 2 });
    expect(slot.style.left).not.toBe('');
    expect(slot.style.top).not.toBe('');
  });

  it('a dragged self view is re-clamped when the window is resized', async () => {
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: true }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    const pip = await screen.findByTestId('call-local-pip');
    const slot = pip.parentElement as HTMLElement;

    // Drag to fix a position.
    fireEvent.pointerDown(pip, { clientX: 120, clientY: 200, pointerId: 2 });
    fireEvent.pointerMove(window, { clientX: 260, clientY: 340, pointerId: 2 });
    await waitFor(() => expect(slot.style.left).not.toBe(''));
    fireEvent.pointerUp(window, { clientX: 260, clientY: 340, pointerId: 2 });
    expect(slot.style.left).not.toBe('');
    expect(slot.style.top).not.toBe('');

    // A resize (and the same clamp path runs on bar show/height change) keeps
    // the dragged PiP clamped instead of letting it sit under the control bar.
    await act(async () => { window.dispatchEvent(new Event('resize')); });
    expect(slot.style.left).not.toBe('');
    expect(slot.style.top).not.toBe('');
  });

  it('the stage, the swapped self view and the tiles all use the directory name', async () => {
    rang.directory = [{ username: 'dad', display_name: 'Dadliest Dad', nextcloud_user: null, avatar: null }];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad', { video: true }); });
    await waitFor(() => expect(calls!.cameraOn).toBe(true));

    // The main stage uses the family directory's display name, not the call's own.
    await waitFor(() => expect(screen.getByTestId('call-main-stage')).toHaveTextContent('Dadliest Dad'));
    // Swap: the remote peer moves to the corner PiP, which must use the same lookup.
    fireEvent.click(await screen.findByTestId('call-swap-stage'));
    await waitFor(() => expect(screen.getByTestId('call-local-pip')).toHaveAttribute('data-pip-swapped', 'true'));
    expect(screen.getByTestId('call-local-pip')).toHaveTextContent('Dadliest Dad');
    // And back: the stage shows the directory name again.
    fireEvent.click(screen.getByTestId('call-swap-back'));
    await waitFor(() => expect(screen.getByTestId('call-main-stage')).toHaveTextContent('Dadliest Dad'));
  });

  it('packet loss counts only the change since the last sample', async () => {
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.042, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'host' },
      { id: 'inbound1', type: 'inbound-rtp', packetsReceived: 80, packetsLost: 20 },
    ];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('20% loss'));

    // The call recovered: the next sample brings 100 more received and 2 more
    // lost. The counters run from the start of the call, so only the change
    // since the last sample counts - one bad minute must not mark the call
    // poor for good.
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.042, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'host' },
      { id: 'inbound1', type: 'inbound-rtp', packetsReceived: 180, packetsLost: 22 },
    ];
    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('2% loss'), { timeout: 8000 });
    expect(screen.getByTestId('call-quality-badge')).not.toHaveTextContent('Poor');
  }, 20000);

  it('ignores remote-inbound-rtp reports that carry no packetsReceived', async () => {
    // A remote-inbound-rtp report has packetsLost but no packetsReceived;
    // counting it would inflate the loss figure out of all proportion.
    FakePeerConnection.stats = [
      { id: 'pair1', type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.042, localCandidateId: 'lc1' },
      { id: 'lc1', type: 'local-candidate', candidateType: 'host' },
      { id: 'rinbound1', type: 'remote-inbound-rtp', packetsLost: 40 },
    ];
    FakeSocket.welcomePeers = [{ id: 'dad-1', username: 'dad', name: 'Dad', muted: false, camera: false }];
    await ready();
    await act(async () => { await calls!.startCall('room-1', 'Dad'); });
    await waitFor(() => expect(screen.getByTestId('call-quality-badge')).toHaveTextContent('Good'));
    expect(screen.getByTestId('call-quality-badge')).not.toHaveTextContent('loss');
  });
});
