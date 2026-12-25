import { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Check, Copy, Link2, Pause, Play, Share2, UserMinus, UserPlus, Users } from 'lucide-react';
import { Link } from 'react-router-dom';
import { confirmDialog } from '../components/ui/confirmDialog';
import PageHeader from '../components/ui/PageHeader';
import { CardSkeletons, EmptyState, ErrorRetry } from '../components/ui/StateViews';
import { Toggle } from '../components/ui/Toggle';
import { getServerOrigin } from '../lib/serverUrl';
import { apiClient } from '../services/api';

type Room = { id: string; name: string; kind?: string };
type Child = { username: string; name: string };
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
type NewLink = { name: string; token: string; expires_at: string };
type Load =
  | { kind: 'loading' }
  | { kind: 'forbidden' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; guests: GuestRow[]; rooms: Room[]; children: Child[] };

const GUESTS_API = '/api/chat/guests';
const BUTTON = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-50';
const FIELD = 'min-h-11 w-full rounded-xl border border-white/10 bg-slate-900/60 px-3 text-base text-slate-100 disabled:opacity-50';
const EVENTS: Record<string, string> = {
  invited: 'Invitation link made',
  'signed in': 'Signed in',
  'signed out': 'Left',
  paused: 'Access paused',
  'let in again': 'Access allowed again',
  'may write to a child': 'May write to a child',
  'may no longer write to a child': 'May no longer write to a child',
};

const statusOf = (error: unknown): number =>
  Number((error as { response?: { status?: number } } | null)?.response?.status ?? 0);

/** What to tell a parent when the server said no: its own sentence, or that it was not reached. */
function reason(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (typeof detail === 'string' && detail && statusOf(error) < 500) return detail;
  return statusOf(error) ? 'The server had a problem. Please try again.' : 'The server could not be reached. Please try again.';
}

