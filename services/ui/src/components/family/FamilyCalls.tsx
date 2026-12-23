import { useEffect, useState, useMemo, useRef } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Loader2, Mic, MicOff, Phone, RefreshCw, Video } from 'lucide-react';
import { api } from '../../services/api';
import { EchoDropInClient } from '../../lib/echoDropInClient';
import { playDropInAlert } from '../../lib/callSounds';
import { extractEchoFleet, type EchoDeviceSummary } from '../../lib/esphomeDevices';
import type { ExecutionResponse, TalkConversation } from '../../types/api';
import { useCall } from '../../context/CallContext';
import { detailList } from '../chat/chatModel';
import { useFamilyDirectory } from '../chat/familyDirectory';
import ConversationAvatar from '../chat/ConversationAvatar';

/** How often the room list refreshes so new conversations appear. */
const REFRESH_MS = 15_000;

/**
 * One-tap family calls, entirely inside Jarvis.
 *
 * The conversation list still comes from Nextcloud Talk because that is where
 * the family's rooms live, but the call itself is a peer-to-peer WebRTC call
 * signalled by the Jarvis gateway. A room token is only the shared name both
 * people join; no Nextcloud call is joined or opened in another tab.
 *
 * Calling rings the other members. A device with auto drop-in on (Settings)
 * answers by itself, like an Alexa drop-in; any other gets an incoming call.
 * ``?answer=<room>`` (the Answer button on the phone's call notice) joins
 * that call as soon as the tab opens.
 */
