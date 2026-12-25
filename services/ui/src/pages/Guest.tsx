import { useEffect, useRef, useState } from 'react';

type Room = {
  id: string;
  kind: string;
  name: string;
  people: string[];
  newest_at: string | null;
  unread: boolean;
};

type MessageFile = {
  id: string;
  type: string;
  preview: boolean;
  viewable: boolean;
};

type Reaction = { emoji: string; count: number; mine: boolean };

type Message = {
  id: string;
  sender: string;
  household: boolean;
  mine: boolean;
  text: string;
  at: string;
  edited: boolean;
  deleted: boolean;
  reply_to_id: string | null;
  files: MessageFile[];
  reactions: Reaction[];
};

type RoomsData = { name: string; access_until?: string | null; rooms: Room[] };

type LoadState =
  | { kind: 'loading' }
  | { kind: 'need-link' }
  | { kind: 'used' }
  | { kind: 'paused' }
  | { kind: 'gone' }
  | { kind: 'left' }
  | { kind: 'rate' }
  | { kind: 'network' }
  | { kind: 'ready'; data: RoomsData };

type RoomState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; messages: Message[]; hasEarlier: boolean };

/** How many messages the server gives at a time. */
const PAGE = 100;

/** The newest page put in place, with what was loaded from before it. */
function withNewest(state: RoomState, fresh: Message[]): RoomState {
  const more = fresh.length >= PAGE;
  if (state.kind !== 'ready' || !more) return { kind: 'ready', messages: fresh, hasEarlier: more };
  const known = new Set(fresh.map((m) => m.id));
  const earlier = state.messages.filter((m) => !known.has(m.id) && m.at <= fresh[0].at);
  return { kind: 'ready', messages: [...earlier, ...fresh], hasEarlier: earlier.length > 0 ? state.hasEarlier : true };
}

const BASE = '/api/guest';

async function guestFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers || {});
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  return fetch(`${BASE}${path}`, { ...init, headers, credentials: 'same-origin' });
}

function readInviteCode(): string {
  const url = new URL(window.location.href);
  // The code may arrive as ?invite=... (preferred) or ?code= / ?token= for tolerance.
  return url.searchParams.get('invite') || url.searchParams.get('code') || url.searchParams.get('token') || '';
}

function scrubInviteFromAddress(): void {
  const url = new URL(window.location.href);
  if (!url.searchParams.has('invite') && !url.searchParams.has('code') && !url.searchParams.has('token')) return;
  url.searchParams.delete('invite');
  url.searchParams.delete('code');
  url.searchParams.delete('token');
  const next = `${url.pathname}${url.search}${url.hash}` || '/guest';
  window.history.replaceState({}, '', next);
}

function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

