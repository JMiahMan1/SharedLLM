import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { apiClient } from '../services/api';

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
  return `${label}${detail} at ${when}`;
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
        apiClient.get(GUESTS_API, { validateStatus: () => true }),
        apiClient.get(ROOMS_API, { validateStatus: () => true }),
      ]);
      if (guestsRes.status === 401) {
        setState({ kind: 'forbidden' });
        return;
      }
      if (guestsRes.status === 403) {
        setState({ kind: 'forbidden' });
        return;
      }
      if (guestsRes.status >= 500) {
        setState({ kind: 'error', message: 'Could not load guests right now.' });
        return;
      }
      const guestsData = guestsRes.data as { guests?: GuestRow[] };
      let rooms: Room[] = [];
      if (roomsRes.status === 200) {
        const roomsData = roomsRes.data as { rooms?: Room[] } | Room[];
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
      const res = await apiClient.post(GUESTS_API, { name: trimmed, room_ids: [roomId] }, { validateStatus: () => true });
      if (res.status === 401 || res.status === 403) {
        setState({ kind: 'forbidden' });
        return;
      }
      const data = res.data as { name?: string; token?: string; expires_at?: string };
      setFreshLink({ name: data.name || trimmed, token: data.token || '', expires_at: data.expires_at || '' });
      setName('');
      setNotice({ tone: 'ok', text: `Invitation created for ${data.name || trimmed}. Copy the link now -- this link is shown only once.` });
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
      const res = await apiClient.post(`${GUESTS_API}/${encodeURIComponent(guest.username)}/link`, {}, { validateStatus: () => true });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
      const data = res.data as { name?: string; token?: string; expires_at?: string };
      setFreshLink({ name: data.name || guest.name, token: data.token || '', expires_at: data.expires_at || '' });
      setNotice({ tone: 'ok', text: `New link created for ${guest.name}. The old link no longer works. Copy this link now -- this link is shown only once.` });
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
      const res = await apiClient.patch(`${GUESTS_API}/${encodeURIComponent(guest.username)}`, { paused }, { validateStatus: () => true });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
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
      const res = await apiClient.delete(`${GUESTS_API}/${encodeURIComponent(guest.username)}`, { validateStatus: () => true });
      if (res.status === 401 || res.status === 403) { setState({ kind: 'forbidden' }); return; }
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
    <div className="min-h-dvh bg-slate-950 text-slate-200 font-sans antialiased">
      <div className="mx-auto max-w-[56rem] px-4 pb-8 sm:px-6 sm:pb-12">
        <Link to="/family" className="inline-flex min-h-[44px] items-center justify-center rounded-full border border-white/15 px-2 text-xs font-medium text-purple-300 hover:bg-white/[0.06] focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2" aria-label="Back to Family">
          Back to Family
        </Link>
        <h1 className="mt-4 mb-2 text-2xl font-bold text-white sm:text-3xl">Guest chats</h1>
        <p className="mb-8 text-slate-400 max-w-2xl">
          Invite someone by name to one chat. They only see the chats you invite them to. You can take back access at any time.
        </p>

        {state.kind === 'loading' && (
          <div className="bg-white/5 border border-white/10 rounded-2xl p-4 text-slate-400" role="status" aria-live="polite">
            <p>Loading...</p>
          </div>
        )}

        {state.kind === 'forbidden' && (
          <div className="bg-white/5 border border-white/10 rounded-2xl p-4" role="alert">
            <h2 className="text-white text-lg font-semibold">Only for parents</h2>
            <p className="text-slate-400">This page is for parents. If you need access, ask a parent in your family.</p>
            <p className="mt-2"><Link to="/family" className="text-purple-300 hover:underline">Go to Family</Link></p>
          </div>
        )}

        {state.kind === 'error' && (
          <div className="bg-white/5 border border-white/10 rounded-2xl p-4" role="alert">
            <h2 className="text-white text-lg font-semibold">Something went wrong</h2>
            <p className="text-slate-400">{state.message}</p>
            <button type="button" className="mt-3 min-h-[44px] min-w-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 font-medium hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2" onClick={() => { setState({ kind: 'loading' }); void load(); }}>
              Try again
            </button>
          </div>
        )}

        {state.kind === 'ready' && (
          <>
            {notice && (
              <div className={`mb-4 p-3 rounded-lg ${notice.tone === 'ok' ? 'bg-emerald-500/12 border border-emerald-500/30 text-emerald-100' : 'bg-rose-500/12 border border-rose-500/30 text-rose-100'}`} role="status">
                {notice.text}
              </div>
            )}

            <section className="bg-white/5 border border-white/10 rounded-2xl p-4 mb-6" aria-labelledby="invite-heading">
              <h2 id="invite-heading" className="text-white text-lg font-semibold mb-2">Invite someone</h2>
              <p className="text-slate-400 mb-4">
                The link works for 7 days and can be used once. After they open it, the code is removed from the address bar.
              </p>
              <div className="mb-4">
                <label htmlFor="guest-name" className="block text-sm text-slate-300 mb-1.5">Name</label>
                <input
                  id="guest-name"
                  className="w-full min-h-[44px] px-3 py-2.5 rounded-lg border border-white/20 bg-slate-900/90 text-slate-200 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={60}
                  placeholder="For example: Grandma"
                  autoComplete="off"
                />
              </div>
              <div className="mb-4">
                <label htmlFor="guest-room" className="block text-sm text-slate-300 mb-1.5">Chat</label>
                <select
                  id="guest-room"
                  className="w-full min-h-[44px] px-3 py-2.5 rounded-lg border border-white/20 bg-slate-900/90 text-slate-200 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2"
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
                  <p className="mt-2 text-slate-400 text-sm">You need a group chat before you can invite someone.</p>
                )}
              </div>
              <button
                type="button"
                className="min-h-[44px] px-4 py-2.5 rounded-lg border border-indigo-500 bg-indigo-600 text-white font-semibold hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-indigo-400 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed"
                onClick={() => void createInvite()}
                disabled={creating || !name.trim() || !roomId}
              >
                {creating ? 'Creating...' : 'Create invitation link'}
              </button>

              {freshLink && (
                <div className="mt-4 p-3 rounded-lg bg-slate-900/70 border border-white/12" aria-label="Invitation link">
                  <p className="text-white font-semibold mb-1">Link for {freshLink.name}</p>
                  <p className="text-slate-400 text-sm mb-2">
                    This link is shown only once. It ends {formatEnd(freshLink.expires_at)}.
                  </p>
                  <a className="text-purple-300 break-all min-h-[44px] py-1 block" href={inviteLink(freshLink.token)}>
                    {inviteLink(freshLink.token)}
                  </a>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2" onClick={() => void copyLink(inviteLink(freshLink.token))}>
                      {copied ? 'Copied' : 'Copy link'}
                    </button>
                    <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2" onClick={() => void shareLink(inviteLink(freshLink.token), freshLink.name)}>
                      Share link
                    </button>
                  </div>
                </div>
              )}
            </section>

            <section className="bg-white/5 border border-white/10 rounded-2xl p-4" aria-labelledby="guests-heading">
              <h2 id="guests-heading" className="text-white text-lg font-semibold mb-2">People invited</h2>
              {state.guests.length === 0 ? (
                <p className="text-slate-400">No one has been invited yet.</p>
              ) : (
                <div className="flex flex-col gap-4">
                  {state.guests.map((guest) => (
                    <article key={guest.username} className="border border-white/10 rounded-2xl bg-white/3 p-4" aria-label={guest.name}>
                      <h3 className="text-white font-semibold text-lg mb-0">{guest.name}</h3>
                      <ul className="mt-2 list-none space-y-2">
                        <li className="text-slate-300 text-sm"><strong className="text-slate-200">Last visit:</strong> {formatWhen(guest.last_seen_at)}</li>
                        <li className="text-slate-300 text-sm"><strong className="text-slate-200">Link ends:</strong> {formatEnd(guest.invite_expires_at)}</li>
                        <li className="text-slate-300 text-sm"><strong className="text-slate-200">Chats:</strong> {guest.rooms.length > 0 ? guest.rooms.map((r) => r.name).join(', ') : 'None'}</li>
                        <li className="text-slate-300 text-sm"><strong className="text-slate-200">Access:</strong> {guest.paused ? 'Paused' : 'Allowed'}</li>
                      </ul>
                      {guest.events.length > 0 && (
                        <p className="mt-2 text-slate-400 text-sm">Last activity: {describeEvent(guest.events[0])}</p>
                      )}

                      <div className="mt-4 flex flex-wrap gap-2">
                        <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed" onClick={() => void makeNewLink(guest)} disabled={busy === guest.username}>
                          New link
                        </button>
                        <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed" onClick={() => void setPaused(guest, !guest.paused)} disabled={busy === guest.username}>
                          {guest.paused ? 'Allow access again' : 'Pause access'}
                        </button>
                        <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-rose-500/45 text-rose-200 hover:bg-rose-900/35 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed" onClick={() => setConfirmRemove(guest)} disabled={busy === guest.username}>
                          Take back invitation
                        </button>
                      </div>

                      {confirmRemove?.username === guest.username && (
                        <div className="mt-3 p-3 rounded-lg bg-rose-900/20 border border-rose-500/25" role="alertdialog" aria-label={`Take back invitation for ${guest.name}`}>
                          <p className="text-rose-100 mb-2">Take back {guest.name}'s invitation? They will lose access right away. Their messages will stay in the chat.</p>
                          <div className="flex flex-wrap gap-2">
                            <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-rose-500/45 text-rose-200 hover:bg-rose-900/35 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed" onClick={() => void removeGuest(guest)} disabled={busy === guest.username}>
                              {busy === guest.username ? 'Taking back...' : 'Take back invitation'}
                            </button>
                            <button type="button" className="min-h-[44px] px-4 py-2.5 rounded-lg border border-white/20 bg-white/6 text-slate-200 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-indigo-500 focus-visible:outline-offset-2 disabled:opacity-60 disabled:cursor-not-allowed" onClick={() => setConfirmRemove(null)} disabled={busy === guest.username}>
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
