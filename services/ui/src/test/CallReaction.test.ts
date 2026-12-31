import { createElement, type ReactNode } from 'react';
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { isCallReaction, CALL_REACTIONS } from '../lib/callReactions';
import { AuthProvider } from '../context/AuthContext';
import { CallProvider, CallSession, callSocketUrl, signalSender, useCall } from '../context/CallContext';

const auth = vi.hoisted(() => ({ signedIn: false }));
vi.mock('../services/api', async (original) => {
  const real = await original<typeof import('../services/api')>();
  return {
    ...real,
    api: {
      ...real.api,
      ringCall: () => Promise.resolve({ ringing: [] }),
      getCallList: () => Promise.resolve({ calls: [], deviceDropIn: false, deviceDropInVideo: false }),
      getFamilyDirectory: () => Promise.resolve([]),
      getMe: () => {
        auth.signedIn = true;
        return Promise.resolve({ username: 'mom', is_admin: true });
      },
    },
  };
});

vi.mock('../lib/dropIn', () => ({
  listenForDropIn: () => () => {},
  reportDropInEnded: vi.fn(),
  reportDropInJoined: vi.fn(),
  nativeDropInStatus: () => Promise.resolve(null),
}));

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

describe('CallProvider floating reactions', () => {
  class FakeSocket {
    static OPEN = 1;
    static last: FakeSocket | null = null;
    readyState = 0;
    sent: string[] = [];
    closed = false;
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
        this.onmessage?.({ data: JSON.stringify({ type: 'welcome', self: { id: 'me' }, peers: [], ice_servers: [], room: 'room-1', name: 'Family' }) });
      }, 0);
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
    addTransceiver() { return { sender: { replaceTrack: async () => {} }, direction: 'sendrecv' }; }
    setLocalDescription() { return Promise.resolve(); }
    setRemoteDescription() { return Promise.resolve(); }
    addIceCandidate() { return Promise.resolve(); }
    close() {}
  }

  beforeEach(() => {
    FakeSocket.last = null;
    auth.signedIn = false;
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify({ username: 'mom', is_admin: true }));
    vi.stubGlobal('WebSocket', FakeSocket as unknown as typeof WebSocket);
    vi.stubGlobal('RTCPeerConnection', FakePeerConnection as unknown as typeof RTCPeerConnection);
    const track = { stop: vi.fn(), enabled: true, kind: 'audio', id: 't1' };
    const stream = { getTracks: () => [track], getAudioTracks: () => [track], getVideoTracks: () => [], addTrack: vi.fn(), removeTrack: vi.fn() };
    const getUserMedia = vi.fn().mockResolvedValue(stream);
    const devices = navigator.mediaDevices as unknown as Record<string, unknown> | undefined;
    if (devices) {
      devices.getUserMedia = getUserMedia;
      devices.enumerateDevices = vi.fn().mockResolvedValue([]);
    } else {
      Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia, enumerateDevices: vi.fn().mockResolvedValue([]) } });
    }
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  function renderCall() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(
          MemoryRouter,
          null,
          createElement(AuthProvider, null, createElement(CallProvider, null, children)),
        ),
      );
    return renderHook(() => useCall(), { wrapper });
  }

  async function startFamilyCall() {
    const view = renderCall();
    await waitFor(() => expect(auth.signedIn).toBe(true));
    await act(async () => {
      await view.result.current.startCall('room-1', 'Family');
    });
    await waitFor(() => expect(view.result.current.call?.status).toBe('connected'));
    return view;
  }

  it('adds a reaction to the reactions array', async () => {
    const view = await startFamilyCall();
    expect(view.result.current.reactions).toEqual([]);
    act(() => {
      view.result.current.sendReaction('❤️');
    });
    expect(view.result.current.reactions).toHaveLength(1);
    expect(view.result.current.reactions[0].emoji).toBe('❤️');
  });

  it('keeps only the last six reactions floating', async () => {
    const view = await startFamilyCall();
    act(() => {
      for (const emoji of ['❤️', '💋', '😂', '👏', '🎉', '❤️', '💋']) {
        view.result.current.sendReaction(emoji);
      }
    });
    expect(view.result.current.reactions.map((reaction) => reaction.emoji)).toEqual(['💋', '😂', '👏', '🎉', '❤️', '💋']);
  });

  it('takes a reaction away once its moment is over', async () => {
    const view = await startFamilyCall();
    vi.useFakeTimers();
    act(() => {
      view.result.current.sendReaction('🎉');
    });
    expect(view.result.current.reactions).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(2700);
    });
    expect(view.result.current.reactions).toEqual([]);
  });
});
