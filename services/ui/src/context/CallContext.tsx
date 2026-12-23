import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { PointerEvent } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Capacitor } from '@capacitor/core';
import { Clock3, Loader2, Lock, Mic, MicOff, Phone, PhoneOff, Pin, PinOff, ShieldAlert, ShieldCheck, SwitchCamera, Video, VideoOff, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { ActiveCall, CallParticipant } from '../types/api';
import { useAuth } from './AuthContext';
import { storageGetSync } from '../lib/storage';
import { callEnded, callStarted, phoneCallActive } from '../lib/callSession';
import MediaSession, { phoneAudioAvailable } from '../plugins/mediaSession';
import {
  AUTO_DROP_IN_EVENT,
  clearLegacyAutoDropIn,
  getDeviceDropIn,
  readLegacyAutoDropIn,
  storeDeviceDropIn,
} from '../lib/callSettings';
import { getDeviceKey } from '../lib/deviceRegistration';
import { listenForDropIn, nativeDropInStatus, reportDropInEnded, reportDropInJoined } from '../lib/dropIn';
import { DROP_IN_PREROLL_MS, playCallBanner, playCallRing, playDropInAlert } from '../lib/callSounds';
import UserAvatar from '../components/UserAvatar';
import { useFamilyDirectory } from '../components/chat/familyDirectory';
import { setApkUpdateBusyCheck } from '../lib/appUpdater';
import {
  PeerVerifier,
  UNVERIFIED_MESSAGE,
  VERIFY_TIMEOUT_MS,
  isKnownPrivateRoom,
  rememberPrivateRoom,
  sdpFingerprints,
} from '../lib/callVerify';
import { vaultFor } from '../lib/privateChatSession';

/** How often the app looks for a family drop-in call started elsewhere. */
const ACTIVE_CALL_REFRESH_MS = 5_000;
const RING_INTERVAL_MS = 2_500;
/** How long someone who joined another person's call stays once everyone else has left. */
/** How long a drop-in Android answered waits to learn whether it is a video one, at most. */
const VIDEO_LOOKUP_MS = 1500;
const ALONE_HANGUP_MS = 15_000;
/** A drop-in answered from the background asks for the microphone this often, this many times (about 8 s). */
const DROP_IN_MIC_RETRY_MS = 800;
const DROP_IN_MIC_ATTEMPTS = 10;
// A drop-in call nobody answers used to chime every 2.5 seconds until somebody
// dismissed the banner, so a phone left on a table rang all afternoon. The
// banner stays up; the ringing stops after a minute.
const RING_MAX_MS = 60_000;

export type CallStatus = 'connecting' | 'connected' | 'ended' | 'error';
/** Why a private chat call did not connect: a peer failed verification, or the chat is locked. */
export type CallProblem = 'unverified' | 'locked';

export const LOCKED_MESSAGE =
  'Unlock your private chat to join this call. Its calls are checked with the chat\'s key, so they cannot connect while it is locked.';

export interface CallPeer extends CallParticipant {
  stream: MediaStream | null;
  hasVideo: boolean;
  connection: RTCPeerConnectionState;
  /** A private chat call: this peer proved its connection with the chat's key. */
  verified?: boolean;
}

/** An error that says which private-call problem it is, so the panel can explain it. */
class CallProblemError extends Error {
  readonly problem: CallProblem;

  constructor(message: string, problem: CallProblem) {
    super(message);
    this.problem = problem;
  }
}

export interface CallInfo {
  room: string;
  name: string;
  status: CallStatus;
  error: string | null;
  startedAt: number;
  /** You started this call and are ringing the others. */
  outgoing?: boolean;
  /** People who declined the ring. */
  declined?: string[];
  /** Started or answered as a video call: the camera came on with it. */
  video?: boolean;
  /** This phone joined by itself (Drop In); when it ends the app goes back to chat. */
  dropIn?: boolean;
  /** The parents' private chat: every peer is verified with the chat's key. */
  private?: boolean;
  /** Why it did not connect (a private chat call). */
  problem?: CallProblem;
}

export interface StartCallOptions {
  auto?: boolean;
  video?: boolean;
  /** The room is the parents' private chat (the caller knows it): verify the call with its key. */
  private?: boolean;
}

export interface VideoInputDevice {
  deviceId: string;
  label: string;
}

export type ConnectionQualityLevel = 'good' | 'fair' | 'poor' | 'unknown';

export interface ConnectionQuality {
  level: ConnectionQualityLevel;
  /** Round-trip time in milliseconds for the active candidate pair, when available. */
  rttMs: number | null;
  /** True when the active candidate pair is using a relay (TURN). */
  relay: boolean | null;
  /** Packet loss percentage (0-100) for the active candidate pair, when available. */
  packetLoss: number | null;
}

const UNKNOWN_CONNECTION_QUALITY: ConnectionQuality = {
  level: 'unknown',
  rttMs: null,
  relay: null,
  packetLoss: null,
};

/** How often to sample WebRTC stats while connected. */
const STATS_POLL_MS = 2000;

/** RTT thresholds (ms) used to classify connection quality. */
const QUALITY_RTT_GOOD_MS = 180;
const QUALITY_RTT_FAIR_MS = 450;

function qualityRank(level: ConnectionQualityLevel): number {
  switch (level) {
    case 'good': return 0;
    case 'fair': return 1;
    case 'poor': return 2;
    default: return -1;
  }
}

/** Packet loss thresholds (%) used to classify connection quality. */
const QUALITY_LOSS_FAIR_PCT = 2;
const QUALITY_LOSS_POOR_PCT = 5;

function classifyConnectionQuality(rttMs: number | null, relay: boolean | null, packetLoss: number | null): ConnectionQualityLevel {
  if (rttMs === null && relay === null && packetLoss === null) return 'unknown';
  if (rttMs !== null && rttMs > QUALITY_RTT_FAIR_MS) return 'poor';
  if (packetLoss !== null && packetLoss >= QUALITY_LOSS_POOR_PCT) return 'poor';
  if (relay === true) return 'fair';
  if (rttMs !== null && rttMs > QUALITY_RTT_GOOD_MS) return 'fair';
  if (packetLoss !== null && packetLoss >= QUALITY_LOSS_FAIR_PCT) return 'fair';
  return 'good';
}

function worseQuality(a: ConnectionQuality, b: ConnectionQuality): ConnectionQuality {
  // Unknown is not worse than a known reading; prefer known.
  if (a.level === 'unknown') return b;
  if (b.level === 'unknown') return a;
  return qualityRank(b.level) > qualityRank(a.level) ? b : a;
}

interface CallContextValue {
  call: CallInfo | null;
  peers: CallPeer[];
  localStream: MediaStream | null;
  activeCalls: ActiveCall[];
  muted: boolean;
  cameraOn: boolean;
  /** Available camera inputs (populated when camera is on / devices can be enumerated). */
  videoDevices: VideoInputDevice[];
  /** The active camera device id, when known. */
  activeVideoDeviceId: string | null;
  /** Lightweight WebRTC connection quality sampled while the call is connected. */
  connectionQuality: ConnectionQuality;
  /** Join or start a call; ``video`` turns the camera on with it (and rings it as a video call). */
  startCall: (room: string, name: string, options?: StartCallOptions) => Promise<void>;
  endCall: () => void;
  toggleMute: () => void;
  toggleCamera: () => Promise<void>;
  /** Cycle to the next camera (front/rear/USB) without dropping the call. */
  switchCamera: () => Promise<void>;
  /** Select a specific camera device by id without dropping the call. */
  selectCamera: (deviceId: string) => Promise<void>;
}

/**
 * The fallback keeps presentational tests simple. In the app every component
 * sits under CallProvider; a test that renders one panel on its own still gets
 * an inert call button instead of a missing-context crash.
 */
// eslint-disable-next-line react-refresh/only-export-components
export const callFallback: CallContextValue = {
  call: null,
  peers: [],
  localStream: null,
  activeCalls: [],
  muted: false,
  cameraOn: false,
  videoDevices: [],
  activeVideoDeviceId: null,
  connectionQuality: UNKNOWN_CONNECTION_QUALITY,
  startCall: async () => {},
  endCall: () => {},
  toggleMute: () => {},
  toggleCamera: async () => {},
  switchCamera: async () => {},
  selectCamera: async () => {},
};

const CallContext = createContext<CallContextValue | null>(null);

// eslint-disable-next-line react-refresh/only-export-components
export function useCall(): CallContextValue {
  return useContext(CallContext) ?? callFallback;
}

function nativeServerUrl(): string {
  if (Capacitor.isNativePlatform()) {
    return storageGetSync('jarvis_server_url') || 'http://localhost';
  }
  return window.location.origin;
}

/** The signalling URL for one room. Exported so it can be unit-tested. */
// eslint-disable-next-line react-refresh/only-export-components
export function callSocketUrl(baseUrl: string, token: string, room: string, name: string): string {
  const url = new URL('/api/communication/calls/ws', baseUrl);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('token', token);
  url.searchParams.set('room', room);
  url.searchParams.set('name', name);
  return url.toString();
}

/**
 * What a console warning may say about an error: its name and message, never the object. A WebRTC error can
 * carry the SDP or candidate it choked on, and those name the device's addresses.
 */
function errorName(error: unknown): string {
  if (error instanceof Error) return `${error.name}: ${error.message}`.slice(0, 200).replace(/\d{1,3}(?:\.\d{1,3}){3}/g, '<address>');
  return 'unknown error';
}

function messageError(error: unknown): string {
  return error instanceof Error ? error.message : 'The call could not start.';
}

interface PeerConnection {
  id: string;
  username: string;
  name: string;
  muted: boolean;
  camera: boolean;
  polite: boolean;
  makingOffer: boolean;
  ignoreOffer: boolean;
  connection: RTCPeerConnectionState;
  stream: MediaStream | null;
  pc: RTCPeerConnection;
  pendingIce: RTCIceCandidateInit[];
  /** A private chat call: proves this peer's fingerprints; null elsewhere. */
  verifier: PeerVerifier | null;
  /** Tracks held back from an unverified peer: its sender carries nothing until it is verified. */
  held: Map<RTCRtpSender, MediaStreamTrack>;
  verifyTimer: number | null;
}

interface CallEvents {
  onPeers: (peers: CallPeer[]) => void;
  onLocalStream: (stream: MediaStream | null) => void;
  onEnded: (message: string, problem?: CallProblem) => void;
  onDeclined?: (name: string) => void;
}

/**
 * Who a signalling message is about: its "from", else the person it carries, else its "id". An older
 * server sent peer-joined and peer-state without "from", and dropping them left the newcomer nameless
 * ("Family member"), a leaver's tile up, and mute or camera changes unseen.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function signalSender(message: Record<string, unknown>): string {
  if (typeof message.from === 'string' && message.from) return message.from;
  const carried = message.peer as Record<string, unknown> | undefined;
  if (typeof carried?.id === 'string' && carried.id) return carried.id;
  return typeof message.id === 'string' ? message.id : '';
}

function participant(value: unknown): CallParticipant | null {
  if (!value || typeof value !== 'object') return null;
  const raw = value as Record<string, unknown>;
  if (typeof raw.id !== 'string' || !raw.id) return null;
  return {
    id: raw.id,
    username: typeof raw.username === 'string' ? raw.username : '',
    name: typeof raw.name === 'string' ? raw.name : 'Family member',
    muted: Boolean(raw.muted),
    camera: Boolean(raw.camera),
  };
}

/**
 * One browser's side of a mesh call.
 *
 * The gateway is a signalling relay, never a media server. Each peer has one
 * RTCPeerConnection and the browser's perfect-negotiation pattern keeps the
 * two sides from deadlocking when both happen to offer at once.
 */
// eslint-disable-next-line react-refresh/only-export-components
export class CallSession {
  roomName: string;
  /** How many people were already in the call when this browser joined. */
  peersAtJoin = 0;

  private readonly token: string;
  private readonly room: string;
  private readonly events: CallEvents;
  private ws: WebSocket | null = null;
  private selfId = '';
  private iceServers: RTCIceServer[] = [];
  private peers = new Map<string, PeerConnection>();
  private localStream: MediaStream | null = null;
  /** Whether this session told callSession that a call is live. */
  private callRegistered = false;
  private muted = false;
  private camera = false;
  private closed = false;
  private pingTimer: number | null = null;
  /** The active camera device when video is on (for in-call switching). */
  private currentVideoDeviceId: string | null = null;
  /** Best-effort facing hint used when deviceIds are unavailable. */
  private videoFacing: 'user' | 'environment' = 'user';
  /** The private chat's call key (derived on this device from the chat's key), or null. */
  private readonly callKey: CryptoKey | null;
  /** Verify every peer with ``callKey`` (the parents' private chat). */
  privateRoom: boolean;

  constructor(
    token: string, room: string, name: string, events: CallEvents,
    options: { private?: boolean; callKey?: CryptoKey | null } = {},
  ) {
    this.token = token;
    this.room = room;
    this.roomName = name || 'Family call';
    this.events = events;
    this.callKey = options.callKey ?? null;
    this.privateRoom = Boolean(options.private);
  }

  /**
   * ``micAttempts`` > 1 for a drop-in: the phone answers it from the background, and Android lends the
   * microphone only once the drop-in's foreground service is up, a moment after the app is told to join.
   * Asking again shortly instead of giving up is what keeps a drop-in from ever needing a tap.
   */
  async start(micAttempts = 1, connectTimeoutMs = 15_000): Promise<void> {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('This device cannot make an audio call.');
    }
    for (let attempt = 1; ; attempt++) {
      try {
        this.localStream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          video: false,
        });
        break;
      } catch (error) {
        if (this.closed) throw new Error('The call ended.', { cause: error });
        const name = error instanceof Error ? error.name : '';
        // Permission denied is definitive: retrying only creates a long auto-connect hang.
        const refused = name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError';
        if (refused || attempt >= micAttempts) {
          console.warn('[calls] microphone_refused', errorName(error));
          throw new Error('Microphone permission is needed to join a family call.', { cause: error });
        }
        await new Promise((resolve) => window.setTimeout(resolve, DROP_IN_MIC_RETRY_MS));
      }
    }
    this.events.onLocalStream(this.localStream);
    if (!this.callRegistered) {
      this.callRegistered = true;
      callStarted();
    }

    const url = callSocketUrl(nativeServerUrl(), this.token, this.room, this.roomName);
    await this.connect(url, connectTimeoutMs);
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;

    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }

    this.localStream?.getTracks().forEach((track) => track.stop());
    this.localStream = null;
    if (this.callRegistered) {
      this.callRegistered = false;
      callEnded();
      if (!phoneCallActive() && phoneAudioAvailable()) {
        void MediaSession.resetCommunicationMode({ callActive: false }).catch(() => {});
      }
    }

    for (const peer of this.peers.values()) {
      if (peer.verifyTimer !== null) window.clearTimeout(peer.verifyTimer);
      peer.pc.onicecandidate = null;
      peer.pc.onnegotiationneeded = null;
      peer.pc.ontrack = null;
      peer.pc.onconnectionstatechange = null;
      peer.pc.close();
    }
    this.peers.clear();

    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      ws.onerror = null;
      ws.onmessage = null;
      ws.close();
    }

    this.events.onPeers([]);
    this.events.onLocalStream(null);
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
    this.localStream?.getAudioTracks().forEach((track) => {
      track.enabled = !muted;
    });
    this.sendState();
  }

  private videoConstraints(deviceId?: string | null, facing?: 'user' | 'environment'): MediaTrackConstraints {
    const base: MediaTrackConstraints = { width: { ideal: 1280 }, height: { ideal: 720 } };
    if (deviceId) return { ...base, deviceId: { exact: deviceId } };
    if (facing) return { ...base, facingMode: { ideal: facing } };
    return base;
  }

  private rememberVideoTrack(track: MediaStreamTrack): void {
    const settings = typeof track.getSettings === 'function' ? track.getSettings() : {};
    if (settings.deviceId) this.currentVideoDeviceId = settings.deviceId;
    const facing = settings.facingMode;
    if (facing === 'user' || facing === 'environment') this.videoFacing = facing;
  }

  /** Replace the outgoing video track on every peer (and held senders) without renegotiation. */
  private async replaceOutgoingVideoTrack(newTrack: MediaStreamTrack, oldTrack: MediaStreamTrack | null): Promise<void> {
    for (const peer of this.peers.values()) {
      let replaced = false;
      for (const sender of peer.pc.getSenders()) {
        if (sender.track === oldTrack || (sender.track?.kind === 'video' && oldTrack === null)) {
          await sender.replaceTrack(newTrack);
          replaced = true;
        }
      }
      for (const [heldSender, heldTrack] of peer.held) {
        if (heldTrack === oldTrack || (heldTrack.kind === 'video' && oldTrack === null)) {
          await heldSender.replaceTrack(newTrack);
          peer.held.set(heldSender, newTrack);
          replaced = true;
        }
      }
      if (!replaced) {
        // No existing video sender (camera was off before) -- attach normally.
        this.attachTrack(peer, newTrack);
      }
    }
  }

  async setCamera(enabled: boolean): Promise<void> {
    if (this.closed || this.camera === enabled) return;

    if (enabled) {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error('This device cannot use a camera.');
      }
      const video = await navigator.mediaDevices.getUserMedia({
        video: this.videoConstraints(this.currentVideoDeviceId, this.videoFacing),
        audio: false,
      });
      const track = video.getVideoTracks()[0];
      if (!track) {
        video.getTracks().forEach((t) => t.stop());
        throw new Error('No camera was available.');
      }
      if (this.closed) {
        track.stop();
        return;
      }

      if (!this.localStream) this.localStream = new MediaStream();
      this.localStream.addTrack(track);
      for (const peer of this.peers.values()) {
        this.attachTrack(peer, track);
      }
      this.rememberVideoTrack(track);
      this.camera = true;
      this.events.onLocalStream(new MediaStream(this.localStream.getTracks()));
      this.sendState();
      return;
    }

    const videoTracks = this.localStream?.getVideoTracks() ?? [];
    for (const track of videoTracks) {
      for (const peer of this.peers.values()) {
        const sender = peer.pc.getSenders().find((candidate) => candidate.track === track);
        if (sender) peer.pc.removeTrack(sender);
        for (const [heldSender, heldTrack] of peer.held) {
          if (heldTrack !== track) continue;
          peer.held.delete(heldSender);
          peer.pc.removeTrack(heldSender);
        }
      }
      this.localStream?.removeTrack(track);
      track.stop();
    }
    this.camera = false;
    this.currentVideoDeviceId = null;
    this.events.onLocalStream(
      this.localStream ? new MediaStream(this.localStream.getTracks()) : null,
    );
    this.sendState();
  }

  /** Whether the camera is on: a switch that could not reopen one leaves it off. */
  get cameraOn(): boolean {
    return this.camera;
  }

  /** The active camera device id, when known. */
  get currentVideoDevice(): string | null {
    return this.currentVideoDeviceId;
  }

  /** List available video input devices. Labels may be blank until camera permission is granted. */
  async listVideoDevices(): Promise<Array<{ deviceId: string; label: string }>> {
    if (!navigator.mediaDevices?.enumerateDevices) return [];
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices
      .filter((device) => device.kind === 'videoinput')
      .map((device, index) => ({
        deviceId: device.deviceId,
        label: device.label || `Camera ${index + 1}`,
      }));
  }

  /**
   * Switch to a specific camera device by id. Keeps the call live by replacing the outgoing
   * track on existing senders (same stop-before-open pattern as switchCamera for Android WebView).
   */
  async selectVideoDevice(deviceId: string): Promise<void> {
    if (!deviceId) return;
    if (this.closed || !this.camera) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('This device cannot switch cameras.');
    }
    const oldTrack = this.localStream?.getVideoTracks()[0] ?? null;
    const prevDeviceId = oldTrack?.getSettings?.()?.deviceId || this.currentVideoDeviceId || null;
    const prevFacing = this.videoFacing;
    if (deviceId && deviceId === prevDeviceId) return;

    // Stop the current track first: Android WebView (Camera2) allows only one open camera.
    if (oldTrack) oldTrack.stop();

    let video: MediaStream | null = null;
    try {
      video = await navigator.mediaDevices.getUserMedia({
        video: this.videoConstraints(deviceId, undefined),
        audio: false,
      });
    } catch {
      // Stale/unavailable id: fall back to reopening the previous camera.
    }
    if (!video) {
      try {
        video = await navigator.mediaDevices.getUserMedia({
          video: this.videoConstraints(prevDeviceId, prevFacing),
          audio: false,
        });
      } catch {
        await this.setCamera(false);
        throw new Error('The selected camera could not be opened, so the video is off.');
      }
    }

    const newTrack = video.getVideoTracks()[0];
    if (!newTrack) {
      video.getTracks().forEach((t) => t.stop());
      await this.setCamera(false);
      throw new Error('No camera was available.');
    }
    if (this.closed) {
      newTrack.stop();
      return;
    }

    try {
      await this.replaceOutgoingVideoTrack(newTrack, oldTrack);
    } catch (error) {
      newTrack.stop();
      await this.setCamera(false);
      throw error;
    }

    if (oldTrack) this.localStream?.removeTrack(oldTrack);
    if (!this.localStream) this.localStream = new MediaStream();
    this.localStream.addTrack(newTrack);
    this.rememberVideoTrack(newTrack);
    this.camera = true;
    this.events.onLocalStream(new MediaStream(this.localStream.getTracks()));
  }

  /**
   * Cycle to the next available camera (front/rear/USB) without dropping the call.
   * Replaces the outgoing video track on existing senders so peers keep receiving.
   *
   * The current track is stopped before the next camera is opened: on Android WebView
   * (Camera2) the hardware lets only one camera be open at a time, so opening the
   * second one while the first is still live fails. If no camera can be opened
   * afterwards, the one that was on is reopened; if even that fails, the camera goes
   * off cleanly (senders released, peers told) instead of leaving a dead track behind.
   */
  async switchCamera(): Promise<void> {
    if (this.closed || !this.camera) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('This device cannot switch cameras.');
    }

    const oldTrack = this.localStream?.getVideoTracks()[0] ?? null;
    const prevDeviceId = oldTrack?.getSettings?.()?.deviceId || this.currentVideoDeviceId || null;
    const prevFacing = this.videoFacing;
    let nextDeviceId: string | null = null;
    let nextFacing: 'user' | 'environment' | undefined;

    try {
      const devices = (await navigator.mediaDevices.enumerateDevices?.()) ?? [];
      const inputs = devices.filter((d) => d.kind === 'videoinput');
      if (inputs.length > 1) {
        const idx = prevDeviceId ? inputs.findIndex((d) => d.deviceId === prevDeviceId) : -1;
        const next = inputs[(idx + 1) % inputs.length];
        nextDeviceId = next.deviceId;
      } else {
        // Single or unknown device: toggle facingMode as a best-effort fallback.
        nextFacing = prevFacing === 'user' ? 'environment' : 'user';
      }
    } catch {
      nextFacing = prevFacing === 'user' ? 'environment' : 'user';
    }

    // Stop the current track first: Android WebView (Camera2) allows only one open
    // camera, and opening the next one while this is still live fails on that lock.
    if (oldTrack) oldTrack.stop();

    let video: MediaStream | null = null;
    try {
      video = await navigator.mediaDevices.getUserMedia({
        video: this.videoConstraints(nextDeviceId, nextFacing),
        audio: false,
      });
    } catch {
      // If exact deviceId failed (stale id), fall back to facingMode toggle.
      if (nextDeviceId) {
        try {
          video = await navigator.mediaDevices.getUserMedia({
            video: this.videoConstraints(null, prevFacing === 'user' ? 'environment' : 'user'),
            audio: false,
          });
        } catch {
          // Nothing opened yet: the camera that was on gets one more chance below.
        }
      }
    }
    if (!video) {
      // Put the camera that was on back, so a failed switch does not end the video.
      try {
        video = await navigator.mediaDevices.getUserMedia({
          video: this.videoConstraints(prevDeviceId, prevFacing),
          audio: false,
        });
      } catch {
        // No camera can be opened at all: end the video cleanly rather than leave the
        // stopped track on the senders.
        await this.setCamera(false);
        throw new Error('The camera could not be switched, so the video is off.');
      }
    }

    const newTrack = video.getVideoTracks()[0];
    if (!newTrack) {
      video.getTracks().forEach((t) => t.stop());
      await this.setCamera(false);
      throw new Error('No camera was available.');
    }
    if (this.closed) {
      newTrack.stop();
      return;
    }

    try {
      await this.replaceOutgoingVideoTrack(newTrack, oldTrack);
    } catch (error) {
      newTrack.stop();
      // The switch failed midway: end the camera cleanly instead of leaving a dead
      // track on the senders.
      await this.setCamera(false);
      throw error;
    }

    if (oldTrack) this.localStream?.removeTrack(oldTrack);
    if (!this.localStream) this.localStream = new MediaStream();
    this.localStream.addTrack(newTrack);
    this.rememberVideoTrack(newTrack);
    this.camera = true;
    this.events.onLocalStream(new MediaStream(this.localStream.getTracks()));
    // No sendState() needed: camera on/off state didn't change, only the device did.
  }

  private connect(url: string, timeoutMs = 15_000): Promise<void> {
    return new Promise((resolve, reject) => {
      let settled = false;
      const ws = new WebSocket(url);
      this.ws = ws;

      const timer = window.setTimeout(() => {
        if (settled) return;
        settled = true;
        reject(new Error('The call did not answer. Check that Jarvis is online.'));
        this.close();
      }, timeoutMs);

      const succeed = () => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        resolve();
      };
      const fail = (message: string, problem?: CallProblem) => {
        if (settled) {
          if (!this.closed) {
            this.events.onEnded(message, problem);
            this.close();
          }
          return;
        }
        settled = true;
        window.clearTimeout(timer);
        // Stop the close handler from turning the server's explanation into a
        // generic "connection lost" before the provider can show it.
        ws.onclose = null;
        ws.onerror = null;
        ws.onmessage = null;
        try {
          ws.close();
        } catch {
          // The socket may already be closed.
        }
        reject(problem ? new CallProblemError(message, problem) : new Error(message));
      };

      ws.onmessage = (event) => {
        let message: Record<string, unknown>;
        try {
          message = JSON.parse(String(event.data)) as Record<string, unknown>;
        } catch {
          return;
        }
        const type = typeof message.type === 'string' ? message.type : '';

        if (type === 'welcome') {
          this.selfId = typeof (message.self as Record<string, unknown> | undefined)?.id === 'string'
            ? String((message.self as Record<string, unknown>).id)
            : '';
          if (typeof message.name === 'string' && message.name) this.roomName = message.name;
          if (message.private === true) {
            // The gateway says this is the parents' private chat: never connect unverified.
            rememberPrivateRoom(this.room);
            this.privateRoom = true;
          }
          if (this.privateRoom && !this.callKey) {
            fail(LOCKED_MESSAGE, 'locked');
            return;
          }
          this.iceServers = Array.isArray(message.ice_servers)
            ? (message.ice_servers as RTCIceServer[])
            : [];
          const peers = Array.isArray(message.peers) ? message.peers : [];
          this.peersAtJoin = peers.length;
          for (const value of peers) {
            const info = participant(value);
            if (info) this.addPeer(info);
          }
          this.sendState();
          this.pingTimer = window.setInterval(() => this.send({ type: 'ping' }), 20_000);
          succeed();
          return;
        }

        if (type === 'error') {
          fail(typeof message.message === 'string' ? message.message : 'The call could not start.');
          return;
        }

        this.handleSignal(type, message);
      };

      ws.onerror = () => {
        fail('Could not reach the call service.');
      };

      ws.onclose = () => {
        if (!settled) {
          fail('The call service closed the connection.');
        } else if (!this.closed) {
          this.events.onEnded('The call ended because the connection was lost.');
          this.close();
        }
      };
    });
  }

  private handleSignal(type: string, message: Record<string, unknown>): void {
    if (type === 'declined') {
      this.events.onDeclined?.(typeof message.name === 'string' && message.name ? message.name : 'Someone');
      return;
    }
    const from = signalSender(message);
    if (!from) return;

    if (type === 'peer-joined') {
      const info = participant(message.peer);
      if (info) this.addPeer(info);
      return;
    }

    if (type === 'peer-left') {
      this.removePeer(from);
      return;
    }

    if (type === 'peer-state') {
      const info = participant(message.peer);
      const peer = this.peers.get(from);
      if (info && peer) {
        peer.muted = info.muted;
        peer.camera = info.camera;
        this.emitPeers();
      }
      return;
    }

    if (type === 'offer' && message.sdp) {
      void this.handleOffer(from, message.sdp as RTCSessionDescriptionInit);
      return;
    }

    if (type === 'answer' && message.sdp) {
      void this.handleAnswer(from, message.sdp as RTCSessionDescriptionInit);
      return;
    }

    if (type === 'ice' && message.candidate) {
      void this.handleIce(from, message.candidate as RTCIceCandidateInit);
      return;
    }

    if (type === 'auth' && this.privateRoom) {
      let peer = this.peers.get(from);
      if (!peer) {
        this.addPeer({ id: from, username: '', name: 'Family member', muted: false, camera: false });
        peer = this.peers.get(from);
      }
      if (!peer?.verifier) return;
      if (peer.verifier.receive(message.auth) !== 'ok') {
        this.unverified();
        return;
      }
      void this.advanceAuth(peer);
    }
  }

  /** Add a local track for a peer. An unverified private-call peer gets an empty sender until it is verified. */
  private attachTrack(peer: PeerConnection, track: MediaStreamTrack): void {
    const stream = this.localStream as MediaStream;
    if (peer.verifier && !peer.verifier.verified) {
      const transceiver = peer.pc.addTransceiver(track.kind, { direction: 'sendrecv', streams: [stream] });
      peer.held.set(transceiver.sender, track);
      return;
    }
    peer.pc.addTrack(track, stream);
  }

  /**
   * Move a private call's verification on: send this side's proof once both descriptions are known, check
   * the peer's, and refuse the call when it fails or a later description names another certificate.
   */
  private async advanceAuth(peer: PeerConnection): Promise<void> {
    const verifier = peer.verifier;
    if (!verifier || this.closed) return;
    const local = sdpFingerprints(peer.pc.localDescription?.sdp);
    const remote = sdpFingerprints(peer.pc.remoteDescription?.sdp);
    try {
      const proof = await verifier.prove(local, remote);
      if (proof) this.send({ type: 'auth', to: peer.id, auth: proof });
      const wasVerified = verifier.verified;
      const result = await verifier.check(local, remote);
      if (result === 'failed') {
        this.unverified();
        return;
      }
      if (result === 'verified' && !wasVerified) await this.release(peer);
    } catch {
      this.unverified();
    }
  }

  /**
   * Unified Plan (`setRemoteDescription(offer)`) never matches an incoming remote m-line
   * to a transceiver created by `addTransceiver()` (used for held tracks on unverified
   * private calls): Chromium leaves our `addTransceiver()` unassociated (`mid === null`)
   * and creates a new `recvonly` transceiver for the remote m-line. Rebind held (or
   * unassociated local) tracks onto the matched remote transceiver as `sendrecv` BEFORE
   * creating the SDP answer so the answering side sends audio immediately once verified.
   */
  private async reconcileIncomingTransceivers(peer: PeerConnection): Promise<void> {
    const transceivers = typeof peer.pc.getTransceivers === 'function' ? peer.pc.getTransceivers() : [];
    if (transceivers.length === 0) return;

    for (const [heldSender, track] of [...peer.held.entries()]) {
      const heldTx = transceivers.find((t) => t.sender === heldSender);
      if (heldTx && heldTx.mid !== null) {
        if (heldTx.direction === 'recvonly' || heldTx.direction === 'inactive') {
          heldTx.direction = 'sendrecv';
        }
        continue;
      }
      const remoteTx = transceivers.find(
        (t) => t !== heldTx
          && t.mid !== null
          && !peer.held.has(t.sender)
          && t.sender.track === null
          && t.receiver?.track?.kind === track.kind,
      );
      if (!remoteTx) continue;
      peer.held.delete(heldSender);
      try {
        heldTx?.stop?.();
      } catch {
        // Already stopped or unsupported in mock.
      }
      remoteTx.direction = 'sendrecv';
      peer.held.set(remoteTx.sender, track);
    }

    if (peer.verifier && !peer.verifier.verified) return;
    for (const track of this.localStream?.getTracks() ?? []) {
      const localTx = transceivers.find((t) => t.sender.track === track);
      if (localTx && localTx.mid !== null) {
        if (localTx.direction === 'recvonly' || localTx.direction === 'inactive') {
          localTx.direction = 'sendrecv';
        }
        continue;
      }
      const remoteTx = transceivers.find(
        (t) => t !== localTx
          && t.mid !== null
          && t.sender.track === null
          && t.receiver?.track?.kind === track.kind,
      );
      if (!remoteTx) continue;
      if (localTx) {
        try {
          peer.pc.removeTrack(localTx.sender);
        } catch {
          // Already removed.
        }
        try {
          localTx.stop?.();
        } catch {
          // Already stopped.
        }
      }
      remoteTx.direction = 'sendrecv';
      await remoteTx.sender.replaceTrack(track);
    }
  }

  /** A verified peer: send it the held tracks and show what it sends. */
  private async release(peer: PeerConnection): Promise<void> {
    if (peer.verifyTimer !== null) {
      window.clearTimeout(peer.verifyTimer);
      peer.verifyTimer = null;
    }
    const held = [...peer.held];
    peer.held.clear();
    const transceivers = typeof peer.pc.getTransceivers === 'function' ? peer.pc.getTransceivers() : [];
    let needsNegotiation = false;
    for (const [sender, track] of held) {
      if (this.closed) return;
      const tx = transceivers.find((t) => t.sender === sender);
      if (tx && (tx.direction === 'recvonly' || tx.direction === 'inactive')) {
        tx.direction = 'sendrecv';
        needsNegotiation = true;
      }
      await sender.replaceTrack(track);
      if (
        tx
        && (tx.mid === null
          || (tx.currentDirection && tx.currentDirection !== 'sendrecv' && tx.currentDirection !== 'sendonly'))
      ) {
        needsNegotiation = true;
      }
    }
    if (needsNegotiation && !this.closed && peer.pc.signalingState === 'stable') {
      void this.negotiate(peer);
    }
    this.emitPeers();
  }

  private unverified(): void {
    if (this.closed) return;
    this.events.onEnded(UNVERIFIED_MESSAGE, 'unverified');
    this.close();
  }

  private addPeer(info: CallParticipant): void {
    const existing = this.peers.get(info.id);
    if (existing) {
      existing.username = info.username || existing.username;
      existing.name = info.name || existing.name;
      existing.muted = info.muted;
      existing.camera = info.camera;
      this.emitPeers();
      return;
    }

    const pc = new RTCPeerConnection({ iceServers: this.iceServers });
    const peer: PeerConnection = {
      id: info.id,
      username: info.username,
      name: info.name,
      muted: info.muted,
      camera: info.camera,
      // A deterministic side rolls back on glare; the other keeps its offer.
      polite: this.selfId.localeCompare(info.id) > 0,
      makingOffer: false,
      ignoreOffer: false,
      connection: pc.connectionState,
      stream: null,
      pc,
      pendingIce: [],
      verifier: this.privateRoom && this.callKey ? new PeerVerifier(this.callKey, this.room) : null,
      held: new Map(),
      verifyTimer: null,
    };
    this.peers.set(info.id, peer);

    this.localStream?.getTracks().forEach((track) => this.attachTrack(peer, track));
    if (peer.verifier) {
      this.send({ type: 'auth', to: info.id, auth: peer.verifier.hello() });
      peer.verifyTimer = window.setTimeout(() => {
        peer.verifyTimer = null;
        if (!peer.verifier?.verified) this.unverified();
      }, VERIFY_TIMEOUT_MS);
    }

    pc.onicecandidate = (event) => {
      if (event.candidate) {
        this.send({
          type: 'ice',
          to: info.id,
          candidate: event.candidate.toJSON(),
        });
      }
    };

    pc.onnegotiationneeded = () => {
      void this.negotiate(peer);
    };

    pc.ontrack = (event) => {
      let stream = event.streams[0] ?? peer.stream;
      if (!stream) stream = new MediaStream();
      if (!stream.getTracks().some((track) => track.id === event.track.id)) {
        stream.addTrack(event.track);
      }
      peer.stream = stream;
      const update = () => this.emitPeers();
      event.track.addEventListener('mute', update);
      event.track.addEventListener('unmute', update);
      event.track.addEventListener('ended', update);
      this.emitPeers();
    };

    pc.onconnectionstatechange = () => {
      peer.connection = pc.connectionState;
      this.emitPeers();
    };

    this.emitPeers();
  }

  private removePeer(id: string): void {
    const peer = this.peers.get(id);
    if (!peer) return;
    if (peer.verifyTimer !== null) window.clearTimeout(peer.verifyTimer);
    peer.pc.close();
    this.peers.delete(id);
    this.emitPeers();
  }

  private async negotiate(peer: PeerConnection): Promise<void> {
    if (this.closed || peer.pc.signalingState === 'closed') return;
    try {
      peer.makingOffer = true;
      await peer.pc.setLocalDescription();
      if (peer.pc.localDescription) {
        this.send({ type: 'offer', to: peer.id, sdp: peer.pc.localDescription });
      }
    } catch (error) {
      console.warn('[call] could not create an offer:', errorName(error));
    } finally {
      peer.makingOffer = false;
    }
    void this.advanceAuth(peer);
  }

  private async handleOffer(from: string, description: RTCSessionDescriptionInit): Promise<void> {
    let peer = this.peers.get(from);
    if (!peer) {
      this.addPeer({ id: from, username: '', name: 'Family member', muted: false, camera: false });
      peer = this.peers.get(from);
    }
    if (!peer) return;

    const collision = peer.makingOffer || peer.pc.signalingState !== 'stable';
    peer.ignoreOffer = !peer.polite && collision;
    if (peer.ignoreOffer) return;

    try {
      if (collision && peer.polite) {
        await peer.pc.setLocalDescription({ type: 'rollback' });
      }
      await peer.pc.setRemoteDescription(description);
      await this.reconcileIncomingTransceivers(peer);
      await this.flushIce(peer);
      await peer.pc.setLocalDescription();
      if (peer.pc.localDescription) {
        this.send({ type: 'answer', to: from, sdp: peer.pc.localDescription });
      }
    } catch (error) {
      console.warn('[call] could not answer:', errorName(error));
    }
    void this.advanceAuth(peer);
  }

  private async handleAnswer(from: string, description: RTCSessionDescriptionInit): Promise<void> {
    const peer = this.peers.get(from);
    if (!peer || peer.pc.signalingState !== 'have-local-offer') return;
    try {
      await peer.pc.setRemoteDescription(description);
      await this.flushIce(peer);
    } catch (error) {
      console.warn('[call] could not use the answer:', errorName(error));
    }
    void this.advanceAuth(peer);
  }

  private async handleIce(from: string, candidate: RTCIceCandidateInit): Promise<void> {
    const peer = this.peers.get(from);
    if (!peer) return;
    if (!peer.pc.remoteDescription) {
      peer.pendingIce.push(candidate);
      return;
    }
    try {
      await peer.pc.addIceCandidate(candidate);
    } catch (error) {
      if (!peer.ignoreOffer) console.warn('[call] could not add an ICE candidate:', errorName(error));
    }
  }

  private async flushIce(peer: PeerConnection): Promise<void> {
    const pending = peer.pendingIce.splice(0);
    for (const candidate of pending) {
      try {
        await peer.pc.addIceCandidate(candidate);
      } catch (error) {
        if (!peer.ignoreOffer) console.warn('[call] could not add a queued ICE candidate:', errorName(error));
      }
    }
  }

  private emitPeers(): void {
    this.events.onPeers(
      Array.from(this.peers.values()).map((peer) => {
        // Nothing an unverified private-call peer sends is played or shown.
        const stream = peer.verifier && !peer.verifier.verified ? null : peer.stream;
        return {
          id: peer.id,
          username: peer.username,
          name: peer.name,
          muted: peer.muted,
          camera: peer.camera,
          stream,
          hasVideo: Boolean(stream?.getVideoTracks().some((track) => track.readyState === 'live' && !track.muted)),
          connection: peer.connection,
          ...(peer.verifier ? { verified: peer.verifier.verified } : {}),
        };
      }),
    );
  }

  /**
   * Sample WebRTC stats across all peer connections and summarize connection quality.
   * Prefers the selected/nominated candidate pair; falls back to any succeeded pair.
   */
  async getConnectionQuality(): Promise<ConnectionQuality> {
    const peerConnections = Array.from(this.peers.values());
    if (peerConnections.length === 0) return UNKNOWN_CONNECTION_QUALITY;

    let overall: ConnectionQuality = UNKNOWN_CONNECTION_QUALITY;

    for (const peer of peerConnections) {
      try {
        const report = await peer.pc.getStats();
        const stats = this.readStatsReport(report);
        const pair = this.pickCandidatePair(stats);
        if (!pair) continue;
        const rttSeconds = typeof pair.currentRoundTripTime === 'number' ? pair.currentRoundTripTime : null;
        const rttMs = rttSeconds !== null ? Math.max(0, Math.round(rttSeconds * 1000)) : null;
        const local = pair.localCandidateId ? stats.get(String(pair.localCandidateId)) : undefined;
        const relay = local ? String(local.candidateType || '') === 'relay' : null;
        // Packet loss: sum the inbound RTP stats across the pair. Best-effort;
        // stats absent or missing fields leave the loss unknown rather than invented.
        let packetsReceived = 0;
        let packetsLost = 0;
        for (const stat of stats.values()) {
          const type = String(stat.type || '');
          if (type !== 'inbound-rtp' && type !== 'remote-inbound-rtp') continue;
          if (typeof stat.packetsReceived === 'number') packetsReceived += stat.packetsReceived;
          if (typeof stat.packetsLost === 'number') packetsLost += stat.packetsLost;
        }
        const total = packetsReceived + packetsLost;
        const packetLoss = total > 0 ? Math.round((packetsLost / total) * 100) : null;
        const level = classifyConnectionQuality(rttMs, relay, packetLoss);
        overall = worseQuality(overall, { level, rttMs, relay, packetLoss });
      } catch {
        // Stats are best-effort; one peer failing must not break the overlay.
      }
    }

    return overall;
  }

  private readStatsReport(report: unknown): Map<string, Record<string, unknown>> {
    const map = new Map<string, Record<string, unknown>>();
    if (!report || typeof report !== 'object') return map;
    const maybe = report as { forEach?: (cb: (value: unknown) => void) => void; values?: () => IterableIterator<unknown> };
    if (typeof maybe.forEach === 'function') {
      maybe.forEach((value) => {
        if (value && typeof value === 'object') {
          const record = value as Record<string, unknown>;
          if (typeof record.id === 'string') map.set(record.id, record);
        }
      });
      return map;
    }
    if (typeof maybe.values === 'function') {
      for (const value of maybe.values()) {
        if (value && typeof value === 'object') {
          const record = value as Record<string, unknown>;
          if (typeof record.id === 'string') map.set(record.id, record);
        }
      }
    }
    return map;
  }

  private pickCandidatePair(stats: Map<string, Record<string, unknown>>): Record<string, unknown> | null {
    let fallback: Record<string, unknown> | null = null;
    for (const stat of stats.values()) {
      if (String(stat.type) !== 'candidate-pair') continue;
      const state = String(stat.state || '');
      const nominated = stat.nominated === true;
      const selected = stat.selected === true;
      if ((nominated || selected) && state === 'succeeded') return stat;
      if (!fallback && state === 'succeeded') fallback = stat;
    }
    return fallback;
  }

  private sendState(): void {
    this.send({ type: 'state', muted: this.muted, camera: this.camera });
  }

  private send(payload: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload));
    }
  }
}

