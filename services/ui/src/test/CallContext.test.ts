import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CallSession, callSocketUrl, signalSender } from '../context/CallContext';

describe('call signalling URL', () => {
  it('uses wss on an https server and encodes the room details', () => {
    expect(callSocketUrl('https://jarvis.example', 'api token', 'room-1', 'Family call & co')).toBe(
      'wss://jarvis.example/api/communication/calls/ws?token=api+token&room=room-1&name=Family+call+%26+co',
    );
  });

  it('uses ws on a local http server', () => {
    expect(callSocketUrl('http://192.0.2.205:11435', 'token', 'family', 'Family')).toBe(
      'ws://192.0.2.205:11435/api/communication/calls/ws?token=token&room=family&name=Family',
    );
  });
});

describe('who a call message is about', () => {
  it('reads "from", else the person carried, else the id (an older server left "from" out)', () => {
    expect(signalSender({ type: 'offer', from: 'p1' })).toBe('p1');
    expect(signalSender({ type: 'peer-joined', peer: { id: 'p2', name: 'Alex' } })).toBe('p2');
    expect(signalSender({ type: 'peer-left', id: 'p3' })).toBe('p3');
    expect(signalSender({ type: 'ping' })).toBe('');
  });
});


describe('CallSession.leave', () => {
  class FakeSocket {
    static OPEN = 1;
    static last: FakeSocket | null = null;
    readyState = 0;
    sent: string[] = [];
    closed = false;
    closedWhenSent: boolean[] = [];
    onopen: (() => void) | null = null;
    onmessage: ((e: { data: string }) => void) | null = null;
    onerror: (() => void) | null = null;
    onclose: (() => void) | null = null;
    constructor(url: string) {
      void url;
      FakeSocket.last = this;
      setTimeout(() => {
        this.readyState = 1;
        this.onopen?.();
        this.onmessage?.({ data: JSON.stringify({ type: 'welcome', self: { id: 'me' }, peers: [], ice_servers: [], room: 'r1', name: 'Room' }) });
      }, 0);
    }
    send(data: string) { this.sent.push(data); this.closedWhenSent.push(this.closed); }
    close() { this.closed = true; this.readyState = 3; }
  }

  class FakePC {
    onicecandidate = null; ontrack = null; onnegotiationneeded = null; onconnectionstatechange = null;
    signalingState = 'stable'; connectionState = 'new'; localDescription = null;
    addTrack() { return {}; }
    getSenders() { return []; }
    getTransceivers() { return []; }
    addTransceiver() { return { sender: { replaceTrack: async () => {} }, direction: 'sendrecv' }; }
    setLocalDescription() { return Promise.resolve(); }
    setRemoteDescription() { return Promise.resolve(); }
    addIceCandidate() { return Promise.resolve(); }
    close() {}
  }

  beforeEach(() => {
    FakeSocket.last = null;
    vi.stubGlobal('WebSocket', FakeSocket as unknown as typeof WebSocket);
    vi.stubGlobal('RTCPeerConnection', FakePC as unknown as typeof RTCPeerConnection);
    const track = { stop: vi.fn(), enabled: true, kind: 'audio', id: 't1' };
    const stream = { getTracks: () => [track], getAudioTracks: () => [track], getVideoTracks: () => [], addTrack: vi.fn(), removeTrack: vi.fn() };
    const devices = navigator.mediaDevices as unknown as Record<string, unknown> | undefined;
    if (devices) {
      devices.getUserMedia = vi.fn().mockResolvedValue(stream);
      devices.enumerateDevices = vi.fn().mockResolvedValue([]);
    } else {
      Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: vi.fn().mockResolvedValue(stream), enumerateDevices: vi.fn().mockResolvedValue([]) } });
    }
  });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('sends leave once before closing the socket when the person ended the call', async () => {
    const session = new CallSession('token', 'r1', 'Room', {
      onPeers: () => {}, onLocalStream: () => {}, onEnded: () => {},
    });
    await session.start();
    const ws = FakeSocket.last!;
    expect(ws.closed).toBe(false);
    session.close(true);
    const leaveMessages = ws.sent.map((s) => JSON.parse(s)).filter((m) => m.type === 'leave');
    expect(leaveMessages).toHaveLength(1);
    expect(ws.closed).toBe(true);
    // leave was sent before close
    const leaveIndex = ws.sent.findIndex((s) => JSON.parse(s).type === 'leave');
    expect(leaveIndex).toBeGreaterThanOrEqual(0);
    expect(ws.closedWhenSent[leaveIndex]).toBe(false);
  });

  it('does not send leave when closed without notify (reload/reconnect/error path)', async () => {
    const session = new CallSession('token', 'r1', 'Room', {
      onPeers: () => {}, onLocalStream: () => {}, onEnded: () => {},
    });
    await session.start();
    const ws = FakeSocket.last!;
    session.close();
    const leaveMessages = ws.sent.map((s) => JSON.parse(s)).filter((m) => m.type === 'leave');
    expect(leaveMessages).toHaveLength(0);
    expect(ws.closed).toBe(true);
  });
});