function formatDay(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString(undefined, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}

function sameDay(a: string, b: string): boolean {
  const da = new Date(a);
  const db = new Date(b);
  return da.getFullYear() === db.getFullYear() && da.getMonth() === db.getMonth() && da.getDate() === db.getDate();
}

function roomLabel(room: Room): string {
  if (room.name && room.name.trim()) return room.name;
  if (room.people.length > 0) return room.people.join(', ');
  return 'Chat';
}

function messageStatus(error: string | null, status: number): LoadState {
  if (error === 'network') return { kind: 'network' };
  if (status === 429) return { kind: 'rate' };
  if (status === 403) return { kind: 'paused' };
  if (status === 401) return { kind: 'gone' };
  if (status === 404) return { kind: 'used' };
  return { kind: 'need-link' };
}

function fileUrl(roomId: string, fileId: string, preview: boolean): string {
  const params = preview ? '?preview=true' : '';
  return `${BASE}/rooms/${encodeURIComponent(roomId)}/files/${encodeURIComponent(fileId)}${params}`;
}

function isImage(type: string): boolean {
  return type.startsWith('image/');
}
function isVideo(type: string): boolean {
  return type.startsWith('video/');
}
function isAudio(type: string): boolean {
  return type.startsWith('audio/');
}

export default function Guest() {
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [activeRoomId, setActiveRoomId] = useState<string | null>(null);
  const [roomState, setRoomState] = useState<RoomState>({ kind: 'loading' });
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [askLeave, setAskLeave] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [earlierLoading, setEarlierLoading] = useState(false);
  const pollRef = useRef<number | null>(null);
  const knownIdsRef = useRef<Set<string>>(new Set());
  const inviteCodeRef = useRef<string>('');
  /** The invitation is read from the address once. */
  const startedRef = useRef(false);
  /** The last message reported as read, per chat. */
  const readRef = useRef<Map<string, string>>(new Map());
  /** The chat on the screen: a late answer for another one is dropped. */
  const shownRoomRef = useRef<string | null>(null);

  const activeRoom = state.kind === 'ready' ? state.data.rooms.find((r) => r.id === activeRoomId) || null : null;

  async function loadRooms(selectFirst: boolean): Promise<void> {
    try {
      const res = await guestFetch('/rooms');
      if (!res.ok) {
        let detail = '';
        try {
          const body = await res.json();
          detail = typeof body?.detail === 'string' ? body.detail : '';
        } catch {
          detail = '';
        }
        if (res.status === 401) {
          setState({ kind: detail.toLowerCase().includes('new invitation') ? 'gone' : 'need-link' });
          return;
        }
        if (res.status === 403) {
          setState({ kind: 'paused' });
          return;
        }
        if (res.status === 429) {
          setState({ kind: 'rate' });
          return;
        }
        if (res.status >= 500) {
          setState({ kind: 'network' });
          return;
        }
        setState({ kind: 'need-link' });
        return;
      }
      const data = (await res.json()) as RoomsData;
      setState({ kind: 'ready', data });
      setActiveRoomId((current) => {
        if (current && data.rooms.some((r) => r.id === current)) return current;
        if (selectFirst && data.rooms.length > 0) return data.rooms[0].id;
        return current;
      });
    } catch {
      setState({ kind: 'network' });
    }
  }

  async function acceptInvite(token: string): Promise<void> {
    try {
      const res = await guestFetch('/accept', {
        method: 'POST',
        body: JSON.stringify({ token }),
      });
      // Answered: the code is used up or refused for good, unless the server only asks to wait.
      if (res.status < 500 && res.status !== 429) inviteCodeRef.current = '';
      if (!res.ok) {
        let detail = '';
        try {
          const body = await res.json();
          detail = typeof body?.detail === 'string' ? body.detail : '';
        } catch {
          detail = '';
        }
        if (res.status === 429) {
          setState({ kind: 'rate' });
          return;
        }
        if (res.status === 404) {
          // Server says used already or too old.
          setState({ kind: 'used' });
          return;
        }
        if (res.status === 401 || res.status === 403) {
          setState(messageStatus(null, res.status));
          return;
        }
        if (res.status >= 500) {
          setState({ kind: 'network' });
          return;
        }
        setState({ kind: detail ? 'used' : 'need-link' });
        return;
      }
      // Success: the cookie is set by the server. Load rooms.
      await loadRooms(true);
    } catch {
      setState({ kind: 'network' });
    }
  }

  /** The states that end the visit, whatever was asked for. True when one was shown. */
  function visitEnded(status: number): boolean {
    if (status === 401) setState({ kind: 'gone' });
    else if (status === 403) setState({ kind: 'paused' });
    else return false;
    return true;
  }

  async function loadMessages(roomId: string, quiet: boolean): Promise<void> {
    if (!quiet) setRoomState({ kind: 'loading' });
    const failed = (message: string) => {
      if (!quiet && shownRoomRef.current === roomId) setRoomState({ kind: 'error', message });
    };
    try {
      const res = await guestFetch(`/rooms/${encodeURIComponent(roomId)}/messages?limit=${PAGE}`);
      if (shownRoomRef.current !== roomId || visitEnded(res.status)) return;
      if (!res.ok) {
        if (res.status === 429) failed('That was a lot at once. Please wait a moment and try again.');
        else if (res.status === 404) failed('This chat is not available.');
        else failed('Could not load messages.');
        return;
      }
      const next = ((await res.json()) as { messages: Message[] }).messages || [];
      if (shownRoomRef.current !== roomId) return;
      const gained = next.some((m) => !knownIdsRef.current.has(m.id));
      const wasAtBottom = isNearBottom();
      setRoomState((current) => withNewest(current, next));
      knownIdsRef.current = new Set(next.map((m) => m.id));
      if (gained && wasAtBottom) scrollToBottom();
      const last = next[next.length - 1];
      if (last && readRef.current.get(roomId) !== last.id) {
        readRef.current.set(roomId, last.id);
        void guestFetch(`/rooms/${encodeURIComponent(roomId)}/read`, {
          method: 'POST',
          body: JSON.stringify({ message_id: last.id }),
        }).then((answer) => { if (!answer.ok) readRef.current.delete(roomId); }, () => readRef.current.delete(roomId));
      }
    } catch {
      failed('No network connection.');
    }
  }

  async function loadEarlierMessages(): Promise<void> {
    if (!activeRoomId || earlierLoading || roomState.kind !== 'ready' || !roomState.messages.length) return;
    const roomId = activeRoomId;
    setEarlierLoading(true);
    setNotice(null);
    try {
      const before = encodeURIComponent(roomState.messages[0].id);
      const res = await guestFetch(`/rooms/${encodeURIComponent(roomId)}/messages?limit=${PAGE}&before=${before}`);
      if (shownRoomRef.current !== roomId || visitEnded(res.status)) return;
      if (!res.ok) {
        setNotice('Earlier messages could not be loaded. Please try again.');
        return;
      }
      const older = ((await res.json()) as { messages: Message[] }).messages || [];
      if (shownRoomRef.current !== roomId) return;
      const page = document.scrollingElement || document.documentElement;
      const fromBottom = page.scrollHeight - page.scrollTop;
      setRoomState((current) => {
        if (current.kind !== 'ready') return current;
        const known = new Set(current.messages.map((m) => m.id));
        return {
          kind: 'ready',
          messages: [...older.filter((m) => !known.has(m.id)), ...current.messages],
          hasEarlier: older.length >= PAGE,
        };
      });
      // What was being read stays where it is; the older ones appear above it.
      window.requestAnimationFrame(() => { page.scrollTop = page.scrollHeight - fromBottom; });
    } catch {
      setNotice('No network connection. Earlier messages could not be loaded.');
    } finally {
      setEarlierLoading(false);
    }
  }

  /** Once more, with the invitation when the server has not answered it yet. */
  function tryAgain(): void {
    setState({ kind: 'loading' });
    if (inviteCodeRef.current) void acceptInvite(inviteCodeRef.current);
    else void loadRooms(true);
  }

  function isNearBottom(): boolean {
    const el = document.scrollingElement || document.documentElement;
    return el.scrollHeight - el.scrollTop - el.clientHeight < 140;
  }

  function scrollToBottom(): void {
    // Once the new message is drawn. The end of the page, not of the list: the writing box lies over the list's end.
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      const page = document.scrollingElement || document.documentElement;
      page.scrollTop = page.scrollHeight;
    }));
  }

  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    const code = readInviteCode();
    if (code) {
      // Keep the code in memory (a ref, never stored) until the server has
      // answered, so a network failure can retry with the same code.
      inviteCodeRef.current = code;
      // Scrub the one-time code from the address bar at once and never keep or log it.
      scrubInviteFromAddress();
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the page opens by fetching what the invitation gives it
      void acceptInvite(code);
      return;
    }
    void loadRooms(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (state.kind !== 'ready' || !activeRoomId) return;
    const roomId = activeRoomId;
    knownIdsRef.current = new Set();
    shownRoomRef.current = roomId;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the selected room's messages are fetched when it changes
    void loadMessages(roomId, false).then(() => scrollToBottom());
    // Only poll while the page is visible; a hidden tab does not need fresh messages.
    let started = false;
    function startPolling() {
      if (started) return;
      pollRef.current = window.setInterval(() => {
        void loadMessages(roomId, true);
      }, 4000);
      started = true;
    }
    function stopPolling() {
      if (pollRef.current) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
      started = false;
    }
    function onVisibilityChange() {
      if (document.visibilityState !== 'visible') {
        stopPolling();
        return;
      }
      void loadMessages(roomId, true);
      startPolling();
    }
    if (document.visibilityState === 'visible') startPolling();
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.kind, activeRoomId]);

  async function sendMessage(): Promise<void> {
    if (state.kind !== 'ready' || !activeRoomId) return;
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true);
    setNotice(null);
    try {
      const res = await guestFetch(`/rooms/${encodeURIComponent(activeRoomId)}/messages`, {
        method: 'POST',
        body: JSON.stringify({ body: text }),
      });
      if (!res.ok) {
        if (res.status === 401) {
          setState({ kind: 'gone' });
          return;
        }
        if (res.status === 403) {
          setState({ kind: 'paused' });
          return;
        }
        if (res.status === 429) {
          setNotice('That was a lot at once. Please wait a few minutes and try again.');
          return;
        }
        if (res.status === 404) {
          setNotice('This chat is not available anymore.');
          return;
        }
        if (res.status >= 500) {
          setNotice('The chat could not be reached right now. Please try again.');
          return;
        }
        setNotice('Your message could not be sent. Please try again.');
        return;
      }
      setDraft('');
      await loadMessages(activeRoomId, true);
      scrollToBottom();
    } catch {
      setNotice('No network connection. Your message was not sent.');
    } finally {
      setSending(false);
    }
  }

  async function leave(): Promise<void> {
    if (leaving) return;
    setLeaving(true);
    setNotice(null);
    const left = await guestFetch('/sign-out', { method: 'POST' }).then((res) => res.ok || res.status === 401, () => false);
    setLeaving(false);
    setAskLeave(false);
    if (!left) {
      // Never claimed when it did not happen: this may be somebody else's computer.
      setNotice('You are still signed in: the chat could not be reached. Please try again.');
      return;
    }
    shownRoomRef.current = null;
    setState({ kind: 'left' });
    setActiveRoomId(null);
    setRoomState({ kind: 'loading' });
    setDraft('');
  }

  const title = state.kind === 'ready' ? state.data.name : 'Guest chat';

  return (
    <div className="guest-page">
      <style>{`
        .guest-page {
          min-height: 100dvh;
          background: #0f172a;
          color: #e2e8f0;
          font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
          line-height: 1.4;
        }
        .guest-wrap {
          max-width: 52rem;
          margin: 0 auto;
          padding: max(16px, env(safe-area-inset-top)) 16px max(16px, env(safe-area-inset-bottom));
          min-height: 100dvh;
          display: flex;
          flex-direction: column;
        }
        .guest-header {
          display: flex;
          align-items: flex-start;
          justify-content: space-between;
          gap: 12px;
          padding: 8px 0 16px;
          border-bottom: 1px solid rgba(255,255,255,0.1);
          margin-bottom: 16px;
        }
        .guest-title {
          margin: 0;
          font-size: clamp(1.25rem, 4vw, 1.75rem);
          font-weight: 700;
          color: #fff;
          overflow-wrap: anywhere;
        }
        .guest-sub {
          margin: 4px 0 0;
          color: #94a3b8;
          font-size: 0.95rem;
          overflow-wrap: anywhere;
        }
        .guest-card {
          background: rgba(255,255,255,0.05);
          border: 1px solid rgba(255,255,255,0.1);
          border-radius: 16px;
          padding: 20px;
        }
        .guest-card h2 {
          margin: 0 0 8px;
          font-size: 1.2rem;
          color: #fff;
        }
        .guest-card p {
          margin: 0 0 10px;
          color: #cbd5e1;
          overflow-wrap: anywhere;
        }
        .guest-card p:last-child { margin-bottom: 0; }
        .guest-btn {
          min-height: 44px;
          min-width: 44px;
          padding: 10px 16px;
          border-radius: 10px;
          border: 1px solid rgba(255,255,255,0.16);
          background: rgba(255,255,255,0.06);
          color: #e2e8f0;
          font: inherit;
          font-size: 0.95rem;
          cursor: pointer;
          overflow-wrap: anywhere;
        }
        .guest-btn:hover { background: rgba(255,255,255,0.1); }
        .guest-btn:focus-visible, .guest-input:focus-visible, .guest-send:focus-visible, .guest-link:focus-visible {
          outline: 2px solid #a78bfa;
          outline-offset: 2px;
        }
        .guest-btn-primary {
          background: #4f46e5;
          border-color: #6366f1;
          color: #fff;
          font-weight: 600;
        }
        .guest-btn-primary:hover { background: #6366f1; }
        .guest-btn-primary:disabled, .guest-btn:disabled { opacity: 0.6; cursor: not-allowed; }
        .guest-muted { color: #94a3b8; font-size: 0.9rem; }
        .guest-rooms {
          display: flex;
          flex-direction: column;
          gap: 8px;
          margin-bottom: 16px;
        }
        .guest-room-btn {
          min-height: 44px;
          padding: 12px 14px;
          border-radius: 12px;
          border: 1px solid rgba(255,255,255,0.1);
          background: rgba(255,255,255,0.04);
          color: #e2e8f0;
          text-align: left;
          font: inherit;
          cursor: pointer;
          width: 100%;
        }
        .guest-room-btn[aria-pressed="true"] {
          background: rgba(99,102,241,0.2);
          border-color: rgba(129,140,248,0.6);
        }
        .guest-room-name { font-weight: 600; overflow-wrap: anywhere; }
        .guest-room-people { color: #94a3b8; font-size: 0.85rem; margin-top: 2px; overflow-wrap: anywhere; }
        .guest-messages {
          flex: 1;
          display: flex;
          flex-direction: column;
          gap: 10px;
          padding: 4px 0 12px;
        }
        .guest-day {
          align-self: center;
          color: #94a3b8;
          font-size: max(12px, 0.8rem);
          padding: 8px 0 2px;
        }
        .guest-badge {
          display: inline-block;
          font-size: max(12px, 0.75rem);
          font-weight: 600;
          color: #c4b5fd;
          margin-left: 6px;
          padding: 2px 8px;
          border-radius: 6px;
          border: 1px solid rgba(196,181,253,0.35);
          background: rgba(196,181,253,0.1);
        }
        .guest-edited {
          font-size: max(12px, 0.75rem);
          font-style: italic;
          color: #94a3b8;
          margin-left: 6px;
        }
        .guest-msg {
          width: fit-content;
          max-width: min(92%, 40rem);
          padding: 10px 12px;
          border-radius: 14px;
          border: 1px solid rgba(255,255,255,0.08);
          background: rgba(255,255,255,0.05);
        }
        .guest-msg.mine {
          margin-left: auto;
          background: rgba(79,70,229,0.28);
          border-color: rgba(129,140,248,0.35);
        }
        .guest-msg.theirs { margin-right: auto; }
        .guest-msg-meta {
          display: flex;
          gap: 8px;
          align-items: baseline;
          margin-bottom: 4px;
          flex-wrap: wrap;
        }
        .guest-msg-sender { font-size: max(12px, 0.82rem); font-weight: 600; color: #cbd5e1; overflow-wrap: anywhere; }
        .guest-msg-time { font-size: max(12px, 0.75rem); color: #94a3b8; }
        .guest-msg-body { white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
        .guest-msg-deleted { color: #94a3b8; font-style: italic; }
        .guest-files { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
        .guest-file-img, .guest-file-video {
          max-width: 100%;
          border-radius: 10px;
          border: 1px solid rgba(255,255,255,0.1);
          display: block;
        }
        .guest-file-audio { width: 100%; min-height: 44px; }
        .guest-file-link {
          display: inline-flex;
          align-items: center;
          min-height: 44px;
          padding: 8px 0;
          color: #c4b5fd;
          overflow-wrap: anywhere;
        }
        .guest-reactions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
        .guest-reaction {
          min-height: 32px;
          padding: 2px 8px;
          border-radius: 999px;
          background: rgba(255,255,255,0.08);
          color: #e2e8f0;
          font-size: 0.85rem;
        }
        .guest-compose {
          position: sticky;
          bottom: 0;
          padding: 12px 0;
          background: linear-gradient(to top, #0f172a 80%, rgba(15,23,42,0));
          margin-top: auto;
        }
        .guest-compose-row {
          display: flex;
          gap: 8px;
          align-items: flex-end;
        }
        .guest-input {
          flex: 1 1 0;
          min-width: 0;
          min-height: 44px;
          max-height: 180px;
          padding: 10px 12px;
          border-radius: 12px;
          border: 1px solid rgba(255,255,255,0.16);
          background: rgba(15,23,42,0.9);
          color: #e2e8f0;
          font: inherit;
          font-size: max(16px, 1rem);
          resize: none;
          field-sizing: content;
        }
        .guest-send {
          min-height: 44px;
          min-width: 72px;
          padding: 10px 16px;
          border-radius: 12px;
          border: 1px solid #6366f1;
          background: #4f46e5;
          color: #fff;
          font: inherit;
          font-weight: 600;
          cursor: pointer;
        }
        .guest-send:disabled { opacity: 0.6; cursor: not-allowed; }
        .guest-notice {
          margin: 8px 0 0;
          color: #fcd34d;
          font-size: 0.9rem;
          overflow-wrap: anywhere;
        }
        .guest-empty {
          color: #94a3b8;
          padding: 24px 0;
          text-align: center;
        }
        .guest-error { color: #fca5a5; }
        .guest-access {
          margin-top: 16px;
          font-size: 0.85rem;
          color: #94a3b8;
          overflow-wrap: anywhere;
        }
        @media (max-width: 420px) {
          .guest-header { flex-direction: column; align-items: stretch; }
        }
      `}</style>
      <div className="guest-wrap">
        <header className="guest-header">
          <div style={{ minWidth: 0 }}>
            <h1 className="guest-title">{title}</h1>
            <p className="guest-sub">
              {state.kind === 'ready'
                ? 'Messages with the family. Only the chats you were invited to are here.'
                : 'A private invitation to chat with the family.'}
            </p>
          </div>
          {state.kind === 'ready' && (
            <button type="button" className="guest-btn" onClick={() => setAskLeave(true)} disabled={askLeave}>
              Leave
            </button>
          )}
        </header>

        {state.kind === 'loading' && (
          <div className="guest-card" role="status" aria-live="polite">
            <h2>Opening your invitation...</h2>
            <p className="guest-muted">Just a moment.</p>
          </div>
        )}

        {state.kind === 'need-link' && (
          <div className="guest-card">
            <h2>Use your invitation link</h2>
            <p>To join the chat, open the invitation link the family sent you.</p>
            <p className="guest-muted">If you already joined on this device before, the link may have been used once. Ask the family for a new link.</p>
          </div>
        )}

        {state.kind === 'used' && (
          <div className="guest-card">
            <h2>This link cannot be used</h2>
            <p>This invitation link was already used, or it is too old.</p>
            <p>Please ask the family to send you a new invitation link.</p>
          </div>
        )}

        {state.kind === 'paused' && (
          <div className="guest-card">
            <h2>Access is paused</h2>
            <p>Your access to this chat is paused right now.</p>
            <p>If you think this is a mistake, please ask the family.</p>
          </div>
        )}

        {state.kind === 'gone' && (
          <div className="guest-card">
            <h2>This invitation is no longer active</h2>
            <p>This invitation was taken back, or it ended because it was not used for a long time.</p>
            <p>If you still need access, please ask the family for a new invitation link.</p>
          </div>
        )}

        {state.kind === 'rate' && (
          <div className="guest-card">
            <h2>Please wait a moment</h2>
            <p>That was a lot at once. Please wait a few minutes and then try again.</p>
            <button type="button" className="guest-btn guest-btn-primary" onClick={tryAgain}>
              Try again
            </button>
          </div>
        )}

        {state.kind === 'network' && (
          <div className="guest-card">
            <h2>No connection</h2>
            <p>Could not reach the chat right now. Check your connection and try again.</p>
            <button
              type="button"
              className="guest-btn guest-btn-primary"
              onClick={tryAgain}
            >
              Try again
            </button>
          </div>
        )}

        {state.kind === 'left' && (
          <div className="guest-card">
            <h2>You have left the chat</h2>
            <p>Nobody can read the chat on this device any more.</p>
            <p>To come back, ask the family for a new invitation link.</p>
          </div>
        )}

        {state.kind === 'ready' && (
          <>
            {askLeave && (
              <div className="guest-card" role="alertdialog" aria-label="Leave the chat" style={{ marginBottom: 16 }}>
                <h2>Leave the chat on this device?</h2>
                <p>To come back you need a new invitation link from the family. You can also just close this page and open it again later.</p>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  <button type="button" className="guest-btn guest-btn-primary" onClick={() => setAskLeave(false)} disabled={leaving}>Stay</button>
                  <button type="button" className="guest-btn" onClick={() => void leave()} disabled={leaving}>
                    {leaving ? 'Leaving...' : 'Yes, leave'}
                  </button>
                </div>
              </div>
            )}
            {state.data.rooms.length === 0 && (
              <div className="guest-card">
                <h2>No chats yet</h2>
                <p>You do not have any chats right now. When the family adds you to a chat, it will show up here.</p>
              </div>
            )}

            {state.data.rooms.length > 1 && (
              <div className="guest-rooms" aria-label="Chats">
                {state.data.rooms.map((room) => (
                  <button
                    key={room.id}
                    type="button"
                    className="guest-room-btn"
                    aria-pressed={room.id === activeRoomId}
                    onClick={() => setActiveRoomId(room.id)}
                  >
                    <div className="guest-room-name">{roomLabel(room)}</div>
                    <div className="guest-room-people">
                      {room.people.length > 0 ? `With ${room.people.join(', ')}` : 'Family chat'}
                        {room.unread && <span className="guest-badge">New</span>}
                    </div>
                  </button>
                ))}
              </div>
            )}

            {activeRoom && (
              <>
                <div className="guest-muted" style={{ marginBottom: 8 }}>
                  <span style={{ fontWeight: 600, color: '#e2e8f0' }}>{roomLabel(activeRoom)}</span>
                  {activeRoom.people.length > 0 ? <span style={{ display: 'block' }}>With {activeRoom.people.join(', ')}</span> : null}
                </div>

                {roomState.kind === 'loading' && <p className="guest-muted" role="status">Loading messages...</p>}
                {roomState.kind === 'error' && <p className="guest-error" role="alert">{roomState.message}</p>}

                {roomState.kind === 'ready' && (
                  <div className="guest-messages" aria-label="Messages" aria-live="polite">
                    {roomState.messages.length === 0 && (
                      <p className="guest-empty">No messages yet. Say hello when you are ready.</p>
                    )}
                    {roomState.hasEarlier && (
                      <button
                        type="button"
                        className="guest-btn"
                        style={{ alignSelf: 'center' }}
                        onClick={() => void loadEarlierMessages()}
                        disabled={earlierLoading}
                      >
                        {earlierLoading ? 'Loading...' : 'Show earlier messages'}
                      </button>
                    )}
                    {roomState.messages.map((msg, index) => {
                      const prev = roomState.messages[index - 1];
                      const showDay = !prev || !sameDay(prev.at, msg.at);
                      return (
                        <div key={msg.id}>
                          {showDay && <div className="guest-day">{formatDay(msg.at)}</div>}
                          <article className={`guest-msg ${msg.mine ? 'mine' : 'theirs'}`}>
                            <div className="guest-msg-meta">
                              <span className="guest-msg-sender">{msg.mine ? 'You' : msg.sender}</span>
                              <span className="guest-msg-time">
                                {formatTime(msg.at)}
                                {msg.edited && !msg.deleted && (
                                  <span className="guest-edited">edited</span>
                                )}
                              </span>
                            </div>
                            {msg.deleted ? (
                              <div className="guest-msg-body guest-msg-deleted">This message was deleted.</div>
                            ) : (
                              <>
                                {msg.text ? <div className="guest-msg-body">{msg.text}</div> : null}
                                {msg.files.length > 0 && (
                                  <div className="guest-files">
                                    {msg.files.map((file) => {
                                      if (file.viewable && isImage(file.type)) {
                                        return (
                                          <a
                                            key={file.id}
                                            href={fileUrl(activeRoom.id, file.id, false)}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="guest-link"
                                          >
                                            <img
                                              src={fileUrl(activeRoom.id, file.id, file.preview)}
                                              alt="Photo from the chat"
                                              className="guest-file-img"
                                              loading="lazy"
                                            />
                                          </a>
                                        );
                                      }
                                      if (file.viewable && isVideo(file.type)) {
                                        return (
                                          <video
                                            controlsList="nodownload"
                                            key={file.id}
                                            className="guest-file-video"
                                            controls
                                            preload="metadata"
                                            src={fileUrl(activeRoom.id, file.id, false)}
                                          />
                                        );
                                      }
                                      if (file.viewable && isAudio(file.type)) {
                                        return (
                                          <audio
                                            key={file.id}
                                            className="guest-file-audio"
                                            controls
                                            preload="metadata"
                                            src={fileUrl(activeRoom.id, file.id, false)}
                                          />
                                        );
                                      }
                                      return (
                                        <span key={file.id} className="guest-muted">
                                          A file was sent here. (Not available to open on this page.)
                                        </span>
                                      );
                                    })}
                                  </div>
                                )}
                              </>
                            )}
                            {msg.reactions.length > 0 && (
                              <div className="guest-reactions" aria-label="Reactions">
                                {msg.reactions.map((r) => (
                                  <span key={r.emoji} className="guest-reaction">
                                    {r.emoji} {r.count}
                                  </span>
                                ))}
                              </div>
                            )}
                          </article>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="guest-compose">
                  <div className="guest-compose-row">
                    <label htmlFor="guest-message" className="sr-only">
                      Message
                    </label>
                    <textarea
                      id="guest-message"
                      className="guest-input"
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      placeholder="Write a message..."
                      rows={2}
                      maxLength={4000}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault();
                          void sendMessage();
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="guest-send"
                      onClick={() => void sendMessage()}
                      disabled={sending || !draft.trim()}
                    >
                      {sending ? 'Sending...' : 'Send'}
                    </button>
                  </div>
                  {notice && <p className="guest-notice" role="status">{notice}</p>}
                </div>
              </>
            )}

            <p className="guest-access">
              {state.data.access_until
                ? `This access lasts until ${formatWhen(state.data.access_until)} if you keep visiting. The family can also take it back at any time.`
                : 'The family can take back this access at any time.'}
            </p>
          </>
        )}
      </div>
    </div>
  );
}
