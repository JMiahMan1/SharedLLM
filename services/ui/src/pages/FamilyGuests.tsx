import { useEffect, useState } from 'react';

type Room = { id: string; name: string; kind?: string };

type GuestEvent = { action: string; by: string; detail: string; at: string };

type GuestRow = {
  username: string;
  name: string;
  invited_by: string;
  paused: boolean;
  last_seen_at: string | null;
  invite_expires_at: string | null;
  rooms: { id: string; name: string }[];
  children: string[];
  events: GuestEvent[];
};

type Load =
  | { kind: 'loading' }
  | { kind: 'forbidden' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; guests: GuestRow[]; rooms: Room[] };

const GUESTS_API = '/api/chat/guests';
const ROOMS_API = '/api/chat/rooms';

async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers || {});
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  return fetch(path, { ...init, headers, credentials: 'same-origin' });
}

function formatWhen(iso: string | null): string {
  if (!iso) return 'Never';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Unknown';
  return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

function formatEnd(iso: string | null): string {
  if (!iso) return 'No active link';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Unknown';
  const now = new Date();
  const expired = d.getTime() <= now.getTime();
  const when = d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  return expired ? `${when} (ended)` : when;
}

function describeEvent(event: GuestEvent): string {
  const when = formatWhen(event.at);
  const map: Record<string, string> = {
    invited: 'Invitation link created',
    'signed in': 'Signed in',
    'signed out': 'Signed out',
    paused: 'Access paused',
    'let in again': 'Access allowed again',
    removed: 'Invitation taken back',
    'may write to a child': 'Allowed to message a child',
    'may no longer write to a child': 'No longer allowed to message a child',
  };
  const label = map[event.action] || event.action;
  const detail = event.detail ? ` (${event.detail})` : '';
  return `${label}${detail} -- ${when}`;
}

export default function FamilyGuests() {
  const [state, setState] = useState<Load>({ kind: 'loading' });
  const [name, setName] = useState('');
  const [roomId, setRoomId] = useState('');
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [freshLink, setFreshLink] = useState<{ name: string; token: string; expires_at: string } | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<GuestRow | null>(null);
  const [copied, setCopied] = useState(false);

  async function load(): Promise<void> {
    try {
      const [guestsRes, roomsRes] = await Promise.all([
        apiFetch(GUESTS_API),
        apiFetch(ROOMS_API),
      ]);
      if (guestsRes.status === 401 || guestsRes.status === 403) {
        setState({ kind: 'forbidden' });
        return;
      }
      if (!guestsRes.ok) {
        setState({ kind: 'error', message: 'Could not load guests right now.' });
        return;
      }
      const guestsData = (await guestsRes.json()) as { guests?: GuestRow[] };
      let rooms: Room[] = [];
      if (roomsRes.ok) {
        const roomsData = (await roomsRes.json()) as { rooms?: Room[] } | Room[];
        const raw = Array.isArray(roomsData) ? roomsData : roomsData.rooms || [];
        rooms = raw
          .filter((r) => (r.kind || 'group') === 'group')
          .map((r) => ({ id: r.id, name: r.name || 'Unnamed chat', kind: r.kind }));
      }
      const guests = Array.isArray(guestsData.guests) ? guestsData.guests : [];
      setState({ kind: 'ready', guests, rooms });
      setRoomId((current) => {
        if (current && rooms.some((r) => r.id === current)) return current;
        return rooms[0]?.id || '';
      });
    } catch {
      setState({ kind: 'error', message: 'No connection. Could not load guests.' });
    }
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the page loads its list once on mount
    void load();
  }, []);

  function inviteLink(token: string): string {
    return `${window.location.origin}/guest?invite=${encodeURIComponent(token)}`;
  }

  async function copyLink(link: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setNotice({ tone: 'err', text: 'Could not copy the link. You can select and copy it manually.' });
    }
  }

  async function shareLink(link: string, guestName: string): Promise<void> {
    if (navigator.share) {
      try {
        await navigator.share({ title: 'Family chat invitation', text: `Invitation for ${guestName}`, url: link });
        return;
      } catch {
        // User cancelled or share failed; fall back to copy.
      }
    }
    await copyLink(link);
  }

  async function createInvite(): Promise<void> {
    const trimmed = name.trim();
    if (!trimmed || !roomId || creating) return;
    setCreating(true);
    setNotice(null);
    setFreshLink(null);
    setCopied(false);
    try {
      const res = await apiFetch(GUESTS_API, {
        method: 'POST',
        body: JSON.stringify({ name: trimmed, room_ids: [roomId] }),
      });
      if (res.status === 401 || res.status === 403) {
        setState({ kind: 'forbidden' });
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : 'Could not create the invitation.';
        setNotice({ tone: 'err', text: detail });
        return;
      }
      setFreshLink({ name: data.name, token: data.token, expires_at: data.expires_at });
      setName('');
      setNotice({ tone: 'ok', text: `Invitation created for ${data.name}. Copy the link now -- it is shown only once.` });
      await load();
    } catch {
      setNotice({ tone: 'err', text: 'No connection. The invitation was not created.' });
    } finally {
      setCreating(false);
    }
  }

  async function makeNewLink(guest: GuestRow): Promise<void> {
    setBusy(guest.username);
    setNotice(null);
    setCopied(false);
    try {
      const res = await apiFetch(`${GUESTS_API}/${encodeURIComponent(guest.username)}/link`, { method: 'POST' });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setNotice({ tone: 'err', text: typeof data?.detail === 'string' ? data.detail : 'Could not create a new link.' });
        return;
      }
      setFreshLink({ name: data.name, token: data.token, expires_at: data.expires_at });
      setNotice({ tone: 'ok', text: `New link created for ${guest.name}. The old link no longer works. Copy this link now -- it is shown only once.` });
      await load();
    } catch {
      setNotice({ tone: 'err', text: 'No connection. Could not create a new link.' });
    } finally {
      setBusy(null);
    }
  }

  async function setPaused(guest: GuestRow, paused: boolean): Promise<void> {
    setBusy(guest.username);
    setNotice(null);
    try {
      const res = await apiFetch(`${GUESTS_API}/${encodeURIComponent(guest.username)}`, {
        method: 'PATCH',
        body: JSON.stringify({ paused }),
      });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setNotice({ tone: 'err', text: typeof data?.detail === 'string' ? data.detail : 'Could not update access.' });
        return;
      }
      setNotice({ tone: 'ok', text: paused ? `${guest.name}'s access is paused.` : `${guest.name} can use the chat again.` });
      await load();
    } catch {
      setNotice({ tone: 'err', text: 'No connection. Could not update access.' });
    } finally {
      setBusy(null);
    }
  }

  async function removeGuest(guest: GuestRow): Promise<void> {
    setBusy(guest.username);
    setNotice(null);
    try {
      const res = await apiFetch(`${GUESTS_API}/${encodeURIComponent(guest.username)}`, { method: 'DELETE' });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setNotice({ tone: 'err', text: typeof data?.detail === 'string' ? data.detail : 'Could not take back the invitation.' });
        return;
      }
      setConfirmRemove(null);
      setNotice({ tone: 'ok', text: `${guest.name}'s invitation was taken back.` });
      await load();
    } catch {
      setNotice({ tone: 'err', text: 'No connection. Could not take back the invitation.' });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="fg-page">
      <style>{`
        .fg-page {
          min-height: 100dvh;
          background: #0f172a;
          color: #e2e8f0;
          font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
          line-height: 1.4;
        }
        .fg-wrap {
          max-width: 56rem;
          margin: 0 auto;
          padding: max(16px, env(safe-area-inset-top)) 16px max(24px, env(safe-area-inset-bottom));
        }
        .fg-back {
          display: inline-flex;
          align-items: center;
          min-height: 44px;
          padding: 8px 0;
          color: #c4b5fd;
          text-decoration: none;
          overflow-wrap: anywhere;
        }
        .fg-back:hover { text-decoration: underline; }
        .fg-title { margin: 4px 0 6px; font-size: clamp(1.35rem, 4vw, 2rem); color: #fff; overflow-wrap: anywhere; }
        .fg-lead { margin: 0 0 20px; color: #94a3b8; max-width: 48rem; overflow-wrap: anywhere; }
        .fg-card {
          background: rgba(255,255,255,0.05);
          border: 1px solid rgba(255,255,255,0.1);
          border-radius: 16px;
          padding: 18px;
          margin-bottom: 16px;
        }
        .fg-card h2 { margin: 0 0 10px; font-size: 1.15rem; color: #fff; overflow-wrap: anywhere; }
        .fg-card p { margin: 0 0 10px; color: #cbd5e1; overflow-wrap: anywhere; }
        .fg-card p:last-child { margin-bottom: 0; }
        .fg-label { display: block; font-size: 0.92rem; color: #dbe4f0; margin-bottom: 6px; }
        .fg-input, .fg-select {
          width: 100%;
          min-height: 44px;
          padding: 10px 12px;
          border-radius: 10px;
          border: 1px solid rgba(255,255,255,0.16);
          background: rgba(15,23,42,0.9);
          color: #e2e8f0;
          font: inherit;
          box-sizing: border-box;
        }
        .fg-input:focus-visible, .fg-select:focus-visible, .fg-btn:focus-visible, .fg-back:focus-visible, .fg-link:focus-visible {
          outline: 2px solid #a78bfa;
          outline-offset: 2px;
        }
        .fg-field { margin-bottom: 14px; }
        .fg-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
        .fg-btn {
          min-height: 44px;
          min-width: 44px;
          padding: 10px 16px;
          border-radius: 10px;
          border: 1px solid rgba(255,255,255,0.16);
          background: rgba(255,255,255,0.06);
          color: #e2e8f0;
          font: inherit;
          cursor: pointer;
          overflow-wrap: anywhere;
        }
        .fg-btn:hover { background: rgba(255,255,255,0.1); }
        .fg-btn:disabled { opacity: 0.6; cursor: not-allowed; }
        .fg-btn-primary { background: #4f46e5; border-color: #6366f1; color: #fff; font-weight: 600; }
        .fg-btn-primary:hover { background: #6366f1; }
        .fg-btn-danger { border-color: rgba(248,113,113,0.45); color: #fecaca; }
        .fg-btn-danger:hover { background: rgba(127,29,29,0.35); }
        .fg-muted { color: #94a3b8; font-size: 0.9rem; overflow-wrap: anywhere; }
        .fg-notice { padding: 12px 14px; border-radius: 10px; margin-bottom: 16px; overflow-wrap: anywhere; }
        .fg-notice.ok { background: rgba(34,197,94,0.12); border: 1px solid rgba(34,197,94,0.3); color: #dcfce7; }
        .fg-notice.err { background: rgba(239,68,68,0.12); border: 1px solid rgba(239,68,68,0.3); color: #fecaca; }
        .fg-link-box {
          margin-top: 12px;
          padding: 12px;
          border-radius: 10px;
          background: rgba(15,23,42,0.7);
          border: 1px solid rgba(255,255,255,0.12);
        }
        .fg-link {
          display: block;
          color: #c4b5fd;
          word-break: break-all;
          overflow-wrap: anywhere;
          min-height: 44px;
          padding: 6px 0;
        }
        .fg-list { display: flex; flex-direction: column; gap: 14px; }
        .fg-guest {
          border: 1px solid rgba(255,255,255,0.1);
          border-radius: 14px;
          padding: 16px;
          background: rgba(255,255,255,0.03);
        }
        .fg-guest-name { margin: 0; font-size: 1.05rem; color: #fff; overflow-wrap: anywhere; }
        .fg-guest-meta { margin: 8px 0 0; padding: 0; list-style: none; display: grid; gap: 6px; }
        .fg-guest-meta li { color: #cbd5e1; overflow-wrap: anywhere; }
        .fg-guest-meta strong { color: #e2e8f0; }
        .fg-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
        .fg-confirm {
          margin-top: 14px;
          padding: 14px;
          border-radius: 10px;
          background: rgba(127,29,29,0.2);
          border: 1px solid rgba(248,113,113,0.25);
        }
        .fg-confirm p { margin: 0 0 10px; color: #fecaca; }
        .fg-empty { color: #94a3b8; padding: 8px 0; }
        @media (max-width: 420px) {
          .fg-actions { flex-direction: column; align-items: stretch; }
          .fg-btn { width: 100%; }
        }
      `}</style>
      <div className="fg-wrap">
        <a className="fg-back" href="/family">Back to Family</a>
        <h1 className="fg-title">Guest chats</h1>
        <p className="fg-lead">
          Invite someone by name to one chat. They only see the chats you invite them to. You can take back access at any time.
        </p>

        {state.kind === 'loading' && (
          <div className="fg-card" role="status" aria-live="polite">
            <p className="fg-muted">Loading...</p>
          </div>
        )}

        {state.kind === 'forbidden' && (
          <div className="fg-card" role="alert">
            <h2>Only for parents</h2>
            <p>This page is for parents. If you need access, ask a parent in your family.</p>
            <p><a className="fg-back" href="/family">Go to Family</a></p>
          </div>
        )}

        {state.kind === 'error' && (
          <div className="fg-card" role="alert">
            <h2>Something went wrong</h2>
            <p>{state.message}</p>
            <button type="button" className="fg-btn fg-btn-primary" onClick={() => { setState({ kind: 'loading' }); void load(); }}>
              Try again
            </button>
          </div>
        )}

        {state.kind === 'ready' && (
          <>
            {notice && <div className={`fg-notice ${notice.tone}`} role="status">{notice.text}</div>}

            <section className="fg-card" aria-labelledby="invite-heading">
              <h2 id="invite-heading">Invite someone</h2>
              <p className="fg-muted" style={{ marginBottom: 14 }}>
                The link works for 7 days and can be used once. After they open it, the code is removed from the address bar.
              </p>
              <div className="fg-field">
                <label className="fg-label" htmlFor="guest-name">Name</label>
                <input
                  id="guest-name"
                  className="fg-input"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={60}
                  placeholder="For example: Grandma"
                  autoComplete="off"
                />
              </div>
              <div className="fg-field">
                <label className="fg-label" htmlFor="guest-room">Chat</label>
                <select
                  id="guest-room"
                  className="fg-select"
                  value={roomId}
                  onChange={(e) => setRoomId(e.target.value)}
                  disabled={state.rooms.length === 0}
                >
                  {state.rooms.length === 0 && <option value="">No group chats available</option>}
                  {state.rooms.map((room) => (
                    <option key={room.id} value={room.id}>{room.name}</option>
                  ))}
                </select>
                {state.rooms.length === 0 && (
                  <p className="fg-muted" style={{ marginTop: 8 }}>You need a group chat before you can invite someone.</p>
                )}
              </div>
              <button
                type="button"
                className="fg-btn fg-btn-primary"
                onClick={() => void createInvite()}
                disabled={creating || !name.trim() || !roomId}
              >
                {creating ? 'Creating...' : 'Create invitation link'}
              </button>

              {freshLink && (
                <div className="fg-link-box" aria-label="Invitation link">
                  <p style={{ margin: '0 0 6px', color: '#fff', fontWeight: 600 }}>
                    Link for {freshLink.name}
                  </p>
                  <p className="fg-muted" style={{ marginBottom: 8 }}>
                    Show this link only once. It ends {formatEnd(freshLink.expires_at)}.
                  </p>
                  <a className="fg-link" href={inviteLink(freshLink.token)}>
                    {inviteLink(freshLink.token)}
                  </a>
                  <div className="fg-row" style={{ marginTop: 10 }}>
                    <button type="button" className="fg-btn" onClick={() => void copyLink(inviteLink(freshLink.token))}>
                      {copied ? 'Copied' : 'Copy link'}
                    </button>
                    <button type="button" className="fg-btn" onClick={() => void shareLink(inviteLink(freshLink.token), freshLink.name)}>
                      Share link
                    </button>
                  </div>
                </div>
              )}
            </section>

            <section className="fg-card" aria-labelledby="guests-heading">
              <h2 id="guests-heading">People invited</h2>
              {state.guests.length === 0 ? (
                <p className="fg-empty">No one has been invited yet.</p>
              ) : (
                <div className="fg-list">
                  {state.guests.map((guest) => (
                    <article key={guest.username} className="fg-guest" aria-label={guest.name}>
                      <h3 className="fg-guest-name">{guest.name}</h3>
                      <ul className="fg-guest-meta">
                        <li><strong>Last visit:</strong> {formatWhen(guest.last_seen_at)}</li>
                        <li><strong>Link ends:</strong> {formatEnd(guest.invite_expires_at)}</li>
                        <li><strong>Chats:</strong> {guest.rooms.length > 0 ? guest.rooms.map((r) => r.name).join(', ') : 'None'}</li>
                        <li><strong>Access:</strong> {guest.paused ? 'Paused' : 'Allowed'}</li>
                      </ul>
                      {guest.events.length > 0 && (
                        <p className="fg-muted" style={{ marginTop: 10 }}>
                          Last activity: {describeEvent(guest.events[0])}
                        </p>
                      )}

                      <div className="fg-actions">
                        <button type="button" className="fg-btn" onClick={() => void makeNewLink(guest)} disabled={busy === guest.username}>
                          New link
                        </button>
                        <button type="button" className="fg-btn" onClick={() => void setPaused(guest, !guest.paused)} disabled={busy === guest.username}>
                          {guest.paused ? 'Allow access again' : 'Pause access'}
                        </button>
                        <button type="button" className="fg-btn fg-btn-danger" onClick={() => setConfirmRemove(guest)} disabled={busy === guest.username}>
                          Take back invitation
                        </button>
                      </div>

                      {confirmRemove?.username === guest.username && (
                        <div className="fg-confirm" role="alertdialog" aria-label={`Take back invitation for ${guest.name}`}>
                          <p>Take back {guest.name}'s invitation? They will lose access right away. Their messages will stay in the chat.</p>
                          <div className="fg-row">
                            <button type="button" className="fg-btn fg-btn-danger" onClick={() => void removeGuest(guest)} disabled={busy === guest.username}>
                              {busy === guest.username ? 'Taking back...' : 'Take back invitation'}
                            </button>
                            <button type="button" className="fg-btn" onClick={() => setConfirmRemove(null)} disabled={busy === guest.username}>
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                    </article>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