function elapsed(startedAt: number, now: number): string {
  const total = Math.max(0, Math.floor((now - startedAt) / 1000));
  const seconds = total % 60;
  const minutes = Math.floor(total / 60) % 60;
  const hours = Math.floor(total / 3600);
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}

function CallVideo({ stream, muted = false, className }: { stream: MediaStream; muted?: boolean; className: string }) {
  const ref = useRef<HTMLVideoElement | null>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    element.srcObject = stream;
    void element.play().catch(() => {
      // Autoplay is best-effort; the user gesture that started the call
      // normally lets it play immediately.
    });
  }, [stream]);
  return <video ref={ref} autoPlay playsInline muted={muted} className={className} />;
}

function PeerTile({ peer, large = false, onPin, pinned = false }: { peer: CallPeer; large?: boolean; onPin?: (e: React.MouseEvent<HTMLButtonElement>) => void; pinned?: boolean }) {
  // The person's picture and name from the family directory (the one chat uses); the call's own name when
  // the directory has none.
  const person = useFamilyDirectory()(peer.username || peer.name);
  const name = person?.display_name || peer.name;
  return (
    <div
      className={`relative overflow-hidden rounded-2xl border border-white/10 bg-slate-900 ${large ? 'aspect-[4/5] min-h-[16rem] sm:aspect-video' : 'aspect-square'}`}
      data-testid={`call-peer-${peer.id}`}
    >
      {peer.stream && (
        <CallVideo
          stream={peer.stream}
          className={peer.hasVideo ? 'h-full w-full object-cover' : 'pointer-events-none absolute h-px w-px opacity-0'}
        />
      )}
      {!peer.hasVideo && (
        <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-800 to-slate-950">
          <UserAvatar username={person?.username || peer.username || name} avatar={person?.avatar} name={name} size={large ? 72 : 56} />
          <span className="max-w-full break-words px-3 text-center text-sm font-semibold text-slate-100">{name}</span>
          <span className="text-[11px] text-slate-400" data-testid={`call-peer-connection-${peer.id}`}>
            {peer.connection === 'connected' ? 'Connected | Audio' : peer.connection === 'failed' ? 'Reconnecting...' : 'Connecting...'}
          </span>
          {onPin && (
            <button
              type="button"
              onClick={onPin}
              aria-label={pinned ? 'Unpin from main stage' : 'Pin to main stage'}
              aria-pressed={pinned}
              className={`mt-1 flex items-center gap-1 rounded-full bg-white/10 px-3 py-2 text-[10px] font-medium text-white hover:bg-white/20 transition min-h-11 min-w-11 ${pinned ? 'bg-emerald-500/20 text-emerald-200' : ''}`}
              data-testid={`call-pin-${peer.id}`}
            >
              {pinned ? <PinOff size={12} /> : <Pin size={12} />}
              <span className="hidden sm:inline">{pinned ? 'Unpin' : 'Pin'}</span>
            </button>
          )}
        </div>
      )}
      {peer.hasVideo && peer.stream && (
        <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/90 to-transparent px-3 py-2 flex items-center justify-between">
          <span className="block truncate text-xs font-semibold text-white">{name}</span>
          {onPin && (
            <button
              type="button"
              onClick={onPin}
              aria-label={pinned ? 'Unpin from main stage' : 'Pin to main stage'}
              aria-pressed={pinned}
              className={`flex items-center gap-1 rounded-full bg-white/10 px-3 py-2 text-[10px] font-medium text-white hover:bg-white/20 transition min-h-11 min-w-11 ${pinned ? 'bg-emerald-500/20 text-emerald-200' : ''}`}
              data-testid={`call-pin-${peer.id}`}
            >
              {pinned ? <PinOff size={12} /> : <Pin size={12} />}
              <span className="hidden sm:inline">{pinned ? 'Unpin' : 'Pin'}</span>
            </button>
          )}
        </div>
      )}
      {peer.muted && (
        <span className="absolute right-2 top-2 rounded-full bg-slate-950/80 p-1.5 text-slate-200" title={`${peer.name} is muted`}>
          <MicOff size={13} />
        </span>
      )}
      {peer.connection !== 'connected' && (
        <div className="absolute inset-0 flex items-center justify-center bg-slate-950/50" data-testid={`call-peer-reconnecting-${peer.id}`}>
          <span className="flex items-center gap-2 rounded-xl bg-slate-900/90 px-3 py-2 text-sm font-medium text-slate-200 backdrop-blur">
            <Loader2 size={16} className="animate-spin" aria-hidden />
            {peer.connection === 'failed' ? 'Reconnecting...' : 'Connecting...'}
          </span>
        </div>
      )}
    </div>
  );
}

