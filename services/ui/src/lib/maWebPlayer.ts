/**
 * MA Web Player hook
 *
 * The app's own Music Assistant player, mirroring the MA frontend's web player:
 * 1. Sendspin protocol for the audio (via the gateway's /api/sendspin proxy)
 * 2. JSON-RPC control API for play/pause/seek (via /api/ma-jsonrpc)
 *
 * Both are plain WebSockets (SendspinPlayer needs a real one). Audio plays
 * through an <audio> element driven by sendspin-js.
 *
 * Mounted once for the whole app by context/MediaPlayerContext.tsx. When either
 * socket drops unexpectedly (Wi-Fi hand-off, the phone sleeping, a gateway
 * restart) the player tears itself down and reconnects with backoff, so a
 * network blip does not leave a dead player behind until the app is reloaded.
 */

import { useEffect, useRef, useCallback, useState } from 'react';
import { SendspinPlayer } from '@sendspin/sendspin-js';
import type { PluginListenerHandle } from '@capacitor/core';
import type { ConnectionState } from './wsManager';
import { getServerOrigin, getWsProtocolFor } from './serverUrl';
import { storageGetSync } from './storage';
import { parseMaPlayerList, type MaPlayerListEntry } from './deviceLabels';
import { extractMaImage } from './maImage';
import toast from 'react-hot-toast';
import { MaRpc, eventIsForPlayer } from '../features/media/engine/maRpc';
import { SendspinAudioOutput, correctionModeFor } from '../features/media/engine/sendspinEngine';
import {
  rebuildSendspinAudioContext,
  sendspinAudioContextInfo,
  sendspinSocket,
} from '../features/media/engine/sendspinInternals';
import {
  DUCK_VOLUME,
  focusDecision,
  routeLabel,
  routeSummary,
  shouldRebuildAudioContext,
  shouldResetCommunicationMode,
} from '../features/media/engine/audioRoute';
import MediaSession, { phoneAudioAvailable } from '../plugins/mediaSession';
import type { PhoneAudioFocusEvent, PhoneAudioRoute } from '../plugins/mediaSession';
import { phoneCallActive } from './callSession';
import { mediaLog } from '../features/media/log';

/**
 * UI-level playback state. Deliberately distinct from Sendspin's own
 * `PlayerState` ("synchronized" | "error"), which describes the transport.
 */
type MAPlaybackState = 'playing' | 'idle';

/** What the last play/resume saw on the phone's audio route (debug/admin view). */
export interface PhoneAudioDiagnostics {
  at: number;
  reason: string;
  rebuilt: boolean;
  routeLabel: string;
  route: PhoneAudioRoute | null;
  audioContext: ReturnType<typeof sendspinAudioContextInfo>;
}

export interface MAWebPlayerState {
  isConnected: boolean;
  isPlaying: boolean;
  volume: number;
  muted: boolean;
  playerState: MAPlaybackState | null;
  error: string | null;
  mediaUri: string | null;
  mediaTitle: string | null;
  mediaArtist: string | null;
  mediaImage: string | null;
  mediaFavorite?: boolean | null;
  position: number;
  duration: number;
  /** Audiobook/podcast playback speed (1 = normal). */
  playbackRate: number;
  connectionState: ConnectionState;
  reconnectAttempts: number;
  maxReconnectAttempts: number;
  /** The last phone-audio route/context snapshot; null on the web. */
  phoneAudio: PhoneAudioDiagnostics | null;
}

const API_KEY_STORAGE = 'jarvis_api_key' as const;
/** The web player's Sendspin client id, kept so MA sees the same player across reloads. */
const PLAYER_ID_STORAGE = 'sendspin_webplayer_id';
const MAX_RECONNECT_ATTEMPTS = 10;
/** How long a fresh connection waits for MA to list this player as available. */
const PLAYER_READY_TIMEOUT_MS = 8_000;
const PLAYER_READY_POLL_MS = 300;

function storedPlayerId(): string {
  try {
    return localStorage.getItem(PLAYER_ID_STORAGE) || '';
  } catch {
    return '';
  }
}

function ensurePlayerId(): string {
  let id = storedPlayerId();
  if (!id) {
    const arr = new Uint32Array(10);
    crypto.getRandomValues(arr);
    id = arr.join('');
    try {
      localStorage.setItem(PLAYER_ID_STORAGE, id);
    } catch {
      /* private mode: a fresh id per session still works */
    }
  }
  return id;
}

/** Backoff before reconnect attempt `n` (1-based): 1 s, 2 s, 4 s ... capped at 30 s. */
export function reconnectDelayMs(attempt: number): number {
  return Math.min(30_000, 1000 * 2 ** Math.max(0, attempt - 1));
}

/* The gateway WebSocket for `path`. On the Capacitor app the bundled page is
   served from localhost, so the host comes from the configured server URL
   (serverUrl.ts), never window.location. */