function when(iso: string | null): string {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

function linkState(iso: string | null): string {
  if (!iso) return 'No open link';
  return new Date(iso).getTime() <= Date.now() ? `Ended ${when(iso)}, not used` : `Not used yet, works until ${when(iso)}`;
}

/** The parents' page: who is a guest in the family chat, and everything a guest may do. */
export default function FamilyGuests() {
  const [state, setState] = useState<Load>({ kind: 'loading' });
  const [name, setName] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [link, setLink] = useState<NewLink | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async (): Promise<void> => {
    try {
      const [guests, rooms, family] = await Promise.all([
        apiClient.get(GUESTS_API),
        apiClient.get('/api/chat/rooms'),
        apiClient.get('/api/users/family-directory'),
      ]);
      const groups = ((rooms.data?.rooms ?? []) as Room[]).filter((room) => room.kind === 'group');
      const people = (Array.isArray(family.data) ? family.data : []) as { username: string; display_name?: string; family_role?: string }[];
      setState({
        kind: 'ready',
        guests: guests.data.guests as GuestRow[],
        rooms: groups.map((room) => ({ id: room.id, name: room.name || 'Chat without a name' })),
        children: people
          .filter((person) => person.family_role === 'child' || person.family_role === 'teen')
          .map((person) => ({ username: person.username.toLowerCase(), name: person.display_name || person.username })),
      });
      setPicked((current) => (groups.length === 1 ? [groups[0].id] : current.filter((id) => groups.some((room) => room.id === id))));
    } catch (error) {
      setState(statusOf(error) === 403 ? { kind: 'forbidden' } : { kind: 'error', message: reason(error) });
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the page loads its list once on mount
    void load();
  }, [load]);

  /** One change at a time. It counts as done only when the server says so; then the list is read again. */
  async function change(key: string, done: string, failed: string, action: () => Promise<void>): Promise<void> {
    if (busy) return;
    setBusy(key);
    setNotice(null);
    try {
      await action();
      setNotice({ ok: true, text: done });
    } catch (error) {
      setNotice({ ok: false, text: `${failed} ${reason(error)}` });
    }
    await load();
    setBusy('');
  }

  const guestUrl = (guest: GuestRow) => `${GUESTS_API}/${encodeURIComponent(guest.username)}`;

  function show(data: NewLink): void {
    if (!data?.token) throw new Error('no link in the answer');
    setLink(data);
    setCopied(false);
  }

  function invite(): void {
    const wanted = name.trim();
    if (!wanted || !picked.length) return;
    void change('invite', `The invitation for ${wanted} is ready. Send the link now: it is shown only once.`, `${wanted} was not invited.`, async () => {
      show((await apiClient.post(GUESTS_API, { name: wanted, room_ids: picked })).data);
      setName('');
    });
  }

  async function newLink(guest: GuestRow): Promise<void> {
    void change(`link:${guest.username}`, `A new link for ${guest.name} is ready. Links made before no longer work.`, 'There is no new link.', async () => {
      show((await apiClient.post(`${guestUrl(guest)}/link`)).data);
    });
  }

  function pause(guest: GuestRow): void {
    const paused = !guest.paused;
    void change(
      `pause:${guest.username}`,
      paused ? `${guest.name} can no longer read or write until you allow it again.` : `${guest.name} can use the chat again.`,
      paused ? `${guest.name} still has access.` : `${guest.name} is still paused.`,
      async () => { await apiClient.patch(guestUrl(guest), { paused }); },
    );
  }

  async function remove(guest: GuestRow): Promise<void> {
    const answer = await confirmDialog({
      title: `Take back the invitation of ${guest.name}?`,
      body: `${guest.name} loses access right away, on every device. What was written can stay in the chat or go as well.`,
      cancelLabel: 'Keep guest',
      choices: [
        { value: 'with-messages', label: 'Take back and delete messages', danger: true },
        { value: 'only', label: 'Take back, keep messages', danger: true },
      ],
    });
    if (!answer) return;
    void change(`remove:${guest.username}`, `${guest.name} no longer has access.`, `${guest.name} still has access.`, async () => {
      await apiClient.delete(guestUrl(guest), { params: { delete_messages: answer === 'with-messages' } });
      if (link?.name === guest.name) setLink(null);
    });
  }

  function allowChild(guest: GuestRow, child: Child, allowed: boolean): void {
    void change(
      `child:${guest.username}`,
      allowed ? `${guest.name} and ${child.name} can write to each other privately.` : `${guest.name} and ${child.name} can no longer write to each other privately.`,
      'Nothing was changed.',
      async () => { await apiClient.put(`${guestUrl(guest)}/children/${encodeURIComponent(child.username)}`, { allowed }); },
    );
  }

  const address = link ? `${getServerOrigin()}/guest?invite=${encodeURIComponent(link.token)}` : '';

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
    } catch {
      setNotice({ ok: false, text: 'The link could not be copied. Hold it and copy it by hand.' });
    }
  }

  async function share(): Promise<void> {
    if (!navigator.share) {
      await copy();
      return;
    }
    try {
      await navigator.share({ title: 'Family chat', text: `${link?.name}, here is your invitation to our family chat.`, url: address });
    } catch (error) {
      if ((error as Error)?.name !== 'AbortError') await copy();
    }
  }

  const childName = (username: string) =>
    (state.kind === 'ready' && state.children.find((child) => child.username === username)?.name) || username;

  return (
    <div className="mx-auto max-w-4xl space-y-4 pb-24">
      <PageHeader
        icon={Users}
        title="Guests in the family chat"
        subtitle="Family and friends from outside. They see the chats you invite them to and nothing else of Jarvis."
        actions={<Link to="/family" className={BUTTON}><ArrowLeft size={16} aria-hidden />Family</Link>}
      />

      {state.kind === 'loading' && <CardSkeletons count={2} label="Loading guests" />}
      {state.kind === 'error' && (
        <ErrorRetry title="The guests could not be loaded" detail={state.message} onRetry={() => { setState({ kind: 'loading' }); void load(); }} />
      )}
      {state.kind === 'forbidden' && (
        <EmptyState icon={<Users size={24} />} title="Only for parents" detail="Parents decide who is a guest in the family chat. Ask one of them if you would like to invite somebody." />
      )}

      {state.kind === 'ready' && (
        <>
          {notice && (
            <p
              role={notice.ok ? 'status' : 'alert'}
              className={`break-words rounded-xl border p-3 text-sm ${notice.ok ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200' : 'border-red-500/30 bg-red-500/10 text-red-200'}`}
            >
              {notice.text}
            </p>
          )}

          <section className="glass-panel space-y-4 rounded-2xl border border-white/10 p-4 sm:p-5" aria-labelledby="invite-heading">
            <h2 id="invite-heading" className="text-lg font-semibold text-white">Invite somebody</h2>
            <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); invite(); }}>
              <label className="block min-w-0 space-y-1 text-sm text-slate-300">
                <span>Name</span>
                <input className={FIELD} value={name} maxLength={60} autoComplete="off" placeholder="For example: Grandma" onChange={(event) => setName(event.target.value)} />
              </label>
              <fieldset className="min-w-0 text-sm text-slate-300">
                <legend>Chats this person may see</legend>
                {state.rooms.length === 0 && <p className="flex min-h-11 items-center text-slate-400">No group chat yet</p>}
                {state.rooms.map((room) => (
                  <label key={room.id} className="flex min-h-11 cursor-pointer items-center gap-3 text-base text-slate-100">
                    <input
                      type="checkbox"
                      className="h-5 w-5 shrink-0 accent-blue-600"
                      checked={picked.includes(room.id)}
                      onChange={() => setPicked((now) => (now.includes(room.id) ? now.filter((id) => id !== room.id) : [...now, room.id]))}
                    />
                    <span className="min-w-0 break-words">{room.name}</span>
                  </label>
                ))}
              </fieldset>
              <button type="submit" disabled={Boolean(busy) || !name.trim() || !picked.length} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-blue-600 px-4 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50 sm:col-span-2 sm:justify-self-start">
                <UserPlus size={16} aria-hidden />{busy === 'invite' ? 'Making the link...' : 'Make an invitation link'}
              </button>
            </form>
            <p className="text-sm text-slate-400">
              {state.rooms.length
                ? 'The link works for 7 days and for one device. Send it only to this person: whoever opens it first is let in.'
                : 'Guests are invited to group chats. Make one in the family chat first.'}
            </p>
            {link && (
              <div className="space-y-3 rounded-xl border border-white/10 bg-white/5 p-3" role="group" aria-label={`Invitation link for ${link.name}`}>
                <p className="break-words text-sm font-semibold text-white">Link for {link.name}, works until {when(link.expires_at)}</p>
                <p className="select-all break-all text-sm text-blue-300">{address}</p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={BUTTON} onClick={() => void share()}><Share2 size={16} aria-hidden />Send</button>
                  <button type="button" className={BUTTON} onClick={() => void copy()}>
                    {copied ? <Check size={16} aria-hidden /> : <Copy size={16} aria-hidden />}{copied ? 'Copied' : 'Copy'}
                  </button>
                </div>
              </div>
            )}
          </section>

          {state.guests.length === 0 && (
            <EmptyState icon={<Users size={24} />} title="No guests yet" detail="Invite a grandparent, an aunt or a friend with a link." />
          )}
          {state.guests.map((guest) => (
            <article key={guest.username} className="glass-panel space-y-3 rounded-2xl border border-white/10 p-4 sm:p-5" aria-label={guest.name}>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="min-w-0 break-words text-lg font-semibold text-white">{guest.name}</h2>
                {guest.paused && <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-200">Paused</span>}
              </div>
              <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-2">
                {[
                  ['Last visit', when(guest.last_seen_at) || 'Not yet'],
                  ['Invitation link', linkState(guest.invite_expires_at)],
                  ['Chats', guest.rooms.map((room) => room.name || 'Chat without a name').join(', ') || 'None'],
                  ['Private messages with', guest.children.map(childName).join(', ') || 'No child'],
                ].map(([label, value]) => (
                  <div key={label} className="min-w-0">
                    <dt className="text-slate-400">{label}</dt>
                    <dd className="break-words text-slate-200">{value}</dd>
                  </div>
                ))}
              </dl>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={BUTTON} disabled={Boolean(busy)} onClick={() => void newLink(guest)}><Link2 size={16} aria-hidden />New link</button>
                <button type="button" className={BUTTON} disabled={Boolean(busy)} onClick={() => pause(guest)}>
                  {guest.paused ? <Play size={16} aria-hidden /> : <Pause size={16} aria-hidden />}{guest.paused ? 'Allow again' : 'Pause'}
                </button>
                <button type="button" className={`${BUTTON} text-red-300`} disabled={Boolean(busy)} onClick={() => void remove(guest)}><UserMinus size={16} aria-hidden />Take back</button>
              </div>
              {state.children.length > 0 && (
                <details className="rounded-xl border border-white/10 bg-white/5 px-3">
                  <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold text-slate-200">Private messages with a child</summary>
                  <p className="pb-2 text-sm text-slate-400">Off unless you switch it on, for each child.</p>
                  <ul className="space-y-1 pb-3">
                    {state.children.map((child) => (
                      <li key={child.username} className="flex min-h-11 items-center justify-between gap-3">
                        <span className="min-w-0 break-words text-sm text-slate-200">{child.name}</span>
                        <Toggle
                          checked={guest.children.includes(child.username)}
                          disabled={Boolean(busy)}
                          ariaLabel={`${guest.name} and ${child.name} may write to each other privately`}
                          onChange={(next) => allowChild(guest, child, next)}
                        />
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {guest.events.length > 0 && (
                <details className="rounded-xl border border-white/10 bg-white/5 px-3">
                  <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold text-slate-200">What happened</summary>
                  <ul className="space-y-1 pb-3 text-sm text-slate-300">
                    {guest.events.map((event, index) => (
                      <li key={`${event.at}-${index}`} className="break-words">
                        {EVENTS[event.action] || event.action}{event.detail ? `: ${childName(event.detail)}` : ''}, {when(event.at)}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </article>
          ))}
        </>
      )}
    </div>
  );
}