function CallOverlay({
  call,
  peers,
  localStream,
  muted,
  cameraOn,
  videoDevices,
  activeVideoDeviceId,
  connectionQuality,
  now,
  onMute,
  onCamera,
  onSwitchCamera,
  onSelectCamera,
  onHangup,
  onOpenChat,
}: {
  call: CallInfo;
  peers: CallPeer[];
  localStream: MediaStream | null;
  muted: boolean;
  cameraOn: boolean;
  videoDevices: VideoInputDevice[];
  activeVideoDeviceId: string | null;
  connectionQuality: ConnectionQuality;
  now: number;
  onMute: () => void;
  onCamera: () => void;
  onSwitchCamera: () => void;
  onSelectCamera: (deviceId: string) => void;
  onHangup: () => void;
  /** Open the private chat to unlock it (shown when a private call needs the chat unlocked). */
  onOpenChat?: () => void;
}) {
  const connecting = call.status === 'connecting';
  const finished = call.status === 'ended' || call.status === 'error';
  const unverified = call.problem === 'unverified';
  const locked = call.problem === 'locked';
  const allVerified = Boolean(call.private && peers.length > 0 && peers.every((peer) => peer.verified));
  const talking = peers.some((peer) => peer.connection === 'connected');
  // Calling and nobody has picked up yet.
  const calling = call.status === 'connected' && call.outgoing && peers.length === 0;
  const unanswered = calling && now - call.startedAt >= RING_MAX_MS;
  const label = call.name || (call.private ? 'Beloved call' : 'Family call');
  const connectionLabel = call.status === 'connecting'
    ? 'Connecting'
    : call.status === 'connected'
      ? 'Connected'
      : call.status === 'error'
        ? 'Error'
        : 'Ended';
  const qualityLabel = (() => {
    if (connectionQuality.level === 'unknown') return 'Checking quality';
    const name = connectionQuality.level === 'good' ? 'Good' : connectionQuality.level === 'fair' ? 'Fair' : 'Poor';
    const parts = [name];
    if (connectionQuality.rttMs !== null) parts.push(`${connectionQuality.rttMs} ms`);
    if (connectionQuality.relay !== null) parts.push(connectionQuality.relay ? 'Relay' : 'Direct');
    if (connectionQuality.packetLoss !== null) parts.push(`${connectionQuality.packetLoss}% loss`);
    return parts.join(' | ');
  })();
  const qualityTone = connectionQuality.level === 'good'
    ? 'bg-emerald-500/15 text-emerald-200'
    : connectionQuality.level === 'fair'
      ? 'bg-amber-500/15 text-amber-200'
      : connectionQuality.level === 'poor'
        ? 'bg-rose-500/15 text-rose-200'
        : 'bg-slate-500/15 text-slate-300';
  const statusText = call.status === 'connecting'
    ? 'Connecting...'
    : calling
      ? (unanswered ? 'No answer yet' : 'Calling...')
      : call.status === 'connected'
        ? `Connected | ${peers.length + 1} in the call`
        : call.status === 'ended' && !call.problem
          ? 'Call ended'
          : call.status === 'error' && !call.problem
            ? 'Call could not start'
            : unverified
              ? 'Call could not be verified'
              : locked
                ? 'Unlock to call'
                : '';

  // Reconnecting banner: show when any peer is not yet connected.
  const anyReconnecting = peers.some((peer) => peer.connection !== 'connected');
  const anyReconnectingFailed = peers.some(
    (peer) => peer.connection === 'failed' || peer.connection === 'disconnected' || peer.connection === 'closed',
  );

  // PiP state: null position means the default bottom-right corner (via right/bottom CSS).
  const [pipPosition, setPipPosition] = useState<{ x: number; y: number } | null>(null);
  const [pipMinimized, setPipMinimized] = useState(false);
  const [pipSwapped, setPipSwapped] = useState(false);
  const [cameraWasOn, setCameraWasOn] = useState(cameraOn);
  const [controlsDismissed, setControlsDismissed] = useState(false);
  const [pinnedPeerId, setPinnedPeerId] = useState<string | null>(null);
  const hideControlsTimerRef = useRef<number | null>(null);
  const pipDragRef = useRef<{
    startX: number; startY: number; startLeft: number; startTop: number;
    width: number; height: number; moved: boolean; lastX: number; lastY: number;
    pointerMove: (event: PointerEvent) => void;
    pointerUp: (event: PointerEvent) => void;
    pointerCancel: (event: PointerEvent) => void;
  } | null>(null);
  const pipClickSuppressRef = useRef(false);
  const stageRef = useRef<HTMLDivElement>(null);

  // Reset transient overlay UI when the camera turns on/off
  if (cameraOn !== cameraWasOn) {
    setCameraWasOn(cameraOn);
    setControlsDismissed(false);
    setPipMinimized(false);
    setPipSwapped(false);
    setPipPosition(null);
  }

  const controlsVisible = !cameraOn || finished ? true : !controlsDismissed;

  const clearHideControlsTimer = useCallback(() => {
    if (hideControlsTimerRef.current !== null) {
      window.clearTimeout(hideControlsTimerRef.current);
      hideControlsTimerRef.current = null;
    }
  }, []);

  const scheduleHideControls = useCallback(() => {
    clearHideControlsTimer();
    hideControlsTimerRef.current = window.setTimeout(() => {
      hideControlsTimerRef.current = null;
      setControlsDismissed(true);
    }, 4000);
  }, [clearHideControlsTimer]);

  useEffect(() => {
    if (!cameraOn || finished) {
      clearHideControlsTimer();
      return;
    }
    scheduleHideControls();
    return clearHideControlsTimer;
  }, [cameraOn, finished, clearHideControlsTimer, scheduleHideControls]);

  const handleStageTap = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    if (!cameraOn || finished) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest('button, select, a, input, textarea, [role="button"]')) return;
    setControlsDismissed((dismissed) => {
      const next = !dismissed;
      clearHideControlsTimer();
      if (!next) scheduleHideControls();
      return next;
    });
  }, [cameraOn, finished, clearHideControlsTimer, scheduleHideControls]);

  // PiP drag handlers. The position is clamped to the stage and snaps to the
  // nearest corner on release. The PiP may not be dragged while minimized.
  // Uses pointer capture so moves/up/cancel are delivered to the button even
  // when the pointer leaves its bounds. Coordinates are in the stageRef's
  // client space (the section), which is the same space the PiP uses for
  // absolute positioning — one coordinate space, no drift.
  const clampPipToStage = useCallback((x: number, y: number, width: number, height: number, stageRect: DOMRect) => {
    const maxX = Math.max(8, stageRect.width - width - 8);
    const maxY = Math.max(8, stageRect.height - height - 8 - (controlsVisible ? 80 : 0));
    return { x: Math.max(8, Math.min(x, maxX)), y: Math.max(8, Math.min(y, maxY)) };
  }, [controlsVisible]);

  const handlePipPointerMove = useCallback((event: PointerEvent) => {
    const drag = pipDragRef.current;
    const stage = stageRef.current;
    if (!drag || !stage) return;
    const stageRect = stage.getBoundingClientRect();
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) drag.moved = true;
    drag.lastX = drag.startLeft + dx;
    drag.lastY = drag.startTop + dy;
    setPipPosition(clampPipToStage(drag.lastX, drag.lastY, drag.width, drag.height, stageRect));
  }, [clampPipToStage]);

  const handlePipPointerUp = useCallback((event: PointerEvent) => {
    const drag = pipDragRef.current;
    const btn = event.target as HTMLElement | null;
    pipDragRef.current = null;
    if (drag) {
      // Release pointer capture and remove listeners with the same identities.
      try { btn?.releasePointerCapture?.(event.pointerId); } catch { /* ignore */ }
      window.removeEventListener('pointermove', drag.pointerMove as unknown as EventListener);
      window.removeEventListener('pointerup', drag.pointerUp as unknown as EventListener);
      window.removeEventListener('pointercancel', drag.pointerUp as unknown as EventListener);
    }
    const stage = stageRef.current;
    if (!drag || !stage || !drag.moved) return;
    // Suppress the click that follows a real drag so a swipe never toggles minimize.
    pipClickSuppressRef.current = true;
    const stageRect = stage.getBoundingClientRect();
    const maxX = Math.max(8, stageRect.width - drag.width - 8);
    const maxY = Math.max(8, stageRect.height - drag.height - 8 - (controlsVisible ? 80 : 0));
    const corners = [
      { x: 8, y: 8 }, // top-left
      { x: maxX, y: 8 }, // top-right
      { x: 8, y: maxY }, // bottom-left
      { x: maxX, y: maxY }, // bottom-right
    ];
    let nearest = corners[0];
    let minDist = Infinity;
    for (const corner of corners) {
      const dist = Math.hypot(drag.lastX - corner.x, drag.lastY - corner.y);
      if (dist < minDist) {
        minDist = dist;
        nearest = corner;
      }
    }
    setPipPosition(nearest);
  }, [controlsVisible]);

  const handlePipPointerCancel = useCallback((event: PointerEvent) => {
    // Treat cancel the same as up: release capture, remove listeners, no snap.
    const drag = pipDragRef.current;
    const btn = event.target as HTMLElement | null;
    pipDragRef.current = null;
    if (drag) {
      try { btn?.releasePointerCapture?.(event.pointerId); } catch { /* ignore */ }
      window.removeEventListener('pointermove', drag.pointerMove as unknown as EventListener);
      window.removeEventListener('pointerup', drag.pointerUp as unknown as EventListener);
      window.removeEventListener('pointercancel', drag.pointerUp as unknown as EventListener);
    }
  }, []);

  const handlePipPointerDown = useCallback((event: React.PointerEvent<HTMLButtonElement>) => {
    if (pipMinimized || !stageRef.current) return;
    pipClickSuppressRef.current = false;
    const stageRect = stageRef.current.getBoundingClientRect();
    const btnRect = event.currentTarget.getBoundingClientRect();
    const drag = {
      startX: event.clientX,
      startY: event.clientY,
      startLeft: btnRect.left - stageRect.left,
      startTop: btnRect.top - stageRect.top,
      width: btnRect.width,
      height: btnRect.height,
      moved: false,
      lastX: btnRect.left - stageRect.left,
      lastY: btnRect.top - stageRect.top,
      pointerMove: handlePipPointerMove,
      pointerUp: handlePipPointerUp,
      pointerCancel: handlePipPointerCancel,
    };
    pipDragRef.current = drag;
    // Lock the position in place so the PiP stops using default corner CSS.
    setPipPosition({ x: btnRect.left - stageRect.left, y: btnRect.top - stageRect.top });
    // Capture pointer so all subsequent moves/up/cancel go to this button.
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* ignore */ }
    window.addEventListener('pointermove', handlePipPointerMove as unknown as EventListener);
    window.addEventListener('pointerup', handlePipPointerUp as unknown as EventListener);
    window.addEventListener('pointercancel', handlePipPointerCancel as unknown as EventListener);
  }, [pipMinimized, handlePipPointerMove, handlePipPointerUp, handlePipPointerCancel]);

  // Tap on the PiP: swap back if swapped, otherwise toggle minimize/expand.
  const handlePipClick = useCallback((event: React.MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    if (pipClickSuppressRef.current) {
      pipClickSuppressRef.current = false;
      return;
    }
    if (pipSwapped) {
      setPipSwapped(false);
      setPipPosition(null);
      setPipMinimized(false);
      return;
    }
    setPipMinimized((minimized) => !minimized);
  }, [pipSwapped]);

  // Swap self view and main stage. A dedicated control so a drag never swaps.
  const handleSwapToggle = useCallback((event: { stopPropagation: () => void }) => {
    event.stopPropagation();
    setPipSwapped((swapped) => !swapped);
    setPipPosition(null);
    setPipMinimized(false);
  }, []);

  // Pin/unpin peer — stopPropagation so the tap doesn't also toggle the control bar.
  const handlePinPeer = useCallback((event: React.MouseEvent<HTMLButtonElement>, peerId: string) => {
    event.stopPropagation();
    setPinnedPeerId((prev) => (prev === peerId ? null : peerId));
  }, []);

  // Determine main stage peer (pinned, else the first peer with video). A stale pin
  // (the peer left) falls back to the default picker instead of blanking the stage.
  const mainStagePeer = useMemo(() => {
    if (pinnedPeerId) {
      const pinned = peers.find((p) => p.id === pinnedPeerId);
      if (pinned) return pinned;
    }
    // Find first peer with video, or first peer
    return peers.find((p) => p.hasVideo) || peers[0] || null;
  }, [peers, pinnedPeerId]);

  // Other peers for grid (excluding main stage peer). In a 1-to-1 call the only
  // remote peer is on the main stage, so the grid is empty.
  const otherPeers = useMemo(() => {
    if (peers.length <= 1) return [];
    if (mainStagePeer) {
      return peers.filter((p) => p.id !== mainStagePeer.id);
    }
    return peers.slice(1);
  }, [peers, mainStagePeer]);

  return (
    <div className="fixed inset-0 z-[120] flex h-[100dvh] w-full items-stretch justify-center bg-slate-950/80 sm:pointer-events-none sm:h-auto sm:items-end sm:justify-end sm:bg-transparent sm:p-5">
      <section
        ref={stageRef}
        className="relative flex h-full max-h-[100dvh] w-full flex-col overflow-hidden border-white/10 bg-slate-950 shadow-2xl sm:pointer-events-auto sm:h-auto sm:max-h-[calc(100dvh-2.5rem)] sm:w-[min(430px,calc(100vw-2.5rem))] sm:rounded-3xl sm:border"
        data-testid="call-overlay"
        role="dialog"
        aria-modal="true"
        aria-label={`${label} call`}
      >
        {/* Full-bleed video layer (phone/tablet): fills the section, sits behind header/controls/PiP */}
        {!finished && !connecting && call.status === 'connected' && (
          <div className="absolute inset-0 z-0 sm:hidden" data-testid="call-video-background">
            {pipSwapped ? (
              cameraOn && localStream ? (
                <CallVideo stream={localStream} muted className="h-full w-full object-cover" />
              ) : (
                <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950">
                  <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white/10 text-lg font-bold text-white">You</span>
                </div>
              )
            ) : (
              mainStagePeer && mainStagePeer.stream ? (
                <CallVideo
                  stream={mainStagePeer.stream}
                  className={mainStagePeer.hasVideo ? 'h-full w-full object-cover' : 'pointer-events-none absolute h-px w-px opacity-0'}
                />
              ) : mainStagePeer ? (
                <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950">
                  <UserAvatar username={mainStagePeer.username || mainStagePeer.name} name={mainStagePeer.name} size={72} />
                </div>
              ) : (
                <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950" />
              )
            )}
          </div>
        )}

        {/* Top status pill / header */}
        <header
          className="pointer-events-none absolute inset-x-0 top-0 z-20 flex items-start justify-between gap-3 px-4 pb-6"
          style={{ paddingTop: 'max(0.75rem, var(--safe-top))', background: 'linear-gradient(to bottom, rgba(2,6,23,0.88), rgba(2,6,23,0.0))' }}
        >
          <div className="pointer-events-auto flex min-w-0 items-center gap-2 rounded-full border border-white/10 bg-slate-950/60 px-3 py-1.5 backdrop-blur-md">
            <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${
              locked ? 'bg-amber-500/20 text-amber-300' : finished ? 'bg-rose-500/20 text-rose-300' : 'bg-emerald-500/20 text-emerald-300'}`}>
              {locked ? <Lock size={14} /> : unverified ? <ShieldAlert size={14} /> : <Phone size={14} />}
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold leading-tight text-white">{label}</p>
              <p className="truncate text-[11px] leading-tight text-slate-300" data-testid="call-status-pill">
                {statusText}
              </p>
            </div>
          </div>
          {!finished && call.status === 'connected' && (
            <span
              data-testid="call-timer"
              aria-label="Call timer"
              className="pointer-events-none inline-flex min-h-7 shrink-0 items-center gap-1.5 rounded-full border border-white/10 bg-slate-950/60 px-2.5 text-[11px] font-medium tabular-nums text-slate-200 backdrop-blur-md"
            >
              <Clock3 size={11} aria-hidden />
              {elapsed(call.startedAt, now)}
            </span>
          )}
          <button
            type="button"
            onClick={onHangup}
            aria-label={finished ? 'Close the call panel' : 'Hang up'}
            className="pointer-events-auto flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-white/10 bg-slate-950/60 text-slate-200 backdrop-blur-md hover:bg-white/10"
          >
            <X size={18} />
          </button>
        </header>

        {/* Reconnecting banner — only after the call was connected (not during first connect).
            Sits below the header (z-10) so it never covers the hang-up button. */}
        {anyReconnecting && call.status === 'connected' && !finished && (
          <div
            className="pointer-events-none absolute top-0 left-0 right-0 z-10 flex items-center justify-center px-4"
            style={{ paddingTop: 'max(2.5rem, var(--safe-top))' }}
            data-testid="call-reconnecting-banner"
            role="status"
            aria-live="polite"
          >
            <div className="flex items-center gap-2 rounded-full border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 backdrop-blur-sm shadow-lg">
              <Loader2 size={12} className="animate-spin" aria-hidden />
              {anyReconnectingFailed ? 'Reconnecting...' : 'Connecting...'}
            </div>
          </div>
        )}

        <div
          className={`relative min-h-0 flex-1 ${!finished && !connecting && call.status === 'connected' ? 'sm:overflow-y-auto sm:px-4 sm:pt-20' : 'overflow-y-auto px-4 pt-20'} ${controlsVisible ? 'sm:pb-44 sm:pb-40' : 'sm:pb-8 sm:pb-8'}`}
          onClick={handleStageTap}
          data-testid="call-stage"
        >
          {finished ? (
            <div
              className="flex h-full min-h-56 flex-col items-center justify-center gap-3 text-center"
              data-testid={locked ? 'call-locked' : unverified ? 'call-unverified' : 'call-finished'}
            >
              <span className={`flex h-16 w-16 items-center justify-center rounded-full ${
                locked ? 'bg-amber-500/15 text-amber-300' : 'bg-rose-500/15 text-rose-300'}`}>
                {locked ? <Lock size={28} /> : unverified ? <ShieldAlert size={28} /> : <PhoneOff size={28} />}
              </span>
              {(locked || unverified) && (
                <p className="text-base font-semibold text-white">
                  {locked ? 'Unlock your private chat first' : 'This call could not be verified'}
                </p>
              )}
              <p className="max-w-sm text-sm leading-relaxed text-slate-300">{call.error || 'The call has ended.'}</p>
              <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
                {locked && onOpenChat && (
                  <button
                    type="button"
                    onClick={onOpenChat}
                    className="min-h-11 rounded-xl bg-amber-400 px-4 text-sm font-bold text-amber-950 hover:bg-amber-300"
                    data-testid="call-open-private-chat"
                  >
                    Open the private chat
                  </button>
                )}
                <button
                  type="button"
                  onClick={onHangup}
                  className="min-h-11 rounded-xl bg-white/[0.08] px-4 text-sm font-semibold text-white hover:bg-white/[0.14]"
                >
                  Close
                </button>
              </div>
            </div>
          ) : connecting ? (
            <div className="flex h-full min-h-56 flex-col items-center justify-center gap-3 text-center" data-testid="call-connecting">
              <Loader2 size={30} className="animate-spin text-emerald-300" />
              <p className="text-sm text-slate-200">Connecting...</p>
              <p className="text-xs text-slate-400">Allow the microphone if your browser asks.</p>
            </div>
          ) : (
            <>
              {calling ? (
                <div className="mb-3 flex flex-col items-center gap-1 rounded-2xl border border-emerald-400/15 bg-emerald-500/[0.07] px-3 py-3 text-center" data-testid="call-ringing">
                  <span className="flex items-center gap-2 text-sm font-semibold text-emerald-200">
                    {!unanswered && <span className="h-2 w-2 animate-ping rounded-full bg-emerald-400" />}
                    {unanswered ? 'No one has answered yet' : `Calling ${call.name || 'the family'}...`}
                  </span>
                  <span className="text-xs leading-relaxed text-slate-400">
                    {unanswered
                      ? 'You can keep waiting - they can still join from Family > Calls - or hang up.'
                      : 'Devices with auto drop-in answer by themselves; everyone else gets a ringing call.'}
                  </span>
                </div>
              ) : peers.length === 0 && (
                <p className="mb-3 rounded-2xl bg-white/[0.05] px-3 py-2 text-center text-xs leading-relaxed text-slate-400" data-testid="call-waiting">
                  Waiting for others to join.
                </p>
              )}
              {(call.declined?.length ?? 0) > 0 && peers.length === 0 && (
                <p className="mb-3 text-center text-xs text-rose-300" data-testid="call-declined">
                  {call.declined!.join(', ')} declined.
                </p>
              )}

              <div className="mb-3 flex flex-wrap items-center justify-center gap-2 text-[11px]" data-testid="call-state-indicators">
                <span
                  className={`inline-flex min-h-7 items-center gap-1.5 rounded-full px-2.5 font-medium ${
                    muted ? 'bg-rose-500/15 text-rose-200' : 'bg-emerald-500/15 text-emerald-200'
                  }`}
                  data-testid="call-mic-state"
                >
                  {muted ? <MicOff size={12} aria-hidden /> : <Mic size={12} aria-hidden />}
                  {muted ? 'Mic muted' : 'Mic on'}
                </span>
                <span
                  className={`inline-flex min-h-7 items-center gap-1.5 rounded-full px-2.5 font-medium ${
                    talking || call.status === 'connected'
                      ? 'bg-sky-500/15 text-sky-200'
                      : 'bg-amber-500/15 text-amber-200'
                  }`}
                  data-testid="call-connection-state"
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${talking ? 'bg-emerald-400' : call.status === 'connected' ? 'bg-sky-400' : 'bg-amber-400'}`} aria-hidden />
                  {connectionLabel}
                </span>
                <span
                  className={`inline-flex min-h-7 items-center gap-1.5 rounded-full px-2.5 font-medium ${qualityTone}`}
                  data-testid="call-quality-badge"
                  title="Connection quality"
                >
                  {qualityLabel}
                </span>
              </div>

              {/* Desktop: main stage with aspect ratio, in the scrolling column */}
              <div className="hidden sm:block mb-3 relative overflow-hidden rounded-2xl border border-white/10 bg-slate-900 aspect-video sm:aspect-[16/9] min-h-[12rem]" data-testid="call-main-stage">
                {pipSwapped ? (
                  <>
                    {cameraOn && localStream ? (
                      <CallVideo stream={localStream} muted className="h-full w-full object-cover" />
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-800 to-slate-950">
                        <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white/10 text-lg font-bold text-white">You</span>
                        <span className="text-xs text-slate-400">{muted ? 'Microphone off' : 'Microphone on'}</span>
                      </div>
                    )}
                    <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/90 to-transparent px-3 py-2 flex items-center justify-between">
                      <span className="block truncate text-xs font-semibold text-white">You</span>
                      <span className="text-[10px] text-slate-300">Self view</span>
                    </div>
                    {muted && (
                      <span className="absolute right-2 top-2 rounded-full bg-slate-950/80 p-1.5 text-slate-200" title="You are muted">
                        <MicOff size={13} />
                      </span>
                    )}
                  </>
                ) : (
                  <>
                    {mainStagePeer && mainStagePeer.stream && (
                      <CallVideo
                        stream={mainStagePeer.stream}
                        className={mainStagePeer.hasVideo ? 'h-full w-full object-cover' : 'pointer-events-none absolute h-px w-px opacity-0'}
                      />
                    )}
                    {!mainStagePeer?.hasVideo && mainStagePeer && (
                      <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-800 to-slate-950">
                        <UserAvatar
                          username={mainStagePeer.username || mainStagePeer.name}
                          name={mainStagePeer.name}
                          size={72}
                        />
                        <span className="max-w-full break-words px-3 text-center text-sm font-semibold text-slate-100">{mainStagePeer.name}</span>
                        <span className="text-[11px] text-slate-400" data-testid={`call-peer-connection-${mainStagePeer.id}`}>
                          {mainStagePeer.connection === 'connected' ? 'Connected | Audio' : mainStagePeer.connection === 'failed' ? 'Reconnecting...' : 'Connecting...'}
                        </span>
                        {peers.length > 1 && (
                          <button
                            type="button"
                            onClick={(e) => handlePinPeer(e, mainStagePeer!.id)}
                            aria-label={pinnedPeerId === mainStagePeer!.id ? 'Unpin from main stage' : 'Pin to main stage'}
                            aria-pressed={pinnedPeerId === mainStagePeer!.id}
                            className={`mt-1 flex items-center gap-1 rounded-full bg-white/10 px-3 py-2 text-[10px] font-medium text-white hover:bg-white/20 transition min-h-11 min-w-11 ${pinnedPeerId === mainStagePeer!.id ? 'bg-emerald-500/20 text-emerald-200' : ''}`}
                            data-testid={`call-pin-${mainStagePeer.id}`}
                          >
                            {pinnedPeerId === mainStagePeer!.id ? <PinOff size={12} /> : <Pin size={12} />}
                            <span className="hidden sm:inline">{pinnedPeerId === mainStagePeer!.id ? 'Unpin' : 'Pin'}</span>
                          </button>
                        )}
                      </div>
                    )}
                    {mainStagePeer?.hasVideo && mainStagePeer?.stream && (
                      <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/90 to-transparent px-3 py-2 flex items-center justify-between">
                        <span className="block truncate text-xs font-semibold text-white">{mainStagePeer.name}</span>
                        {peers.length > 1 && (
                          <button
                            type="button"
                            onClick={(e) => handlePinPeer(e, mainStagePeer!.id)}
                            aria-label={pinnedPeerId === mainStagePeer!.id ? 'Unpin from main stage' : 'Pin to main stage'}
                            aria-pressed={pinnedPeerId === mainStagePeer!.id}
                            className={`flex items-center gap-1 rounded-full bg-white/10 px-3 py-2 text-[10px] font-medium text-white hover:bg-white/20 transition min-h-11 min-w-11 ${pinnedPeerId === mainStagePeer!.id ? 'bg-emerald-500/20 text-emerald-200' : ''}`}
                            data-testid={`call-pin-${mainStagePeer.id}`}
                          >
                            {pinnedPeerId === mainStagePeer!.id ? <PinOff size={12} /> : <Pin size={12} />}
                            <span className="hidden sm:inline">{pinnedPeerId === mainStagePeer!.id ? 'Unpin' : 'Pin'}</span>
                          </button>
                        )}
                      </div>
                    )}
                    {mainStagePeer && mainStagePeer.muted && (
                      <span className="absolute right-2 top-2 rounded-full bg-slate-950/80 p-1.5 text-slate-200" title={`${mainStagePeer.name} is muted`}>
                        <MicOff size={13} />
                      </span>
                    )}
                    {mainStagePeer && mainStagePeer.connection !== 'connected' && (
                      <div className="absolute inset-0 flex items-center justify-center bg-slate-950/50" data-testid={`call-peer-reconnecting-${mainStagePeer.id}`}>
                        <span className="flex items-center gap-2 rounded-xl bg-slate-900/90 px-3 py-2 text-sm font-medium text-slate-200 backdrop-blur">
                          <Loader2 size={16} className="animate-spin" aria-hidden />
                          {mainStagePeer.connection === 'failed' ? 'Reconnecting...' : 'Connecting...'}
                        </span>
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Other peers grid (everyone not on the main stage) — desktop only */}
              <div className="hidden sm:grid sm:grid-cols-2 sm:gap-2 sm:mb-3" data-testid="call-other-peers">
                {otherPeers.map((peer) => (
                  <PeerTile key={peer.id} peer={peer} large={false} onPin={(e) => handlePinPeer(e, peer.id)} pinned={pinnedPeerId === peer.id} />
                ))}
              </div>

              {/* Local self-view placeholder when camera is off — desktop only */}
              <div className={`hidden sm:block relative overflow-hidden rounded-2xl border border-emerald-400/25 bg-slate-900 ${mainStagePeer != null ? 'hidden' : peers.length === 1 ? 'aspect-[4/5] sm:aspect-square' : 'aspect-square'}`}>
                <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-800 to-slate-950">
                  <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white/10 text-lg font-bold text-white">
                    You
                  </span>
                  <span className="text-xs text-slate-400">{muted ? 'Microphone off' : 'Microphone on'}</span>
                </div>
                <span className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/90 to-transparent px-3 py-2 text-xs font-semibold text-white">
                  You
                </span>
              </div>

              {/* Corner PiP: self view, or the main stage peer when swapped.
                  The PiP and its swap button are siblings (not nested) so both are
                  reachable by assistive tech and valid HTML. */}
              {((cameraOn && localStream && !pipSwapped) || (pipSwapped && mainStagePeer)) && (
                <div
                  className="absolute z-20 sm:hidden"
                  style={pipPosition
                    ? { left: pipPosition.x, top: pipPosition.y }
                    : { right: '1rem', bottom: controlsVisible ? 'calc(1rem + 80px + var(--safe-bottom, 0px))' : 'calc(1rem + var(--safe-bottom, 0px))' }}
                >
                  <button
                    type="button"
                    onPointerDown={handlePipPointerDown}
                    onClick={handlePipClick}
                    data-testid="call-local-pip-mobile"
                    data-pip-minimized={pipMinimized ? 'true' : 'false'}
                    data-pip-swapped={pipSwapped ? 'true' : 'false'}
                    aria-label={pipSwapped ? 'Tap to swap back' : pipMinimized ? 'Expand self view' : 'Minimize self view'}
                    aria-pressed={pipMinimized}
                    className={`
                      relative overflow-hidden rounded-2xl border border-white/20 bg-slate-900/95 shadow-2xl ring-1 ring-black/40
                      focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400
                      ${pipMinimized
                        ? 'flex h-11 min-h-11 w-11 min-w-11 items-center justify-center hover:bg-slate-800'
                        : 'aspect-[4/3] min-h-16 min-w-16 w-28 hover:border-white/30'
                      }
                    `}
                    style={{ touchAction: 'none' }}
                  >
                    {pipMinimized ? (
                      pipSwapped ? (
                        <>
                          <UserAvatar username={mainStagePeer.username || mainStagePeer.name} name={mainStagePeer.name} size={18} />
                          <span className="sr-only">{mainStagePeer.name}</span>
                        </>
                      ) : (
                        <>
                          <Video size={18} aria-hidden />
                          <span className="sr-only">You</span>
                        </>
                      )
                    ) : (
                      pipSwapped ? (
                        <>
                          {mainStagePeer.stream && (
                            <CallVideo stream={mainStagePeer.stream} className={mainStagePeer.hasVideo ? 'h-full w-full object-cover' : 'pointer-events-none absolute h-px w-px opacity-0'} />
                          )}
                          {!mainStagePeer.hasVideo && (
                            <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950">
                              <UserAvatar username={mainStagePeer.username || mainStagePeer.name} name={mainStagePeer.name} size={32} />
                            </div>
                          )}
                          <span className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/80 to-transparent px-2 py-1.5 text-left text-[10px] font-semibold text-white">
                            {mainStagePeer.name}
                          </span>
                          {mainStagePeer.muted && (
                            <span className="absolute right-1.5 top-1.5 rounded-full bg-slate-950/80 p-1 text-rose-200" title={`${mainStagePeer.name} is muted`}>
                              <MicOff size={11} />
                            </span>
                          )}
                        </>
                      ) : (
                        <>
                          {localStream && <CallVideo stream={localStream} muted className="h-full w-full object-cover" />}
                          <span className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/80 to-transparent px-2 py-1.5 text-left text-[10px] font-semibold text-white">
                            You
                          </span>
                          {muted && (
                            <span className="absolute right-1.5 top-1.5 rounded-full bg-slate-950/80 p-1 text-rose-200" title="You are muted">
                              <MicOff size={11} />
                            </span>
                          )}
                        </>
                      )
                    )}
                  </button>
                  {!pipMinimized && (
                    <button
                      type="button"
                      onClick={handleSwapToggle}
                      onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); handleSwapToggle(event); } }}
                      aria-label={pipSwapped ? 'Swap back to self view' : 'Swap self view and main stage'}
                      title={pipSwapped ? 'Swap back to self view' : 'Swap self view and main stage'}
                      className={`
                        absolute top-1.5 left-1.5 z-30 flex h-11 min-h-11 w-11 min-w-11 items-center justify-center rounded-full cursor-pointer
                        focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400
                        ${pipSwapped
                          ? 'bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30'
                          : 'bg-slate-950/60 text-slate-300 hover:bg-slate-950/80'
                        }
                      `}
                      data-testid={pipSwapped ? 'call-swap-back-mobile' : 'call-swap-stage-mobile'}
                    >
                      {pipSwapped ? <PinOff size={16} /> : <Pin size={16} />}
                    </button>
                  )}
                </div>
              )}

              {/* Desktop PiP */}
              {((cameraOn && localStream && !pipSwapped) || (pipSwapped && mainStagePeer)) && (
                <div
                  className="hidden sm:absolute sm:z-20"
                  style={pipPosition
                    ? { left: pipPosition.x, top: pipPosition.y }
                    : { right: '1rem', bottom: controlsVisible ? 'calc(1rem + 80px)' : '1rem' }}
                >
                  <button
                    type="button"
                    onPointerDown={handlePipPointerDown}
                    onClick={handlePipClick}
                    data-testid="call-local-pip-desktop"
                    data-pip-minimized={pipMinimized ? 'true' : 'false'}
                    data-pip-swapped={pipSwapped ? 'true' : 'false'}
                    aria-label={pipSwapped ? 'Tap to swap back' : pipMinimized ? 'Expand self view' : 'Minimize self view'}
                    aria-pressed={pipMinimized}
                    className={`
                      relative overflow-hidden rounded-2xl border border-white/20 bg-slate-900/95 shadow-2xl ring-1 ring-black/40
                      focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400
                      ${pipMinimized
                        ? 'flex h-11 min-h-11 w-11 min-w-11 items-center justify-center hover:bg-slate-800'
                        : 'aspect-[4/3] min-h-16 min-w-16 w-28 hover:border-white/30'
                      }
                    `}
                    style={{ touchAction: 'none' }}
                  >
                    {pipMinimized ? (
                      pipSwapped ? (
                        <>
                          <UserAvatar username={mainStagePeer.username || mainStagePeer.name} name={mainStagePeer.name} size={18} />
                          <span className="sr-only">{mainStagePeer.name}</span>
                        </>
                      ) : (
                        <>
                          <Video size={18} aria-hidden />
                          <span className="sr-only">You</span>
                        </>
                      )
                    ) : (
                      pipSwapped ? (
                        <>
                          {mainStagePeer.stream && (
                            <CallVideo stream={mainStagePeer.stream} className={mainStagePeer.hasVideo ? 'h-full w-full object-cover' : 'pointer-events-none absolute h-px w-px opacity-0'} />
                          )}
                          {!mainStagePeer.hasVideo && (
                            <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-800 to-slate-950">
                              <UserAvatar username={mainStagePeer.username || mainStagePeer.name} name={mainStagePeer.name} size={32} />
                            </div>
                          )}
                          <span className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/80 to-transparent px-2 py-1.5 text-left text-[10px] font-semibold text-white">
                            {mainStagePeer.name}
                          </span>
                          {mainStagePeer.muted && (
                            <span className="absolute right-1.5 top-1.5 rounded-full bg-slate-950/80 p-1 text-rose-200" title={`${mainStagePeer.name} is muted`}>
                              <MicOff size={11} />
                            </span>
                          )}
                        </>
                      ) : (
                        <>
                          {localStream && <CallVideo stream={localStream} muted className="h-full w-full object-cover" />}
                          <span className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-950/80 to-transparent px-2 py-1.5 text-left text-[10px] font-semibold text-white">
                            You
                          </span>
                          {muted && (
                            <span className="absolute right-1.5 top-1.5 rounded-full bg-slate-950/80 p-1 text-rose-200" title="You are muted">
                              <MicOff size={11} />
                            </span>
                          )}
                        </>
                      )
                    )}
                  </button>
                  {!pipMinimized && (
                    <button
                      type="button"
                      onClick={handleSwapToggle}
                      onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); handleSwapToggle(event); } }}
                      aria-label={pipSwapped ? 'Swap back to self view' : 'Swap self view and main stage'}
                      title={pipSwapped ? 'Swap back to self view' : 'Swap self view and main stage'}
                      className={`
                        absolute top-1.5 left-1.5 z-30 flex h-11 min-h-11 w-11 min-w-11 items-center justify-center rounded-full cursor-pointer
                        focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400
                        ${pipSwapped
                          ? 'bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30'
                          : 'bg-slate-950/60 text-slate-300 hover:bg-slate-950/80'
                        }
                      `}
                      data-testid={pipSwapped ? 'call-swap-back-desktop' : 'call-swap-stage-desktop'}
                    >
                      {pipSwapped ? <PinOff size={16} /> : <Pin size={16} />}
                    </button>
                  )}
                </div>
              )}

              {call.private ? (
                <p
                  className={`mt-3 flex items-center justify-center gap-1.5 text-center text-[11px] ${allVerified ? 'text-emerald-300' : 'text-slate-400'}`}
                  data-testid="call-private-status"
                >
                  {allVerified ? <ShieldCheck size={13} aria-hidden /> : <Loader2 size={13} className="animate-spin" aria-hidden />}
                  {allVerified
                    ? 'Verified with your private chat key. Runs directly between your devices. Nothing is recorded.'
                    : peers.length > 0 ? 'Checking this call with your private chat key...' : 'Private chat call. Nothing is recorded.'}
                </p>
              ) : talking && (
                <p className="mt-3 text-center text-[11px] text-slate-500">
                  Audio runs directly between your devices. Nothing is recorded.
                </p>
              )}
            </>
          )}
        </div>

        {!finished && (
          <footer
            data-testid="call-controls"
            data-visible={controlsVisible ? 'true' : 'false'}
            aria-hidden={!controlsVisible}
            className={`pointer-events-none absolute inset-x-0 bottom-0 z-20 flex items-end justify-center px-3 pt-8 transition-opacity duration-200 sm:px-4 ${controlsVisible ? 'opacity-100' : 'opacity-0'}`}
            style={{ paddingBottom: 'max(1rem, var(--safe-bottom))', background: 'linear-gradient(to top, rgba(2,6,23,0.92), rgba(2,6,23,0.0))' }}
          >
            <div className={`${controlsVisible ? 'pointer-events-auto' : 'pointer-events-none'} flex w-full max-w-md flex-col items-center gap-2 rounded-3xl border border-white/10 bg-slate-950/70 px-3 py-3 shadow-2xl backdrop-blur-md sm:px-4`}>
              {cameraOn && videoDevices.length > 1 && (
                <label className="flex w-full min-w-0 items-center gap-2 text-xs text-slate-300">
                  <span className="shrink-0 font-medium">Camera</span>
                  <select
                    data-testid="call-camera-select"
                    aria-label="Select camera"
                    className="min-h-11 w-full min-w-0 rounded-xl border border-white/10 bg-slate-900/90 px-3 py-2 text-sm text-white outline-none ring-emerald-400/40 focus:ring-2"
                    value={activeVideoDeviceId ?? ''}
                    onChange={(e) => onSelectCamera(e.target.value)}
                    disabled={connecting}
                  >
                    {!activeVideoDeviceId && <option value="">Select a camera</option>}
                    {videoDevices.map((device, index) => (
                      <option key={device.deviceId || `camera-${index}`} value={device.deviceId}>
                        {device.label || `Camera ${index + 1}`}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <div className="flex items-center justify-center gap-3">
                <button
                  type="button"
                  onClick={onMute}
                  disabled={connecting}
                  aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                  aria-pressed={muted}
                  data-testid="call-mute-toggle"
                  className={`flex h-12 min-h-11 w-12 min-w-11 items-center justify-center rounded-full transition disabled:opacity-40 ${
                    muted ? 'bg-rose-500 text-white' : 'bg-white/[0.08] text-slate-100 hover:bg-white/[0.14]'
                  }`}
                >
                  {muted ? <MicOff size={20} /> : <Mic size={20} />}
                </button>
                <button
                  type="button"
                  onClick={onCamera}
                  disabled={connecting}
                  aria-label={cameraOn ? 'Turn camera off' : 'Turn camera on'}
                  aria-pressed={cameraOn}
                  data-testid="call-camera-toggle"
                  className={`flex h-12 min-h-11 w-12 min-w-11 items-center justify-center rounded-full transition disabled:opacity-40 ${
                    cameraOn ? 'bg-indigo-500 text-white' : 'bg-white/[0.08] text-slate-100 hover:bg-white/[0.14]'
                  }`}
                >
                  {cameraOn ? <Video size={20} /> : <VideoOff size={20} />}
                </button>
                {cameraOn && (
                  <button
                    type="button"
                    onClick={onSwitchCamera}
                    disabled={connecting}
                    aria-label="Switch camera"
                    className="flex h-12 min-h-11 w-12 min-w-11 items-center justify-center rounded-full bg-white/[0.08] text-slate-100 transition hover:bg-white/[0.14] disabled:opacity-40"
                    data-testid="call-switch-camera"
                    title="Switch camera"
                  >
                    <SwitchCamera size={20} />
                  </button>
                )}
                <button
                  type="button"
                  onClick={onHangup}
                  aria-label="Hang up"
                  data-testid="call-hangup"
                  className="flex h-12 min-h-11 w-14 min-w-11 items-center justify-center rounded-full bg-rose-500 text-white hover:bg-rose-400"
                >
                  <PhoneOff size={20} />
                </button>
              </div>
            </div>
          </footer>
        )}
      </section>
    </div>
  );
}

/** Full-screen incoming call: answer or decline, like a phone call. */
function IncomingCall({ call, onAnswer, onDecline }: { call: ActiveCall; onAnswer: (video: boolean) => void; onDecline: () => void }) {
  const caller = call.caller || call.participants[0]?.name || 'Someone';
  const person = useFamilyDirectory()(call.participants[0]?.username || caller);
  const group = call.name && call.name !== caller ? call.name : '';
  const video = Boolean(call.video);
  const verb = video ? 'is video calling' : 'is calling';
  const callLabel = call.private
    ? (video ? 'Beloved video call' : 'Beloved call')
    : (video ? 'Family video call' : 'Family call');
  const round = 'flex h-16 w-16 items-center justify-center rounded-full text-white shadow-lg transition active:scale-95';
  return (
    <div
      className="fixed inset-0 z-[140] flex flex-col items-center justify-between bg-gradient-to-b from-emerald-950 via-slate-950 to-slate-950 px-6 text-center sm:inset-auto sm:bottom-5 sm:right-5 sm:w-[360px] sm:rounded-3xl sm:border sm:border-emerald-400/30 sm:py-6 sm:shadow-2xl"
      style={{ paddingTop: 'max(3.5rem, var(--safe-top))', paddingBottom: 'max(2.5rem, var(--safe-bottom))' }}
      role="alertdialog"
      aria-modal="true"
      aria-label={`${caller} ${verb}`}
      data-testid="incoming-call"
      data-video={video || undefined}
    >
      <div className="flex flex-col items-center gap-3 sm:gap-2">
        <p className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.2em] text-emerald-300">
          {video ? <Video size={14} aria-hidden /> : null}
          {callLabel}
        </p>
        <span className="relative mt-4 flex h-28 w-28 items-center justify-center sm:mt-2 sm:h-20 sm:w-20">
          <span className="absolute inset-0 animate-ping rounded-full bg-emerald-400/20" />
          <span className="relative flex h-full w-full items-center justify-center">
            <UserAvatar username={person?.username || caller} avatar={person?.avatar} name={caller}
              size={112} className="h-full w-full" />
          </span>
        </span>
        <p className="mt-2 max-w-full break-words text-3xl font-bold tracking-tight text-white sm:text-xl">{caller}</p>
        <p className="text-sm text-slate-300">{group ? `${verb} ${group}` : `${verb} you`}</p>
      </div>
      <div className="flex w-full max-w-xs items-start justify-around gap-2 sm:mt-6">
        <button type="button" onClick={onDecline} aria-label="Decline" className="flex flex-col items-center gap-2 text-xs font-semibold text-slate-300">
          <span className={`${round} bg-rose-500 hover:bg-rose-400`}><PhoneOff size={26} /></span>
          Decline
        </button>
        {video && (
          <button type="button" onClick={() => onAnswer(false)} aria-label="Answer with sound only"
            className="flex flex-col items-center gap-2 text-xs font-semibold text-slate-300" data-testid="incoming-call-audio">
            <span className={`${round} bg-slate-700 hover:bg-slate-600`}><Phone size={24} /></span>
            Audio only
          </button>
        )}
        <button type="button" onClick={() => onAnswer(video)} aria-label={video ? 'Answer with video' : 'Answer'}
          className="flex flex-col items-center gap-2 text-xs font-semibold text-slate-300" data-testid="incoming-call-answer">
          <span className={`${round} animate-bounce bg-emerald-500 hover:bg-emerald-400`}>
            {video ? <Video size={26} /> : <Phone size={26} />}
          </span>
          Answer
        </button>
      </div>
    </div>
  );
}

/**
 * Owns the one call the app can be in. It sits above the router so moving
 * from Family to another page never drops the microphone or the call panel.
 *
 * Calling someone rings the conversation's other members (the gateway sends
 * their phones a notice too). Each of their devices answers the way its
 * owner chose: with auto drop-in on it joins by itself after a chime, like an
 * Alexa drop-in; otherwise it shows a full-screen incoming call to answer or
 * decline. A call that is no longer ringing (a group call in progress) shows
 * as a quiet Join banner.
 */
export function CallProvider({ children }: { children: ReactNode }) {
  const { token, user } = useAuth();
  const tokenRef = useRef<string | null>(token);
  const usernameRef = useRef<string | undefined>(user?.username);
  const sessionRef = useRef<CallSession | null>(null);
  const callRef = useRef<CallInfo | null>(null);
  const mutedRef = useRef(false);
  const cameraRef = useRef(false);
  const autoDropInRef = useRef(false);
  const autoTriedRef = useRef<Set<string>>(new Set());
  const autoJoinRef = useRef<(active: ActiveCall) => void>(() => {});
  const dropInPreJoinTimerRef = useRef<number | null>(null);

  const [call, setCall] = useState<CallInfo | null>(null);
  const [peers, setPeers] = useState<CallPeer[]>([]);
  const [localStream, setLocalStream] = useState<MediaStream | null>(null);
  const [activeCalls, setActiveCalls] = useState<ActiveCall[]>([]);
  const [muted, setMuted] = useState(false);
  const [cameraOn, setCameraOn] = useState(false);
  const [videoDevices, setVideoDevices] = useState<VideoInputDevice[]>([]);
  const [activeVideoDeviceId, setActiveVideoDeviceId] = useState<string | null>(null);
  const [connectionQuality, setConnectionQuality] = useState<ConnectionQuality>(UNKNOWN_CONNECTION_QUALITY);
  const [dismissed, setDismissed] = useState<string[]>([]);
  const [autoDropIn, setAutoDropIn] = useState(false);
  /** This device turns its camera on by itself on a video drop-in (from the call list poll). */
  const autoDropInVideoRef = useRef(false);
  /** The last call list, for a drop-in Android answered before React saw it ring. */
  const activeCallsRef = useRef<ActiveCall[]>([]);
  const [now, setNow] = useState(() => Date.now());

  // An automatic app update restarts the app: never in the middle of a call.
  useEffect(() => {
    setApkUpdateBusyCheck(() => callRef.current !== null);
    return () => setApkUpdateBusyCheck(() => false);
  }, []);

  useEffect(() => {
    tokenRef.current = token;
    usernameRef.current = user?.username;
    if (!token) {
      autoTriedRef.current = new Set();
      setActiveCalls([]);
      setDismissed([]);
    }
  }, [token, user?.username]);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      void getDeviceDropIn().then((enabled) => {
        if (!active) return;
        autoDropInRef.current = enabled;
        setAutoDropIn(enabled);
      });
    };
    refresh();
    window.addEventListener(AUTO_DROP_IN_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      active = false;
      window.removeEventListener(AUTO_DROP_IN_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  // Before drop-in was per person, a device's switch let anyone in the
  // conversation drop in. Carry an "on" over once: the person's list becomes
  // everyone in the family (they can narrow it in Settings).
  useEffect(() => {
    if (!token || !user?.username) return;
    let cancelled = false;
    void (async () => {
      try {
        const legacy = await readLegacyAutoDropIn();
        if (legacy === null) return;
        if (legacy === '1') {
          const settings = await api.getDropInSettings();
          const mine = settings.settings.find((s) => s.username === settings.me);
          if (cancelled) return;
          if (mine?.can_edit && !mine.configured) {
            await api.setDropInList(
              settings.me,
              settings.people.map((p) => p.username).filter((u) => u !== settings.me),
            );
          }
        }
        await clearLegacyAutoDropIn();
      } catch {
        // Try again next time the app opens.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token, user?.username]);

  useEffect(() => {
    callRef.current = call;
  }, [call]);

  useEffect(() => {
    if (!call || call.status !== 'connected') return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [call]);

  useEffect(() => {
    if (!call || call.status !== 'connected') {
      setConnectionQuality(UNKNOWN_CONNECTION_QUALITY);
      return;
    }
    let cancelled = false;
    const sample = async () => {
      const session = sessionRef.current;
      if (!session) return;
      const quality = await session.getConnectionQuality();
      if (!cancelled) setConnectionQuality(quality);
    };
    void sample();
    const timer = window.setInterval(() => { void sample(); }, STATS_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [call]);

  useEffect(() => {
    if (!token || call) return;
    let cancelled = false;

    const load = async () => {
      try {
        const deviceKey = await getDeviceKey().catch(() => '');
        const { calls, deviceDropIn, deviceDropInVideo } = await api.getCallList(deviceKey || undefined);
        if (cancelled) return;
        // A malformed answer must not take the banner down with it.
        const list = Array.isArray(calls) ? calls : [];
        setActiveCalls(list);
        activeCallsRef.current = list;
        if (deviceDropInVideo !== undefined) autoDropInVideoRef.current = deviceDropInVideo;
        if (deviceDropIn !== undefined && deviceDropIn !== autoDropInRef.current) {
          autoDropInRef.current = deviceDropIn;
          setAutoDropIn(deviceDropIn);
          void storeDeviceDropIn(deviceDropIn);
        }

        // Drop-in: a call from someone this person lets drop in is answered
        // by this device on its own - also right after the app opens (from
        // the call notice). Any other ring rings.
        if (!callRef.current && autoDropInRef.current) {
          const username = usernameRef.current;
          const ringing = list.find((active) =>
            active.ringing
            && active.drop_in
            && !autoTriedRef.current.has(active.token)
            && !(username && active.participants.some((person) => person.username === username)));
          if (ringing) {
            autoTriedRef.current.add(ringing.token);
            playDropInAlert();
            if (dropInPreJoinTimerRef.current !== null) {
              window.clearTimeout(dropInPreJoinTimerRef.current);
            }
            dropInPreJoinTimerRef.current = window.setTimeout(() => {
              dropInPreJoinTimerRef.current = null;
              const stillRinging = activeCallsRef.current.some(
                (active) => active.token === ringing.token && active.ringing,
              );
              if (!callRef.current && stillRinging) autoJoinRef.current(ringing);
            }, DROP_IN_PREROLL_MS);
          }
        }
        const tokens = new Set(list.map((active) => active.token));
        for (const tried of autoTriedRef.current) {
          if (!tokens.has(tried)) autoTriedRef.current.delete(tried);
        }
      } catch {
        // A call list is a convenience, not a reason to show an error on
        // every page when the gateway is briefly unavailable.
      }
    };
    void load();
    const timer = window.setInterval(load, ACTIVE_CALL_REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      if (dropInPreJoinTimerRef.current !== null) {
        window.clearTimeout(dropInPreJoinTimerRef.current);
        dropInPreJoinTimerRef.current = null;
      }
    };
  }, [token, call]);

  useEffect(() => {
    if (!call) {
      const tokens = new Set(activeCalls.map((active) => active.token));
      setDismissed((current) => current.filter((activeToken) => tokens.has(activeToken)));
    }
  }, [activeCalls, call]);

  useEffect(() => {
    return () => {
      sessionRef.current?.close();
      sessionRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (token) return;
    if (sessionRef.current) {
      sessionRef.current.close();
      sessionRef.current = null;
      setCall(null);
      setPeers([]);
      setLocalStream(null);
    }
  }, [token]);

  const startCall = useCallback(async (room: string, name: string, options?: StartCallOptions) => {
    const apiToken = tokenRef.current;
    if (!apiToken) {
      if (!options?.auto) {
        setCall({
          room,
          name: name || 'Family call',
          status: 'error',
          error: 'Sign in to start a family call.',
          startedAt: Date.now(),
        });
      }
      return;
    }

    if (sessionRef.current) {
      if (callRef.current?.room === room) return;
      if (!options?.auto) toast.error('You are already in a call.');
      return;
    }

    // The parents' private chat: this device must hold the chat's key, or the call cannot be verified.
    const privateRoom = Boolean(options?.private)
      || isKnownPrivateRoom(room)
      || activeCallsRef.current.some((active) => active.token === room && active.private);
    if (privateRoom) rememberPrivateRoom(room);
    const vault = vaultFor(room);
    let callKey: CryptoKey | null = null;
    if (vault.unlocked) {
      try {
        callKey = await vault.callKey();
      } catch {
        callKey = null;
      }
    }
    if (privateRoom && !callKey) {
      // Never connect unverified, a drop-in included: ask to unlock first. A phone that answered by itself
      // ends its native call, which would otherwise hold the microphone.
      if (options?.auto) reportDropInEnded();
      setCall({
        room,
        name: name || 'Beloved call',
        status: 'error',
        error: LOCKED_MESSAGE,
        problem: 'locked',
        private: true,
        startedAt: Date.now(),
      });
      return;
    }

    setCall({
      room,
      name: name || (privateRoom ? 'Beloved call' : 'Family call'),
      status: 'connecting',
      error: null,
      startedAt: Date.now(),
      ...(options?.auto ? { dropIn: true } : {}),
      ...(options?.video ? { video: true } : {}),
      ...(privateRoom ? { private: true } : {}),
    });
    setPeers([]);
    setLocalStream(null);
    setMuted(false);
    setCameraOn(false);
    mutedRef.current = false;
    cameraRef.current = false;

    const session = new CallSession(apiToken, room, name, {
      onPeers: setPeers,
      onLocalStream: setLocalStream,
      onEnded: (message, problem) => {
        if (sessionRef.current === session) sessionRef.current = null;
        setPeers([]);
        setLocalStream(null);
        setCall((current) => current ? { ...current, status: 'ended', error: message, ...(problem ? { problem } : {}) } : current);
      },
      onDeclined: (who) => {
        if (sessionRef.current !== session) return;
        setCall((current) => current
          ? { ...current, declined: [...(current.declined ?? []).filter((n) => n !== who), who] }
          : current);
      },
    }, { private: privateRoom, callKey });
    sessionRef.current = session;

    try {
      // Auto drop-ins fail fast on refused mic and use a shorter connect timeout to avoid a long hang.
      const auto = Boolean(options?.auto);
      await session.start(auto ? DROP_IN_MIC_ATTEMPTS : 1, auto ? 8_000 : 15_000);
      if (sessionRef.current !== session) return;
      reportDropInJoined(room);  // the phone's safety net need not ring it
      if (options?.auto && session.peersAtJoin === 0) {
        // A Drop In whose caller has already gone: never sit in an empty room with the mic on.
        sessionRef.current = null;
        session.close();
        setPeers([]);
        setLocalStream(null);
        setCall(null);
        return;
      }
      // Nobody was there and this person started it: a new call, so ring the others. A phone that answered
      // a Drop In by itself never rings anyone.
      const outgoing = !options?.auto && session.peersAtJoin === 0;
      setCall((current) => current
        ? {
          ...current, status: 'connected', name: session.roomName || current.name, outgoing, startedAt: Date.now(),
          ...(session.privateRoom ? { private: true } : {}),
        }
        : current);
      if (options?.video) {
        // A video call: the camera comes on with it. Without one the call goes on with sound.
        void session.setCamera(true).then(async () => {
          if (sessionRef.current !== session) return;
          cameraRef.current = true;
          setCameraOn(true);
          try {
            const devices = await session.listVideoDevices();
            if (sessionRef.current !== session) return;
            setVideoDevices(devices);
            setActiveVideoDeviceId(session.currentVideoDevice);
          } catch {
            // Device enumeration is best-effort; the call keeps working.
          }
        }).catch((error) => {
          if (sessionRef.current === session) toast.error(`Camera unavailable, so this call is sound only. ${messageError(error)}`);
        });
      }
      if (outgoing) {
        void api.ringCall(room, { video: options?.video }).then(({ ringing, reason }) => {
          // A ring that reached nobody must not look like one nobody answered.
          if (ringing.length === 0 && reason && sessionRef.current === session) {
            toast.error(`Nobody was rung: ${reason}`);
          }
        }).catch(() => {
          // The call still works; the others can see it in their call list.
        });
      }
    } catch (error) {
      if (sessionRef.current === session) sessionRef.current = null;
      session.close();
      setPeers([]);
      setLocalStream(null);
      const problem = error instanceof CallProblemError ? error.problem : undefined;
      if (options?.auto) {
        setCall(null);
        toast.error(problem === 'locked'
          ? 'Unlock your private chat to answer this call.'
          : 'Could not drop in automatically. Tap the call banner to join.');
      } else {
        setCall((current) => current && current.status === 'connecting'
          ? { ...current, status: 'error', error: messageError(error), ...(problem ? { problem, private: true } : {}) }
          : current);
      }
    }
  }, []);

  useEffect(() => {
    autoJoinRef.current = (active) => {
      // A video drop-in shows this device's camera only where video drop-in is switched on.
      const fallback = active.private ? 'Beloved call' : 'Family call';
      void startCall(active.token, active.name || fallback, { auto: true, video: Boolean(active.video && autoDropInVideoRef.current), private: active.private });
    };
  }, [startCall]);

  // Android answered a ring by itself while the app was in the background or
  // the phone was locked (DropInCall.java): join the room now.
  const endCallRef = useRef<() => void>(() => {});
  useEffect(() => {
    const stopListening = listenForDropIn(
      (room, name) => {
        autoTriedRef.current.add(room);
        // Whether it is a video drop-in this device shows its camera for. Never worth delaying the join:
        // without an answer in VIDEO_LOOKUP_MS (or signed out) it joins with sound.
        const videoOf = async (): Promise<boolean> => {
          const known = activeCallsRef.current.find((active) => active.token === room);
          if (known) return Boolean(known.video && autoDropInVideoRef.current);
          if (!tokenRef.current) return false;
          const lookup = (async () => {
            const deviceKey = await getDeviceKey().catch(() => '');
            const fresh = await api.getCallList(deviceKey || undefined).catch(() => null);
            if (fresh?.deviceDropInVideo !== undefined) autoDropInVideoRef.current = fresh.deviceDropInVideo;
            return Boolean(fresh?.calls.find((active) => active.token === room)?.video && autoDropInVideoRef.current);
          })();
          const giveUp = new Promise<boolean>((resolve) => { window.setTimeout(() => resolve(false), VIDEO_LOOKUP_MS); });
          return Promise.race([lookup, giveUp]);
        };
        const join = () => {
          void videoOf().then((video) => startCall(room, name, { auto: true, video })).then(() => {
            // Signed out, or already in another call: nothing joined, so the
            // native call must not stay up holding the microphone.
            if (callRef.current?.room !== room) reportDropInEnded();
          });
        };
        // Newer APKs play their own distinctive warning and delay before they
        // answer. Browsers and older APKs get the warning here, before the mic
        // opens, with the same pre-roll pause.
        void nativeDropInStatus().then((status) => {
          if (status) {
            join();
            return;
          }
          playDropInAlert();
          if (dropInPreJoinTimerRef.current !== null) {
            window.clearTimeout(dropInPreJoinTimerRef.current);
          }
          dropInPreJoinTimerRef.current = window.setTimeout(() => {
            dropInPreJoinTimerRef.current = null;
            join();
          }, DROP_IN_PREROLL_MS);
        });
      },
      () => endCallRef.current(),
    );
    return () => {
      if (dropInPreJoinTimerRef.current !== null) {
        window.clearTimeout(dropInPreJoinTimerRef.current);
        dropInPreJoinTimerRef.current = null;
      }
      stopListening();
    };
  }, [startCall]);

  // Whenever this device is not in a live call, the native drop-in call (if
  // any) must not linger: its notification and microphone end with ours.
  const hadCallRef = useRef(false);
  useEffect(() => {
    const live = Boolean(call && (call.status === 'connecting' || call.status === 'connected'));
    if (live) {
      hadCallRef.current = true;
    } else if (hadCallRef.current) {
      hadCallRef.current = false;
      reportDropInEnded();
    }
  }, [call]);

  const endCall = useCallback(() => {
    const session = sessionRef.current;
    const room = callRef.current?.room;
    sessionRef.current = null;
    session?.close();
    if (room) setDismissed((current) => current.includes(room) ? current : [...current, room]);
    setCall(null);
    setPeers([]);
    setLocalStream(null);
    setMuted(false);
    setCameraOn(false);
    setVideoDevices([]);
    setActiveVideoDeviceId(null);
    mutedRef.current = false;
    cameraRef.current = false;
  }, []);

  useEffect(() => {
    endCallRef.current = endCall;
  }, [endCall]);

  // Someone who joined another person's call hangs up once they have been alone in it for a while: the
  // others left, so it is over (a phone left in an empty room kept its microphone open for ten minutes).
  // The person who started the call keeps waiting, as they choose.
  const alone = Boolean(call && call.status === 'connected' && !call.outgoing && peers.length === 0);
  useEffect(() => {
    if (!alone) return undefined;
    const id = window.setTimeout(() => endCallRef.current(), ALONE_HANGUP_MS);
    return () => window.clearTimeout(id);
  }, [alone]);

  const refreshVideoDevices = useCallback(async () => {
    const session = sessionRef.current;
    if (!session) {
      setVideoDevices([]);
      setActiveVideoDeviceId(null);
      return;
    }
    try {
      const devices = await session.listVideoDevices();
      setVideoDevices(devices);
      setActiveVideoDeviceId(session.currentVideoDevice);
    } catch {
      // Device enumeration is best-effort; the call keeps working.
    }
  }, []);

  const toggleMute = useCallback(() => {
    const next = !mutedRef.current;
    mutedRef.current = next;
    setMuted(next);
    sessionRef.current?.setMuted(next);
  }, []);

  const toggleCamera = useCallback(async () => {
    const session = sessionRef.current;
    if (!session) return;
    const next = !cameraRef.current;
    try {
      await session.setCamera(next);
      cameraRef.current = next;
      setCameraOn(next);
      if (next) {
        await refreshVideoDevices();
      } else {
        setActiveVideoDeviceId(null);
      }
    } catch (error) {
      toast.error(messageError(error));
    }
  }, [refreshVideoDevices]);

  const switchCamera = useCallback(async () => {
    const session = sessionRef.current;
    if (!session || !cameraRef.current) return;
    try {
      await session.switchCamera();
      cameraRef.current = session.cameraOn;
      setCameraOn(session.cameraOn);
      if (session.cameraOn) {
        await refreshVideoDevices();
      } else {
        setActiveVideoDeviceId(null);
      }
    } catch (error) {
      // A switch that could not reopen any camera ends with the session's camera off
      // (it released the senders and told peers); keep the panel's button in step.
      if (!session.cameraOn) {
        cameraRef.current = false;
        setCameraOn(false);
        setActiveVideoDeviceId(null);
      } else {
        await refreshVideoDevices();
      }
      toast.error(messageError(error));
    }
  }, [refreshVideoDevices]);

  const selectCamera = useCallback(async (deviceId: string) => {
    if (!deviceId) return;
    const session = sessionRef.current;
    if (!session || !cameraRef.current) return;
    try {
      await session.selectVideoDevice(deviceId);
      cameraRef.current = session.cameraOn;
      setCameraOn(session.cameraOn);
      if (session.cameraOn) {
        await refreshVideoDevices();
      } else {
        setActiveVideoDeviceId(null);
      }
    } catch (error) {
      if (!session.cameraOn) {
        cameraRef.current = false;
        setCameraOn(false);
        setActiveVideoDeviceId(null);
      } else {
        await refreshVideoDevices();
      }
      toast.error(messageError(error));
    }
  }, [refreshVideoDevices]);

  // The provider sits above the router, so it moves the router the way a link would.
  const openPrivateChat = useCallback(() => {
    setCall(null);
    window.history.pushState({}, '', '/beloved?section=chat');
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, []);

  const decline = useCallback((room: string) => {
    setDismissed((current) => current.includes(room) ? current : [...current, room]);
    void api.declineCall(room).catch(() => {
      // The ring stops on its own after a minute.
    });
  }, []);

  const visible = call ? [] : activeCalls.filter((active) => !dismissed.includes(active.token));
  // With auto drop-in on, the device is about to answer by itself.
  const incomingCall = visible.find((active) => active.ringing && !(autoDropIn && active.drop_in));
  const bannerCall = incomingCall ? undefined : visible.find((active) => !active.ringing);
  const incomingToken = incomingCall?.token;
  const bannerToken = bannerCall?.token;

  // An incoming call rings until it is answered, declined or stops ringing
  // (the gateway rings for a minute) - and never longer than RING_MAX_MS, so
  // a phone left on a table cannot ring all afternoon.
  useEffect(() => {
    if (!incomingToken) return;
    playCallRing();
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      if (Date.now() - startedAt >= RING_MAX_MS) {
        window.clearInterval(timer);
        return;
      }
      playCallRing();
    }, RING_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [incomingToken]);

  // A call already in progress is not ringing anybody: one soft chime when it
  // first shows, then a quiet banner.
  useEffect(() => {
    if (bannerToken) playCallBanner();
  }, [bannerToken]);

  const value = useMemo<CallContextValue>(() => ({
    call,
    peers,
    localStream,
    activeCalls,
    muted,
    cameraOn,
    videoDevices,
    activeVideoDeviceId,
    connectionQuality,
    startCall,
    endCall,
    toggleMute,
    toggleCamera,
    switchCamera,
    selectCamera,
  }), [call, peers, localStream, activeCalls, muted, cameraOn, videoDevices, activeVideoDeviceId, connectionQuality, startCall, endCall, toggleMute, toggleCamera, switchCamera, selectCamera]);

  return (
    <CallContext.Provider value={value}>
      {children}
      {incomingCall && typeof document !== 'undefined' && createPortal(
        <IncomingCall
          call={incomingCall}
          onAnswer={(video) => void startCall(incomingCall.token, incomingCall.name || (incomingCall.private ? 'Beloved call' : 'Family call'), { video, private: incomingCall.private })}
          onDecline={() => decline(incomingCall.token)}
        />,
        document.body,
      )}
      {bannerCall && typeof document !== 'undefined' && createPortal(
        <div
          className="fixed bottom-[calc(var(--bottom-bar)+0.75rem)] left-1/2 z-[130] flex w-[min(92vw,28rem)] -translate-x-1/2 items-center gap-3 rounded-2xl border border-emerald-400/30 bg-slate-900 px-3 py-2.5 shadow-2xl"
          data-testid="call-banner"
        >
          <span className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-300">
            <Phone size={17} />
            <span className="absolute -right-0.5 -top-0.5 flex h-3 w-3">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
              <span className="relative inline-flex h-3 w-3 rounded-full border-2 border-slate-900 bg-emerald-400" />
            </span>
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-white">{bannerCall.name || (bannerCall.private ? 'Beloved call' : 'Family call')}</p>
            <p className="truncate text-[11px] text-emerald-300">
              {bannerCall.participants.map((person) => person.name).join(', ') || 'Someone'} on a call
            </p>
          </div>
          <button
            type="button"
            onClick={() => void startCall(bannerCall.token, bannerCall.name || (bannerCall.private ? 'Beloved call' : 'Family call'), { private: bannerCall.private })}
            className="min-h-11 shrink-0 rounded-xl bg-emerald-500 px-4 text-sm font-bold text-emerald-950 hover:bg-emerald-400"
          >
            Join
          </button>
          <button
            type="button"
            onClick={() => setDismissed((current) => [...current, bannerCall.token])}
            aria-label="Dismiss call alert"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white/[0.07] hover:text-white"
          >
            <X size={16} />
          </button>
        </div>,
        document.body,
      )}
      {call && typeof document !== 'undefined' && createPortal(
        <CallOverlay
          call={call}
          peers={peers}
          localStream={localStream}
          muted={muted}
          cameraOn={cameraOn}
          videoDevices={videoDevices}
          activeVideoDeviceId={activeVideoDeviceId}
          connectionQuality={connectionQuality}
          now={now}
          onMute={toggleMute}
          onCamera={() => void toggleCamera()}
          onSwitchCamera={() => void switchCamera()}
          onSelectCamera={(deviceId) => void selectCamera(deviceId)}
          onHangup={endCall}
          onOpenChat={call.problem === 'locked' ? () => openPrivateChat() : undefined}
        />,
        document.body,
      )}
    </CallContext.Provider>
  );
}