function gatewaySocketUrl(path: string, apiToken: string): string {
  const origin = getServerOrigin();
  const host = new URL(origin).host;
  return `${getWsProtocolFor(origin)}://${host}${path}?token=${encodeURIComponent(apiToken)}`;
}

/** A short human name, or '' for anything else (an object, a JSON blob):
 *  the player name is shown in Music Assistant and Home Assistant. */
function plainName(value: unknown): string {
  if (typeof value !== 'string') return '';
  const name = value.trim();
  return name && name.length <= 40 && !/[{}"]/.test(name) ? name : '';
}

/** The name this player shows in Music Assistant (also used by the native hand-off). */
export function clientName(): string {
  const isMobile = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent);
  let userName = '';
  try {
    let parsed: unknown = storageGetSync('jarvis_user');
    // The profile is stored as JSON; an older build stored it encoded twice.
    for (let i = 0; i < 2 && typeof parsed === 'string'; i += 1) parsed = JSON.parse(parsed);
    if (parsed && typeof parsed === 'object') {
      const user = parsed as { display_name?: unknown; username?: unknown };
      userName = plainName(user.display_name) || plainName(user.username);
    }
  } catch {
    // Not JSON
  }
  if (!userName) userName = plainName(storageGetSync('username'));
  return `${userName ? userName + "'s " : ''}Web Player (${isMobile ? 'Mobile' : 'Desktop'})`;
}

/* Hook */