export default function FamilyCalls() {
  const { call, activeCalls, startCall } = useCall();
  const [starting, setStarting] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const answer = searchParams.get('answer');
  // The notice of a video call links with video=1: answering it turns the camera on.
  const answerVideo = searchParams.get('video') === '1';

  useEffect(() => {
    if (!answer) return;
    const params = new URLSearchParams(searchParams);
    params.delete('answer');
    params.delete('video');
    setSearchParams(params, { replace: true });
    const ringing = activeCalls.find((active) => active.token === answer);
    const fallback = ringing?.private ? 'Call' : 'Family call';
    void startCall(answer, ringing?.name || fallback, { video: answerVideo || Boolean(ringing?.video), private: ringing?.private });
  }, [answer, answerVideo, activeCalls, searchParams, setSearchParams, startCall]);
  const {
    data: conversations = [],
    isLoading,
    isError,
    refetch,
  } = useQuery<ExecutionResponse, Error, TalkConversation[]>({
    queryKey: ['talk-conversations'],
    // A FAILURE body used to render as an empty list, so a broken Nextcloud
    // looked like a family with no conversations at all.
    queryFn: async () => {
      const response = await api.getTalkConversations();
      if (response.status === 'FAILURE') {
        throw new Error(response.message || 'Could not load conversations');
      }
      return response;
    },
    // Pause polling during active call setup/connection so background fetches do
    // not compete with WebRTC negotiation on constrained/mobile links.
    refetchInterval: call?.status === 'connecting' || call?.status === 'connected' ? false : REFRESH_MS,
    select: (response) => detailList<TalkConversation>(response, 'conversations').filter((c) => c.token && c.type !== 6),
  });

  const people = useFamilyDirectory();
  const activeByToken = new Map(activeCalls.map((active) => [active.token, active]));
  const sorted = [...conversations].sort((a, b) => {
    const activeA = activeByToken.has(a.token);
    const activeB = activeByToken.has(b.token);
    if (activeA !== activeB) return activeA ? -1 : 1;
    if ((a.type === 1) !== (b.type === 1)) return a.type === 1 ? 1 : -1;
    return (b.last_activity ?? 0) - (a.last_activity ?? 0);
  });

  const start = async (conversation: TalkConversation, video = false) => {
    setStarting(conversation.token);
    try {
      await startCall(conversation.token, conversation.display_name, { video, private: conversation.private });
    } finally {
      setStarting(null);
    }
  };

  // ---- Echo rooms (Home Hub Drop-In) ----

  const {
    data: entities = [],
    isLoading: entitiesLoading,
    error: entitiesError,
  } = useQuery<Record<string, unknown>[], Error>({
    queryKey: ['echo-rooms', 'entities'],
    queryFn: async () => {
      // api.getEntities() returns the entity array directly.
      return (await api.getEntities()) as Record<string, unknown>[];
    },
    retry: false,
  });

  const fleet = useMemo(() => extractEchoFleet(entities as Array<{ entity_id: string; state: string; friendly_name?: string; attributes?: Record<string, unknown> }>), [entities]);
  // Only Echo satellites (a published assist_satellite or drop-in sensor) are
  // real Echo rooms; households without any Echo render nothing extra.
  const echoRooms = fleet.filter((device) => Boolean(device.satelliteEntityId || device.dropInEntityId));

  const clientRef = useRef<EchoDropInClient | null>(null);
  const [activeNode, setActiveNode] = useState<string | null>(null);
  const [dropInError, setDropInError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [dropInMuted, setDropInMuted] = useState(false);

  const activeRoom = echoRooms.find((device) => device.node === activeNode);

  const dropInActive = (device: EchoDeviceSummary): boolean =>
    device.dropInState === 'connected' || device.dropInState === 'calling' || device.dropInState === 'ringing';

  const roomStatus = (device: EchoDeviceSummary): 'Ready' | 'DND' | 'Drop-In active' | 'Offline' => {
    if (!device.online) return 'Offline';
    if (device.dndOn) return 'DND';
    if (dropInActive(device)) return 'Drop-In active';
    return 'Ready';
  };

  const statusBadge = (status: 'Ready' | 'DND' | 'Drop-In active' | 'Offline'): React.ReactNode => {
    switch (status) {
      case 'Ready':
        return <span className="shrink-0 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-300">Ready</span>;
      case 'DND':
        return <span className="shrink-0 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-amber-300">DND</span>;
      case 'Drop-In active':
        return <span className="shrink-0 rounded-full bg-indigo-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-300">Drop-In active</span>;
      case 'Offline':
        return <span className="shrink-0 rounded-full bg-red-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-red-300">Offline</span>;
    }
  };

  const tearDownClient = (): void => {
    clientRef.current?.disconnect();
    clientRef.current = null;
    setActiveNode(null);
    setConnecting(false);
    setDropInMuted(false);
  };

  const startDropIn = async (device: EchoDeviceSummary) => {
    if (activeNode && activeNode !== device.node) {
      setDropInError(`A Drop-In to ${activeRoom?.name || activeNode} is already active. End it first.`);
      return;
    }
    if (!device.online) {
      setDropInError(`${device.name} is offline.`);
      return;
    }
    if (device.dndOn) {
      setDropInError(`${device.name} has Do Not Disturb on.`);
      return;
    }
    if (dropInActive(device)) {
      setDropInError(`${device.name} already has an active Drop-In.`);
      return;
    }

    setDropInError(null);
    setConnecting(true);

    const token = localStorage.getItem('jarvis_api_key');
    if (!token) {
      setConnecting(false);
      setDropInError('No API key found. Sign in again to use Drop-In.');
      return;
    }

    const client = new EchoDropInClient({
      node: device.node,
      token,
      onStateChange: (state) => {
        if (state === 'connected') {
          setConnecting(false);
          setActiveNode(device.node);
          setDropInMuted(client.isMuted());
          clientRef.current = client;
        } else if (state === 'error') {
          setConnecting(false);
          clientRef.current = null;
          setActiveNode(null);
          setDropInMuted(false);
        }
      },
      onError: (error) => {
        setConnecting(false);
        clientRef.current = null;
        setActiveNode(null);
        setDropInMuted(false);
        setDropInError(error.message || 'Drop-In failed.');
      },
    });

    try {
      playDropInAlert();
      await client.connect();
    } catch (error) {
      setConnecting(false);
      clientRef.current = null;
      setActiveNode(null);
      setDropInMuted(false);
      setDropInError(error instanceof Error ? error.message : 'Drop-In failed.');
    }
  };

  const endDropIn = () => {
    tearDownClient();
    setDropInError(null);
  };

  // ---- render ----

  return (
    <section className="w-full min-w-0 max-w-full space-y-3 overflow-x-hidden" data-testid="family-calls">
      <div className="rounded-2xl border border-white/10 bg-slate-900/70 p-4">
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-300">
            <Phone size={18} />
          </span>
          <div className="min-w-0">
            <h2 className="font-semibold text-slate-100">Call family</h2>
            <p className="mt-1 text-xs text-slate-400">Tap a name to call.</p>
          </div>
        </div>
      </div>

      {isLoading && conversations.length === 0 && (
        <p className="flex items-center gap-2 px-1 text-sm text-slate-400" data-testid="family-calls-loading">
          <Loader2 size={15} className="animate-spin" /> Loading conversations...
        </p>
      )}

      {isError && (
        <div className="rounded-2xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200" data-testid="family-calls-error">
          <p>
            {conversations.length === 0
              ? 'Could not load the family conversations.'
              : 'Could not refresh the family conversations, so this list may be out of date.'}
          </p>
          <button
            type="button"
            onClick={() => refetch()}
            className="mt-3 inline-flex min-h-10 items-center gap-2 rounded-xl bg-rose-500/20 px-3 font-medium text-rose-100"
          >
            <RefreshCw size={14} /> Try again
          </button>
        </div>
      )}

      {!isLoading && !isError && sorted.length === 0 && (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-white/10 bg-slate-900/40 px-6 py-10 text-center" data-testid="family-calls-empty">
          <svg width="88" height="88" viewBox="0 0 88 88" fill="none" aria-hidden="true" className="mb-4 text-emerald-300/80">
            <circle cx="44" cy="44" r="40" stroke="currentColor" strokeWidth="2" opacity="0.25" />
            <circle cx="44" cy="44" r="30" fill="currentColor" fillOpacity="0.06" />
            <path d="M34 30c-2.5 0-4.5 2-4.5 4.5 0 10.5 10.5 21 21 21 2.5 0 4.5-2 4.5-4.5 0-1-.3-1.8-1-2.4l-3.2-2.4c-.8-.6-1.9-.5-2.6.2l-1.3 1.3c-2.7-1.4-5.1-3.8-6.5-6.5l1.3-1.3c.7-.7.8-1.8.2-2.6L39.5 34c-.6-.7-1.4-1-2.4-1H34Z" fill="currentColor" fillOpacity="0.9" />
            <path d="M50 30c4 1.5 7 4.5 8.5 8.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            <path d="M50 36c1.8.8 3.2 2.2 4 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            <circle cx="58" cy="58" r="10" fill="#0f172a" stroke="currentColor" strokeWidth="1.5" opacity="0.9" />
            <path d="M54.5 58.5c1.5 2 5.5 2 7 0" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            <circle cx="55.2" cy="55.5" r="1" fill="currentColor" />
            <circle cx="60.8" cy="55.5" r="1" fill="currentColor" />
          </svg>
          <p className="text-sm font-medium text-slate-200">No calls yet</p>
          <p className="mt-1 max-w-xs text-sm text-slate-400">When your family starts a conversation in Chat, you can call them from here.</p>
        </div>
      )}

      <div className="grid w-full min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
        {sorted.map((conversation) => {
          const group = conversation.type !== 1;
          const active = activeByToken.get(conversation.token);
          const inThisCall = call?.room === conversation.token;
          const busy = starting === conversation.token;
          const participants = active?.participants.map((person) => person.name).join(', ');
          const around = Boolean(active && !group); // Show online indicator for active direct calls
          return (
            <div
              key={conversation.token}
              className="flex min-w-0 max-w-full items-center gap-3 overflow-hidden rounded-2xl border border-white/5 bg-slate-900/60 p-3"
              data-testid={`family-call-${conversation.token}`}
            >
              <ConversationAvatar conversation={conversation} people={people} size={44} around={around} />
              <div className="min-w-0 flex-1">
                <p className="truncate font-semibold text-slate-100">{conversation.display_name}</p>
                <p className={`truncate text-xs ${active ? 'text-emerald-300' : 'text-slate-400'}`}>
                  {inThisCall
                    ? 'You are in this call'
                    : active
                      ? `${participants || 'Someone'} in the call`
                      : conversation.can_start_call === false
                        ? 'Not available'
                        : group
                          ? 'Group'
                          : 'Direct call'}
                </p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => void start(conversation)}
                  disabled={busy || (!active && conversation.can_start_call === false)}
                  aria-label={
                    inThisCall
                      ? `Show the ${conversation.display_name} call`
                      : active
                        ? `Join the ${conversation.display_name} call`
                        : `Call ${conversation.display_name}`
                  }
                  className={`flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 ${
                    active
                      ? 'bg-emerald-500 text-emerald-950 hover:bg-emerald-400'
                      : 'bg-white/[0.08] text-slate-100 hover:bg-white/[0.14]'
                  }`}
                >
                  {busy ? <Loader2 size={15} className="animate-spin" /> : <Phone size={16} />}
                </button>
                {!active && !inThisCall && (
                  <button
                    type="button"
                    onClick={() => void start(conversation, true)}
                    disabled={busy || conversation.can_start_call === false}
                    aria-label={`Video call ${conversation.display_name}`}
                    title="Video call"
                    data-testid={`family-video-call-${conversation.token}`}
                    className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl bg-white/[0.08] text-slate-100 transition hover:bg-white/[0.14] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Video size={16} />
                  </button>
                )}
                {inThisCall && (
                  <button
                    type="button"
                    onClick={() => void start(conversation)}
                    className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl bg-emerald-500/20 px-3 text-sm font-semibold text-emerald-200 hover:bg-emerald-500/30"
                  >
                    <Phone size={14} className="text-emerald-200" /> Open
                  </button>
                )}
                {active && !inThisCall && (
                  <button
                    type="button"
                    onClick={() => void start(conversation)}
                    className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl bg-emerald-500/20 px-3 text-sm font-semibold text-emerald-200 hover:bg-emerald-500/30"
                  >
                    <Phone size={14} className="text-emerald-200" /> Join
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Echo rooms Drop-In section. Renders nothing when there are no Echo satellites. */}
      {echoRooms.length > 0 && (
        <section className="space-y-3" aria-label="Echo rooms">
          <div className="rounded-2xl border border-white/10 bg-slate-900/70 p-4">
            <div className="flex items-start gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-500/15 text-indigo-300">
                <Phone size={18} />
              </span>
              <div className="min-w-0">
                <h2 className="font-semibold text-slate-100">Echo rooms</h2>
                <p className="mt-1 text-xs leading-relaxed text-slate-400">
                  Drop in on Echo Dots and Echo Shows adopted through Home Hub. Microphone access is
                  required; nothing is recorded.
                </p>
              </div>
            </div>
          </div>

          {entitiesLoading && echoRooms.length === 0 && (
            <p className="flex items-center gap-2 px-1 text-sm text-slate-400">Loading Echo rooms...</p>
          )}

          {entitiesError && (
            <div className="rounded-2xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
              <p>Could not load Echo rooms from Home Hub.</p>
            </div>
          )}

          <div className="grid w-full min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
            {echoRooms.map((device) => {
              const inThisCall = activeNode === device.node;
              const busy = connecting && activeNode === device.node;
              const status = roomStatus(device);
              const canDropIn = !inThisCall && status !== 'Offline' && status !== 'DND' && !dropInActive(device);
              const disabled = !canDropIn || busy || connecting;
              return (
                <div
                  key={device.node}
                  className="flex min-w-0 max-w-full items-center gap-3 overflow-hidden rounded-2xl border border-white/5 bg-slate-900/60 p-3"
                  data-testid={`echo-room-${device.node}`}
                >
                  <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-indigo-500/10 text-indigo-300">
                    <Phone size={18} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-semibold text-slate-100">{device.name}</p>
                    <p className="truncate text-[11px] text-slate-400">node: {device.node}</p>
                    <div className="mt-1 flex items-center gap-2">
                      {statusBadge(status)}
                      {device.dropInWith && <span className="text-[10px] text-slate-500">with {device.dropInWith}</span>}
                    </div>
                  </div>

                  {inThisCall ? (
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        aria-label={`Mute microphone for ${device.name}`}
                        disabled={busy}
                        onClick={() => {
                          const client = clientRef.current;
                          if (!client) return;
                          const next = !dropInMuted;
                          client.setMuted(next);
                          setDropInMuted(next);
                        }}
                        className={`flex min-h-11 min-w-11 items-center justify-center rounded-xl px-2 text-sm transition disabled:opacity-50 ${
                          dropInMuted
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-white/[0.08] text-slate-100 hover:bg-white/[0.14]'
                        }`}
                      >
                        {dropInMuted ? <MicOff size={15} className="text-amber-300" /> : <Mic size={15} />}
                      </button>
                      <button
                        type="button"
                        aria-label={`End Drop-In on ${device.name}`}
                        disabled={busy}
                        onClick={endDropIn}
                        className={`flex min-h-11 shrink-0 items-center gap-2 rounded-xl bg-red-500/20 px-3 text-sm font-semibold text-red-200 hover:bg-red-500/30 disabled:opacity-50`}
                      >
                        <Phone size={14} className="text-red-200" /> End Call
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      aria-label={status === 'DND' ? `Do Not Disturb is on for ${device.name}` : status === 'Offline' ? `${device.name} is offline` : `Drop In on ${device.name}`}
                      disabled={disabled}
                      onClick={() => void startDropIn(device)}
                      className={`flex min-h-11 shrink-0 items-center gap-2 rounded-xl px-3 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 ${
                        canDropIn
                          ? 'bg-indigo-500 text-white hover:bg-indigo-400'
                          : 'bg-white/[0.08] text-slate-500'
                      }`}
                    >
                      {busy ? <Loader2 size={15} className="animate-spin" /> : <Phone size={15} />}
                      {busy ? 'Calling...' : status === 'DND' ? 'DND' : status === 'Offline' ? 'Offline' : 'Drop In'}
                    </button>
                  )}
                </div>
              );
            })}
          </div>

          {dropInError && (
            <div className="rounded-xl border border-red-500/40 bg-red-950/50 p-3 text-sm text-red-100">
              <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
              {dropInError}
            </div>
          )}
        </section>
      )}

      <p className="px-1 text-xs leading-relaxed text-slate-500">
        Calls use your microphone and optional camera, and nothing is recorded. Anyone in the
        conversation can join while the call is live.
      </p>
      <Link to="/settings#family-drop-in"
        className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 hover:bg-white/10">
        Who can drop in on me
      </Link>
    </section>
  );
}
