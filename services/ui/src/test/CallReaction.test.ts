import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { isCallReaction, CALL_REACTIONS } from '../lib/callReactions';
import { CallSession, callSocketUrl, signalSender } from '../context/CallContext';

describe('isCallReaction', () => {
  it('returns true for valid reaction emojis', () => {
    CALL_REACTIONS.forEach((reaction) => {
      expect(isCallReaction(reaction.emoji)).toBe(true);
    });
  });

  it('returns false for invalid emojis', () => {
    expect(isCallReaction('invalid')).toBe(false);
    expect(isCallReaction('')).toBe(false);
    expect(isCallReaction(123)).toBe(false);
    expect(isCallReaction(null)).toBe(false);
    expect(isCallReaction(undefined)).toBe(false);
  });
});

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

describe('CallSession.reaction relay', () => {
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

  let reactionHandler: ((emoji: string) => void) | null = null;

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
    reactionHandler = null;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('sends reaction via relay and drops invalid emojis', async () => {
    const session = new CallSession('token', 'r1', 'Room', {
      onPeers: () => {}, onLocalStream: () => {}, onEnded: () => {},
    });
    await session.start();
    const ws = FakeSocket.last!;
    // Send a valid reaction
    session.sendReaction('❤️');
    // Check that a valid reaction was sent
    const reactionMessages = ws.sent.map((s) => JSON.parse(s)).filter((m) => m.type === 'react');
    expect(reactionMessages.length).toBe(1);
    expect(reactionMessages[0].emoji).toBe('❤️');
    // Send an invalid reaction - should be dropped
    session.sendReaction('invalid');
    const allReactionMessages = ws.sent.map((s) => JSON.parse(s)).filter((m) => m.type === 'react');
    expect(allReactionMessages.length).toBe(1); // Still only 1, the invalid one was dropped
  });

  it('handles incoming reaction messages with isCallReaction guard', async () => {
    let receivedReaction: string | null = null;
    const session = new CallSession('token', 'r1', 'Room', {
      onPeers: () => {}, onLocalStream: () => {}, onEnded: () => {},
      onReaction: (emoji) => { receivedReaction = emoji; },
    });
    await session.start();
    const ws = FakeSocket.last!;
    // Simulate incoming reaction message
    ws.onmessage?.({ data: JSON.stringify({ type: 'reaction', emoji: '😂' }) });
    expect(receivedReaction).toBe('😂');
    // Simulate incoming invalid reaction message - should be ignored by isCallReaction guard
    ws.onmessage?.({ data: JSON.stringify({ type: 'reaction', emoji: 'invalid' }) });
    // Received reaction should still be the valid one
    expect(receivedReaction).toBe('😂');
  });
});