export function useMAWebPlayer() {
  const playerRef = useRef<SendspinPlayer | null>(null);
  /** The one <audio> element the player plays through (BUG-49). */
  const outputRef = useRef(new SendspinAudioOutput());
  /** The control connection (JSON-RPC); one per connection attempt. */
  const rpcRef = useRef<MaRpc | null>(null);
  const sendspinWsRef = useRef<WebSocket | null>(null);
  const playerIdRef = useRef<string>(storedPlayerId());
  const [playerId, setPlayerId] = useState<string>(() => storedPlayerId());
  /** The in-flight connection attempt, shared by concurrent callers. */
  const initPromiseRef = useRef<Promise<boolean> | null>(null);
  /** True once someone asked for the player; false after an explicit disconnect. */
  const wantConnectedRef = useRef(false);
  const reconnectAttemptsRef = useRef(0);
  const reconnectTimerRef = useRef<number | null>(null);
  /** When the player last stopped by itself or was paused; a long gap needs a fresh AudioContext. */
  const pausedAtRef = useRef<number | null>(null);
  /** Android's output changed since the last play, or a stale communication mode was reset. */
  const routeChangedRef = useRef(false);
  const routeRef = useRef<PhoneAudioRoute | null>(null);
  const wasPlayingRef = useRef(false);
  /** Paused by a transient focus loss: carry on when Android gives focus back. */
  const resumeAfterFocusRef = useRef(false);
  const volumeBeforeDuckRef = useRef<number | null>(null);
  const routeRebuildTimerRef = useRef<number | null>(null);
  // OS MediaSession artwork is a signed cover URL; refresh it when the token changes.
  const [state, setStateLocal] = useState<MAWebPlayerState>({
    isConnected: false,
    isPlaying: false,
    volume: 70,
    muted: false,
    playerState: null,
    error: null,
    mediaUri: null,
    mediaTitle: null,
    mediaArtist: null,
    mediaImage: null,
    mediaFavorite: null,
    position: 0,
    duration: 0,
    playbackRate: 1,
    connectionState: 'DISCONNECTED',
    reconnectAttempts: 0,
    maxReconnectAttempts: MAX_RECONNECT_ATTEMPTS,
    phoneAudio: null,
  });
  const volumeRef = useRef({ volume: state.volume, muted: state.muted });
  useEffect(() => {
    volumeRef.current = { volume: state.volume, muted: state.muted };
  }, [state.volume, state.muted]);
  const playbackRateRef = useRef(state.playbackRate);
  useEffect(() => {
    playbackRateRef.current = state.playbackRate;
    outputRef.current.setPlaybackRate(state.playbackRate);
  }, [state.playbackRate]);

  /** Browsers only start audio from a user gesture: resume the element and
   *  Sendspin's AudioContext while we are inside one. */
  const unlockAudio = useCallback(() => {
    outputRef.current.unlock(playerRef.current);
  }, []);

  /** Keep and log what the phone's audio route looked like on each play/resume. */
  const recordPhoneAudio = useCallback((reason: string, rebuilt: boolean) => {
    const route = routeRef.current;
    const audioContext = sendspinAudioContextInfo(playerRef.current);
    const diagnostics: PhoneAudioDiagnostics = {
      at: Date.now(),
      reason,
      rebuilt,
      routeLabel: routeLabel(route),
      route,
      audioContext,
    };
    setStateLocal(s => ({ ...s, phoneAudio: diagnostics }));
    const ctx = audioContext
      ? `ctx=${audioContext.state}/${audioContext.sampleRate ?? '?'}Hz/base=${audioContext.baseLatency ?? '?'}`
      : 'ctx=none';
    const detail = `play reason=${reason} rebuilt=${rebuilt} ${routeSummary(route)} ${ctx}`;
    console.info('[PhoneAudio]', detail);
    mediaLog(detail);
    if (phoneAudioAvailable()) {
      void MediaSession.logDiagnostics({ detail }).catch(() => {});
    }
  }, []);

  /** Close and recreate Sendspin's AudioContext so the WebView follows Android's new route. */
  const rebuildAudio = useCallback((reason: string): boolean => {
    const rebuilt = rebuildSendspinAudioContext(playerRef.current);
    recordPhoneAudio(reason, rebuilt);
    return rebuilt;
  }, [recordPhoneAudio]);

  /**
   * Ask Android for media focus and repair what a finished call or a sleeping
   * Bluetooth sink left behind. Called on every play/resume while the user
   * gesture that unlocked audio is still fresh.
   */
  const preparePhonePlayback = useCallback(async (reason: string): Promise<boolean> => {
    let resetMode = false;
    if (phoneAudioAvailable()) {
      try {
        const route = await MediaSession.getAudioRoute();
        routeRef.current = route;
        if (shouldResetCommunicationMode(route, phoneCallActive())) {
          const result = await MediaSession.resetCommunicationMode({ callActive: phoneCallActive() });
          resetMode = result.reset;
          if (resetMode) routeChangedRef.current = true;
        }
      } catch {
        // An older APK has no route methods; play as before.
      }
      try {
        await MediaSession.requestMediaFocus();
      } catch {
        // No focus is better than no playback.
      }
    }
    const pausedForMs = pausedAtRef.current === null ? null : Date.now() - pausedAtRef.current;
    const routeChanged = routeChangedRef.current;
    const rebuild = resetMode || shouldRebuildAudioContext({ pausedForMs, routeChanged });
    if (rebuild) {
      rebuildAudio(routeChanged ? 'route-changed' : resetMode ? 'call-mode-reset' : 'long-pause');
    } else {
      recordPhoneAudio(reason, false);
    }
    pausedAtRef.current = null;
    routeChangedRef.current = false;
    return rebuild;
  }, [rebuildAudio, recordPhoneAudio]);

  useEffect(() => {
    window.addEventListener('touchstart', unlockAudio, { once: true, passive: true });
    window.addEventListener('click', unlockAudio, { once: true, passive: true });
    return () => {
      window.removeEventListener('touchstart', unlockAudio);
      window.removeEventListener('click', unlockAudio);
    };
  }, [unlockAudio]);

  // Advance the position once a second while playing: MA only pushes it on
  // player_updated / queue_time_updated, which made the scrubber jump.
  useEffect(() => {
    if (!state.isPlaying || !state.duration) return;
    const id = setInterval(() => {
      setStateLocal(s => {
        if (!s.isPlaying || !s.duration) return s;
        const tp = playerRef.current?.trackProgress;
        if (tp && typeof tp.positionMs === 'number' && tp.positionMs > 0) {
          return { ...s, position: Math.min(s.duration, Math.round(tp.positionMs / 1000)) };
        }
        const nextPos = s.position + 1;
        return nextPos >= s.duration ? s : { ...s, position: nextPos };
      });
    }, 1000);
    return () => clearInterval(id);
  }, [state.isPlaying, state.duration]);

  const setError = useCallback((msg: string, err?: unknown) => {
    console.error('[MAWebPlayer]', msg, err ?? '');
    setStateLocal(s => ({ ...s, error: msg }));
  }, []);

  /** Strict sync while grouped with other speakers, clean audio alone. */
  const applyCorrectionMode = useCallback((info: Record<string, unknown> | null | undefined) => {
    const player = playerRef.current;
    if (!player) return;
    const mode = correctionModeFor(info);
    if (player.correctionMode === mode) return;
    try { player.setCorrectionMode(mode); } catch { /* best-effort */ }
  }, []);

  // MA JSON-RPC events for this player (queue_updated, player_updated).
  const handleMaEvent = useCallback((eventType: string, data: Record<string, unknown>, objectId?: string) => {
    // Only this player's events; strict ids (BUG-52).
    if (!eventIsForPlayer(eventType, data ?? {}, playerIdRef.current, objectId)) return;

    // Joined to or left a group: follow it with the drift-correction mode.
    if (eventType === 'player_updated') applyCorrectionMode(data);

    setStateLocal(prev => {
      const next = { ...prev };

      if (eventType === 'queue_updated') {
        // current_item is only a fallback for title/artist/cover: once the
        // authoritative player_updated current_media has filled them, a
        // playlist/source name here must not override the real track.
        const current = data?.current_item as Record<string, unknown> | undefined;
        if (current) {
          const mediaItem = current.media_item as Record<string, unknown> | undefined;
          const qUri = (current.uri || mediaItem?.uri || (current.streamdetails as Record<string, unknown> | undefined)?.uri) as string | undefined;
          if (qUri && !next.mediaUri) next.mediaUri = qUri;
          if (!next.mediaTitle) next.mediaTitle = (current.name as string) || null;
          if (!next.mediaArtist) next.mediaArtist = (current.artist as string) || null;
          if (!next.mediaImage) next.mediaImage = extractMaImage(current.image) || next.mediaImage;
          if (current.duration) next.duration = current.duration as number;
          const qFav = (current.favorite ?? mediaItem?.favorite) as boolean | undefined;
          if (qFav !== undefined && next.mediaFavorite === undefined) next.mediaFavorite = qFav;
        }
        const queueState = data?.state;
        if (queueState === 'playing') next.isPlaying = true;
        else if (queueState === 'paused' || queueState === 'idle') next.isPlaying = false;
      }

      if (eventType === 'player_updated') {
        // current_media is MA's authoritative "now playing" and changes on
        // every track change -- it drives the title/artist/cover.
        const media = data?.current_media as Record<string, unknown> | undefined;
        if (media) {
          const mUri = (media.uri || (media.media_item as Record<string, unknown> | undefined)?.uri) as string | undefined;
          const isTrackChange = (media.title && media.title !== prev.mediaTitle) || (mUri && mUri !== prev.mediaUri);
          if (mUri) next.mediaUri = mUri;
          if (media.title) next.mediaTitle = media.title as string;
          if (media.artist) next.mediaArtist = media.artist as string;
          const img = extractMaImage(media.image_url || media.image);
          if (img) next.mediaImage = img;
          if (media.duration) next.duration = media.duration as number;
          if (isTrackChange) {
            next.position = typeof media.elapsed_time === 'number' ? media.elapsed_time : 0;
          } else if (typeof media.elapsed_time === 'number' && media.elapsed_time > 0 && !next.isPlaying) {
            next.position = media.elapsed_time;
          }
          const mFav = (media.favorite ?? (media.media_item as Record<string, unknown> | undefined)?.favorite) as boolean | undefined;
          if (mFav !== undefined) next.mediaFavorite = mFav;
        }
        if (data?.volume_level !== undefined && data?.volume_level !== null) {
          // MA reports 0..100, some providers 0..1: normalize to a 0..100 UI
          // scale. Only a clear fraction (strictly between 0 and 1) is scaled,
          // so a genuine 1% stays 1 rather than becoming 100%.
          const vl = data.volume_level as number;
          next.volume = vl > 0 && vl < 1 ? Math.round(vl * 100) : Math.round(vl);
        }
        if (data?.is_volume_muted !== undefined && data?.is_volume_muted !== null) {
          next.muted = Boolean(data.is_volume_muted);
        }
        if (typeof data?.position === 'number' && data.position > 0 && !next.isPlaying) {
          next.position = data.position;
        }
        if (typeof data?.duration === 'number' && data.duration > 0) {
          next.duration = data.duration;
        }
      }

      return next;
    });
  }, [applyCorrectionMode]);

  // Send a JSON-RPC command on this player's control connection and wait for
  // MA's answer, so its errors reach the person (BUG-53).
  const sendJsonRpc = useCallback((command: string, args: Record<string, unknown>): Promise<unknown> => {
    const rpc = rpcRef.current;
    if (!rpc?.isOpen) return Promise.reject(new Error('Music Assistant is not connected'));
    return rpc.call(command, args);
  }, []);

  /** Close both sockets and the audio element; safe to call repeatedly. */
  const teardown = useCallback((reason: string) => {
    const player = playerRef.current;
    const sendspinWs = sendspinWsRef.current;
    const rpc = rpcRef.current;
    playerRef.current = null;
    sendspinWsRef.current = null;
    rpcRef.current = null;
    try { player?.disconnect('shutdown'); } catch { /* already gone */ }
    try { sendspinWs?.close(1000, reason); } catch { /* already gone */ }
    // Closing fails every call waiting at once (BUG-48).
    rpc?.close(reason);
    outputRef.current.dispose();
    if (phoneAudioAvailable()) void MediaSession.releaseMediaFocus().catch(() => {});
  }, []);

  // `initPlayer` and the reconnect scheduler refer to each other.
  const scheduleReconnectRef = useRef<() => void>(() => {});

  /** A socket that belongs to the live connection closed without being asked to. */
  const handleConnectionLost = useCallback((which: string, conn: WebSocket | MaRpc, event?: { code?: number; reason?: string }) => {
    if (sendspinWsRef.current !== conn && rpcRef.current !== conn) return; // an old connection
    console.warn(`[MAWebPlayer] ${which} connection lost`, event?.code ?? '', event?.reason ?? '');
    teardown('connection-lost');
    setStateLocal(s => ({ ...s, isConnected: false, isPlaying: false, connectionState: 'RECONNECTING' }));
    scheduleReconnectRef.current();
  }, [teardown]);

  /** Open both sockets. Resolves true once the player is usable. */
  const openConnection = useCallback(async (): Promise<boolean> => {
    if (playerRef.current && rpcRef.current?.isOpen) return true;
    teardown('reinit');

    const urlToken = new URLSearchParams(window.location.search).get('token')?.trim();
    const apiToken = urlToken || storageGetSync(API_KEY_STORAGE) || '';
    if (!apiToken) {
      setStateLocal(s => ({ ...s, connectionState: 'FAILED', error: 'Sign in to use the web player.' }));
      return false;
    }

    const pid = ensurePlayerId();
    playerIdRef.current = pid;
    setPlayerId(pid);
    setStateLocal(s => ({ ...s, connectionState: reconnectAttemptsRef.current > 0 ? 'RECONNECTING' : 'CONNECTING' }));

    let sendspinWs: WebSocket = new WebSocket(gatewaySocketUrl('/api/sendspin', apiToken));
    const audio = outputRef.current.create(
      playbackRateRef.current,
      () => setError('Audio element error. Check browser audio permissions'),
    );

    try {
      const player = new SendspinPlayer({
        audioElement: audio,
        playerId: pid,
        clientName: clientName(),
        webSocket: sendspinWs,
        // Alone until MA says otherwise; see correctionModeFor.
        correctionMode: correctionModeFor(null),
        onStateChange: (newState) => {
          const server = (newState as unknown as {
            serverState?: { metadata?: { title?: string; artist?: string; image?: unknown; duration?: number }; position?: number };
          }).serverState;
          // Stopped by MA or by the pause we just sent: a long gap may move the route.
          if (wasPlayingRef.current && !newState.isPlaying) pausedAtRef.current = Date.now();
          wasPlayingRef.current = newState.isPlaying;
          setStateLocal(s => ({
            ...s,
            isPlaying: newState.isPlaying,
            volume: Math.round(newState.volume),
            muted: newState.muted,
            playerState: newState.isPlaying ? 'playing' : (newState.playerState === 'synchronized' ? 'idle' : null),
            mediaTitle: server?.metadata?.title ?? s.mediaTitle,
            mediaArtist: server?.metadata?.artist ?? s.mediaArtist,
            mediaImage: extractMaImage(server?.metadata?.image) ?? s.mediaImage,
            duration: server?.metadata?.duration ?? s.duration,
            position: server?.position ?? s.position,
            error: newState.playerState === 'error' ? 'Playback error - attempting recovery' : s.error,
          }));
        },
      });
      playerRef.current = player;
      await player.connect();
      // sendspin-js adopts the socket and may have replaced it.
      sendspinWs = sendspinSocket(player) ?? sendspinWs;
      sendspinWsRef.current = sendspinWs;
      const { volume, muted } = volumeRef.current;
      try {
        player.setVolume(volume);
        player.setMuted(muted);
        outputRef.current.setVolume(volume);
        outputRef.current.setMuted(muted);
      } catch {
        /* volume sync is best-effort */
      }
      const ss = sendspinWs;
      ss.onclose = (event) => handleConnectionLost('Sendspin', ss, event);

      const rpc = new MaRpc();
      rpcRef.current = rpc;
      rpc.onEvent(handleMaEvent);
      rpc.onUnexpectedClose((event) => handleConnectionLost('Control', rpc, event));
      await rpc.connect(gatewaySocketUrl('/api/ma-jsonrpc', apiToken));
      if (sendspinWs.readyState !== WebSocket.OPEN) throw new Error('The audio stream closed while connecting');

      // MA registers a new Sendspin player a moment after the handshake; a
      // command sent before then fails with "The player is not available".
      const readyBy = Date.now() + PLAYER_READY_TIMEOUT_MS;
      while (Date.now() < readyBy) {
        const info = await sendJsonRpc('players/get', { player_id: pid }).catch(() => null) as { available?: boolean } | null;
        if (info?.available) {
          // Reconnecting into a group it was already part of.
          applyCorrectionMode(info as Record<string, unknown>);
          break;
        }
        await new Promise((r) => setTimeout(r, PLAYER_READY_POLL_MS));
      }

      reconnectAttemptsRef.current = 0;
      setStateLocal(s => ({
        ...s,
        isConnected: true,
        connectionState: 'CONNECTED',
        reconnectAttempts: 0,
        volume: player.volume,
        muted: player.muted,
        error: null,
      }));
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      teardown('init-error');
      setStateLocal(s => ({ ...s, isConnected: false }));
      console.warn('[MAWebPlayer] connect failed:', msg);
      throw new Error(msg, { cause: err });
    }
  }, [teardown, setError, handleMaEvent, handleConnectionLost, sendJsonRpc, applyCorrectionMode]);

  /** Connect once, sharing the attempt with anyone who asks meanwhile. */
  const initPlayer = useCallback((): Promise<boolean> => {
    wantConnectedRef.current = true;
    if (!initPromiseRef.current) {
      initPromiseRef.current = openConnection()
        .catch((err: unknown) => {
          scheduleReconnectRef.current();
          throw err;
        })
        .finally(() => {
          initPromiseRef.current = null;
        });
    }
    return initPromiseRef.current;
  }, [openConnection]);

  useEffect(() => {
    scheduleReconnectRef.current = () => {
      if (!wantConnectedRef.current || reconnectTimerRef.current !== null) return;
      const attempt = reconnectAttemptsRef.current + 1;
      if (attempt > MAX_RECONNECT_ATTEMPTS) {
        setStateLocal(s => ({
          ...s,
          connectionState: 'FAILED',
          error: 'Lost the connection to Music Assistant. Tap Reconnect to try again.',
        }));
        return;
      }
      reconnectAttemptsRef.current = attempt;
      setStateLocal(s => ({ ...s, connectionState: 'RECONNECTING', reconnectAttempts: attempt }));
      reconnectTimerRef.current = window.setTimeout(() => {
        reconnectTimerRef.current = null;
        void initPlayer().catch(() => { /* scheduled again by initPlayer */ });
      }, reconnectDelayMs(attempt));
    };
  }, [initPlayer]);

  // Coming back to the app (or back online) is the moment to retry at once
  // rather than waiting out a long backoff.
  useEffect(() => {
    const retryNow = () => {
      if (document.hidden || !wantConnectedRef.current || playerRef.current || initPromiseRef.current) return;
      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      reconnectAttemptsRef.current = 0;
      void initPlayer().catch(() => {});
    };
    document.addEventListener('visibilitychange', retryNow);
    window.addEventListener('online', retryNow);
    return () => {
      document.removeEventListener('visibilitychange', retryNow);
      window.removeEventListener('online', retryNow);
    };
  }, [initPlayer]);

  // Cleanup on unmount
  useEffect(() => () => {
    wantConnectedRef.current = false;
    if (reconnectTimerRef.current !== null) clearTimeout(reconnectTimerRef.current);
    teardown('shutdown');
  }, [teardown]);

  /* Commands */

  /** Connects if needed; throws a readable error when MA cannot be reached. */
  const ensureConnected = useCallback(async () => {
    if (playerRef.current && rpcRef.current?.isOpen) return;
    await initPlayer();
  }, [initPlayer]);

  /** Run a queue/player command on this web player and wait for MA's answer;
   *  a refusal is shown to the person rather than swallowed (BUG-53). */
  const runOwn = useCallback(async (label: string, command: string, args: Record<string, unknown>) => {
    const pid = playerIdRef.current;
    if (!pid) return;
    try {
      await sendJsonRpc(command, args);
    } catch (err) {
      const msg = `${label} failed: ${err instanceof Error ? err.message : String(err)}`;
      setError(msg, err);
      toast.error(msg, { id: `web-player-${command}` });
    }
  }, [sendJsonRpc, setError]);

  /** Play `mediaUri` (an MA URI -- resolve Audiobookshelf ids with
   *  api.resolveMALibraryUri first), or resume when no URI is given. */
  const play = useCallback(async (mediaUri?: string) => {
    unlockAudio();
    try {
      await ensureConnected();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg, err);
      throw err;
    }
    unlockAudio();
    // Focus first, then repair a stale route before MA is asked to play.
    await preparePhonePlayback(mediaUri ? 'play-media' : 'resume');
    const pid = playerIdRef.current;
    if (!mediaUri) {
      playerRef.current?.sendCommand('play', undefined);
      await runOwn('Play', 'players/cmd/play', { player_id: pid });
      return;
    }
    try {
      await sendJsonRpc('player_queues/play_media', { queue_id: pid, media: mediaUri, option: 'replace', radio_mode: false });
      setStateLocal(s => ({ ...s, mediaUri, mediaFavorite: null, error: null }));
    } catch (err) {
      const raw = err instanceof Error ? err.message : String(err);
      const msg = /Cannot connect to host|Connect call failed/.test(raw)
        ? `Upstream media provider unreachable: ${raw}`
        : raw;
      setError(msg, err);
      throw new Error(msg, { cause: err });
    }
  }, [unlockAudio, ensureConnected, runOwn, sendJsonRpc, setError, preparePhonePlayback]);

  /** Put `mediaUri` into this player's queue: after the current item
   *  ('next') or at the end ('add'), without interrupting what plays. */
  const enqueue = useCallback(async (mediaUri: string, option: 'next' | 'add') => {
    await ensureConnected();
    await sendJsonRpc('player_queues/play_media', { queue_id: playerIdRef.current, media: mediaUri, option });
  }, [ensureConnected, sendJsonRpc]);

  const pause = useCallback(async () => {
    pausedAtRef.current = Date.now();
    playerRef.current?.sendCommand('pause', undefined);
    await runOwn('Pause', 'players/cmd/pause', { player_id: playerIdRef.current });
    if (phoneAudioAvailable()) void MediaSession.releaseMediaFocus().catch(() => {});
  }, [runOwn]);

  /** Stop and forget the current item, so nothing reads as "now playing". */
  const stop = useCallback(async () => {
    pausedAtRef.current = Date.now();
    await runOwn('Stop', 'players/cmd/stop', { player_id: playerIdRef.current });
    if (phoneAudioAvailable()) void MediaSession.releaseMediaFocus().catch(() => {});
    setStateLocal(s => ({
      ...s, isPlaying: false, mediaUri: null, mediaTitle: null, mediaArtist: null,
      mediaImage: null, mediaFavorite: null, position: 0, duration: 0,
    }));
  }, [runOwn]);

  /** Pause because Android asked (a call, a notification): keep the focus claim
   *  so the matching focus gain can carry on where it stopped. */
  const pauseForFocus = useCallback(async () => {
    pausedAtRef.current = Date.now();
    playerRef.current?.sendCommand('pause', undefined);
    await runOwn('Pause', 'players/cmd/pause', { player_id: playerIdRef.current });
  }, [runOwn]);

  const seek = useCallback(async (position: number) => {
    const pos = Math.max(0, Math.round(position));
    const pid = playerIdRef.current;
    // Move the clock now: the next seek (a held arrow key) starts from here,
    // not from wherever the clock was before MA answered.
    setStateLocal(s => ({ ...s, position: pos }));
    await runOwn('Seek', 'player_queues/seek', { queue_id: pid, player_id: pid, position: pos });
  }, [runOwn]);

  const next = useCallback(async () => {
    const pid = playerIdRef.current;
    await runOwn('Next track', 'player_queues/next', { queue_id: pid, player_id: pid });
  }, [runOwn]);

  const previous = useCallback(async () => {
    const pid = playerIdRef.current;
    await runOwn('Previous track', 'player_queues/previous', { queue_id: pid, player_id: pid });
  }, [runOwn]);

  // Send an MA JSON-RPC command for a *physical* MA player picked in the
  // device picker. Legacy command spellings are normalized to the ones the
  // gateway's allowlist accepts.
  const maCommand = useCallback(
    (command: string, args: Record<string, unknown> = {}): Promise<unknown> => {
      let cmd = command;
      const a = { ...args };
      const toQueue = () => {
        if (!a.queue_id && a.player_id) a.queue_id = a.player_id;
      };
      if (['players/cmd/next', 'players/cmd_next', 'player_queues/cmd_next'].includes(cmd)) {
        cmd = 'player_queues/next';
        toQueue();
      } else if (['players/cmd/previous', 'players/cmd_previous', 'player_queues/cmd_previous'].includes(cmd)) {
        cmd = 'player_queues/previous';
        toQueue();
      } else if (['players/cmd/seek', 'players/cmd_seek', 'player_queues/cmd_seek'].includes(cmd)) {
        cmd = 'player_queues/seek';
        toQueue();
        if (typeof a.position === 'number') a.position = Math.round(a.position);
      } else if (cmd.startsWith('players/cmd_')) {
        cmd = 'players/cmd/' + cmd.slice('players/cmd_'.length);
      } else if (cmd === 'players/play_media') {
        cmd = 'player_queues/play_media';
        toQueue();
        if (!a.option) a.option = 'replace';
      } else if (cmd.startsWith('player_queues/cmd_')) {
        cmd = 'player_queues/' + cmd.slice('player_queues/cmd_'.length);
      }
      return sendJsonRpc(cmd, a);
    },
    [sendJsonRpc],
  );

  // List Music Assistant players so the UI device picker can offer them.
  // A failed read returns null (unknown), never []: an empty list would wipe
  // the picker when MA is only briefly unreachable.
  const listMaPlayers = useCallback(async (): Promise<MaPlayerListEntry[] | null> => {
    try {
      return parseMaPlayerList(await sendJsonRpc('players/all', {}));
    } catch (err) {
      console.warn('[MAWebPlayer] listMaPlayers failed:', err);
      return null;
    }
  }, [sendJsonRpc]);

  const setVolume = useCallback((volume: number) => {
    try {
      if (playerRef.current?.isConnected) playerRef.current.setVolume(volume);
      outputRef.current.setVolume(volume);
      setStateLocal(s => (s.volume === volume ? s : { ...s, volume }));
    } catch (err) {
      setError('setVolume failed: ' + (err instanceof Error ? err.message : String(err)), err);
    }
  }, [setError]);

  const setMuted = useCallback((muted: boolean) => {
    try {
      if (playerRef.current?.isConnected) playerRef.current.setMuted(muted);
      outputRef.current.setMuted(muted);
      setStateLocal(s => (s.muted === muted ? s : { ...s, muted }));
    } catch (err) {
      setError('setMuted failed: ' + (err instanceof Error ? err.message : String(err)), err);
    }
  }, [setError]);

  /** Playback speed for books and podcasts; the audio element keeps it across tracks. */
  const setPlaybackRate = useCallback((rate: number) => {
    const next = Math.min(3, Math.max(0.5, rate));
    outputRef.current.setPlaybackRate(next);
    setStateLocal(s => (s.playbackRate === next ? s : { ...s, playbackRate: next }));
  }, []);

  /** Connect now (no-op when connected). Never throws; failures land in `error`. */
  const connect = useCallback(async () => {
    try {
      await ensureConnected();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err), err);
    }
  }, [ensureConnected, setError]);

  const disconnect = useCallback(() => {
    wantConnectedRef.current = false;
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    teardown('shutdown');
    setStateLocal(s => ({ ...s, isConnected: false, isPlaying: false, connectionState: 'DISCONNECTED' }));
  }, [teardown]);

  /** Start over after the automatic retries gave up. */
  const reconnect = useCallback(async () => {
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    reconnectAttemptsRef.current = 0;
    teardown('reconnect');
    setStateLocal(s => ({ ...s, isConnected: false, isPlaying: false, error: null, reconnectAttempts: 0 }));
    await connect();
  }, [teardown, connect]);

  // Android route and focus: follow a moved output and yield to calls, then
  // carry on when the interruption ends. Native only (desktop has no plugin).
  useEffect(() => {
    if (!phoneAudioAvailable()) return;
    let cancelled = false;
    const handles: PluginListenerHandle[] = [];
    const listen = async () => {
      try {
        const routeHandle = await MediaSession.addListener('audioRouteChanged', (route) => {
          if (cancelled) return;
          routeRef.current = route;
          routeChangedRef.current = true;
          if (!wasPlayingRef.current) return;
          // A2DP suspends/reconnects in a burst: rebuild once it settles.
          if (routeRebuildTimerRef.current !== null) window.clearTimeout(routeRebuildTimerRef.current);
          routeRebuildTimerRef.current = window.setTimeout(() => {
            routeRebuildTimerRef.current = null;
            if (cancelled || !wasPlayingRef.current) return;
            rebuildAudio('route-changed');
            routeChangedRef.current = false;
          }, 400);
        });
        if (cancelled) void routeHandle.remove().catch(() => {});
        else handles.push(routeHandle);

        const focusHandle = await MediaSession.addListener('audioFocusChanged', ({ event }) => {
          if (cancelled) return;
          const decision = focusDecision(event as PhoneAudioFocusEvent);
          if (decision.action === 'pause') {
            if (!wasPlayingRef.current) return;
            resumeAfterFocusRef.current = decision.resumeOnGain;
            void pauseForFocus();
            // A permanent loss means someone else owns audio now: let it go.
            if (event === 'loss') void MediaSession.releaseMediaFocus().catch(() => {});
          } else if (decision.action === 'duck') {
            resumeAfterFocusRef.current = decision.resumeOnGain;
            if (volumeBeforeDuckRef.current === null) volumeBeforeDuckRef.current = volumeRef.current.volume;
            outputRef.current.setVolume(DUCK_VOLUME);
          } else if (decision.action === 'resume') {
            if (volumeBeforeDuckRef.current !== null) {
              outputRef.current.setVolume(volumeBeforeDuckRef.current);
              volumeBeforeDuckRef.current = null;
            }
            if (resumeAfterFocusRef.current) {
              resumeAfterFocusRef.current = false;
              void play().catch(() => {});
            }
          }
        });
        if (cancelled) void focusHandle.remove().catch(() => {});
        else handles.push(focusHandle);
      } catch {
        // An older APK has no route/focus event; playback still works.
      }
    };
    void listen();
    return () => {
      cancelled = true;
      if (routeRebuildTimerRef.current !== null) {
        window.clearTimeout(routeRebuildTimerRef.current);
        routeRebuildTimerRef.current = null;
      }
      for (const handle of handles) void handle.remove().catch(() => {});
    };
  }, [pauseForFocus, play, rebuildAudio]);

  // Chromium's own signal that the OS changed the output (USB, headset, Bluetooth).
  useEffect(() => {
    const devices = navigator.mediaDevices;
    if (!devices?.addEventListener) return;
    const onDeviceChange = () => {
      routeChangedRef.current = true;
      if (wasPlayingRef.current) rebuildAudio('devicechange');
    };
    devices.addEventListener('devicechange', onDeviceChange);
    return () => devices.removeEventListener('devicechange', onDeviceChange);
  }, [rebuildAudio]);

  return {
    ...state,
    playerId,
    connect,
    reconnect,
    disconnect,
    play,
    enqueue,
    pause,
    stop,
    seek,
    next,
    previous,
    setVolume,
    setMuted,
    setPlaybackRate,
    maCommand,
    listMaPlayers,
  };
}
