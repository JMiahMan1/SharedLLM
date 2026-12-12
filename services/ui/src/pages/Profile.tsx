import { useMemo } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { AlertTriangle, Lock, LockKeyhole, RefreshCw, UserRoundSearch, WifiOff, type LucideIcon } from 'lucide-react';
import { api } from '../services/api';
import { useAuth } from '../context/AuthContext';
import PageHeader, { HEADER_ACTION } from '../components/ui/PageHeader';
import { EmptyState, ErrorReference } from '../components/ui/StateViews';
import UserAvatar from '../components/UserAvatar';
import { useFamilyMembers } from '../components/chat/familyDirectory';
import ProfileAreaCard from '../components/profile/ProfileAreaCard';
import SharingPanel from '../components/profile/SharingPanel';
import { AREA_TITLES, firstName, shapeCard, type ProfileStats } from '../lib/profileStats';
import { errorReference } from '../lib/errorRef';

/** Accounts that are the household's machinery, not a person. */
const NOT_PEOPLE = new Set(['default', 'anonymous', 'household']);

/**
 * The profile page (docs/PROFILE_STATS.md): one person across Jarvis, from
 * Bible reading to garden care to game scores. A person sees all of their own;
 * the family sees each area only when its owner shares it, and the server
 * withholds the rest. Every stat opens the page that does that thing.
 *
 * The page never lets a broken answer take the app with it: a payload that is
 * not a profile at all (an empty array from a mock, a truncated response)
 * draws the recoverable state below rather than throwing, and every other
 * state says what happened in words and where to go next.
 */

/** What went wrong, distinguished far enough apart to say so usefully. */
type Failure =
  | { kind: 'offline' }
  | { kind: 'permission' }
  | { kind: 'notfound' }
  | { kind: 'broken'; reference: string };

function failureOf(error: unknown): Failure {
  if (isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 404) return { kind: 'notfound' };
    if (status === 403) return { kind: 'permission' };
    // A request that never got an answer, from a machine that is offline, is a
    // connection problem, not a broken page: retry is the right move.
    if (!status && typeof navigator !== 'undefined' && navigator.onLine === false) return { kind: 'offline' };
  }
  return { kind: 'broken', reference: errorReference(error) };
}

/** A payload the page can draw, or null when the server sent something else. */
function usableProfile(data: unknown): ProfileStats | null {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  const profile = data as Partial<ProfileStats>;
  if (!profile.person || typeof profile.person !== 'object' || Array.isArray(profile.person)) return null;
  if (!Array.isArray(profile.cards)) return null;
  return profile as ProfileStats;
}

type PanelKind = 'offline' | 'permission' | 'notfound' | 'broken';

const PANELS: Record<PanelKind, { icon: LucideIcon; tile: string; title: string; detail: string }> = {
  offline: {
    icon: WifiOff,
    tile: 'border-sky-400/20 bg-sky-400/10 text-sky-300',
    title: 'You are offline',
    detail: 'This profile loads again as soon as the connection does.',
  },
  permission: {
    icon: LockKeyhole,
    tile: 'border-amber-400/20 bg-amber-400/10 text-amber-300',
    title: 'This profile is not yours to see',
    detail: 'It is kept private. Open your own profile, or ask the owner to share it with you.',
  },
  broken: {
    icon: AlertTriangle,
    tile: 'border-red-500/20 bg-red-500/10 text-red-300',
    title: 'This profile could not load',
    detail: 'Jarvis hit a problem showing this profile. Try again, and if it keeps happening, copy the reference below.',
  },
  notfound: {
    icon: UserRoundSearch,
    tile: 'border-white/10 bg-white/5 text-slate-400',
    title: 'No one has this profile',
    detail: 'No one in the family has that name.',
  },
};

/** The recoverable state the page falls into: what happened, and a way on. */
function ProfilePanel({ kind, onRetry, own, reference }: { kind: PanelKind; onRetry: () => void; own: boolean; reference?: string }) {
  const { icon: Icon, tile, title, detail } = PANELS[kind];
  return (
    <div
      className="glass-panel mx-auto w-full max-w-xl rounded-2xl border border-white/10 p-5 sm:p-6"
      role="alert"
      data-testid={kind === 'notfound' ? 'profile-not-found' : 'profile-error'}
    >
      <div className="flex items-start gap-3">
        <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border ${tile}`} aria-hidden>
          <Icon size={18} />
        </span>
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-white sm:text-lg">{title}</h2>
          <p className="mt-1 text-sm text-slate-300">{detail}</p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {(kind === 'broken' || kind === 'offline') && (
          <button type="button" onClick={onRetry} className={HEADER_ACTION} data-testid="profile-retry">
            <RefreshCw size={14} aria-hidden />Try again
          </button>
        )}
        {kind === 'permission' && (own
          ? <Link to="/" className={HEADER_ACTION}>Go home</Link>
          : <Link to="/profile" className={HEADER_ACTION}>Open your own profile</Link>)}
        {kind === 'notfound' && <Link to="/family" className={HEADER_ACTION}>Browse the family</Link>}
        {kind === 'broken' && (own
          ? <Link to="/settings#settings-family" className={HEADER_ACTION}>Open Settings</Link>
          : <Link to="/profile" className={HEADER_ACTION}>Open your own profile</Link>)}
        {kind === 'offline' && <Link to="/" className={HEADER_ACTION}>Go home</Link>}
      </div>
      {reference ? <div className="mt-3"><ErrorReference reference={reference} /></div> : null}
    </div>
  );
}

/** Loading shaped like the page: a person, then the area cards. */
function ProfileSkeleton() {
  return (
    <div className="space-y-3" role="status" aria-label="Loading the profile" aria-busy="true" data-testid="card-skeletons">
      <div className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5">
        <div className="flex items-center gap-3">
          <div className="skeleton h-14 w-14 rounded-full sm:h-16 sm:w-16" />
          <div className="min-w-0 flex-1 space-y-2">
            <div className="skeleton h-5 w-36 rounded" />
            <div className="skeleton h-3 w-full max-w-72 rounded" />
          </div>
          <div className="skeleton h-11 w-24 rounded-xl" />
        </div>
        <div className="mt-4 flex gap-2">
          <div className="skeleton h-11 w-28 rounded-full" />
          <div className="skeleton h-11 w-28 rounded-full" />
        </div>
      </div>
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="glass-panel rounded-2xl border border-white/10 p-3.5 sm:p-4">
          <div className="flex items-center gap-2.5">
            <div className="skeleton h-8 w-8 rounded-xl" />
            <div className="skeleton h-4 w-28 rounded" />
          </div>
          <div className="mt-3 grid grid-cols-2 gap-x-4">
            {[0, 1, 2, 3].map((j) => (
              <div key={j} className="space-y-1.5 border-t border-white/5 py-2.5">
                <div className="skeleton h-3 w-16 rounded" />
                <div className="skeleton h-5 w-12 rounded" />
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export default function Profile() {
  const { user } = useAuth();
  const me = (user?.username || '').toLowerCase();
  const { username: asked } = useParams();
  const subject = (asked || me || '').toLowerCase();
  const own = Boolean(me) && subject === me;
  const key = own ? 'me' : subject;
  const members = useFamilyMembers();
  const people = useMemo(() => {
    const list = members.filter((m) => m.username && !NOT_PEOPLE.has(m.username.toLowerCase()));
    return [...list].sort((a, b) => (a.username === me ? -1 : b.username === me ? 1 : (a.display_name || '').localeCompare(b.display_name || '')));
  }, [members, me]);

  const { data: raw, isLoading, error, refetch, isFetching } = useQuery<ProfileStats>({
    queryKey: ['profile-stats', key],
    queryFn: () => api.getProfileStats(key),
    enabled: Boolean(me),
    staleTime: 60 * 1000,
    retry: false,
  });
  // The same pull refresh always did, through the query so the failure state
  // it leaves behind is the state the page shows.
  const retry = () => { void Promise.resolve(refetch()).catch(() => undefined); };

  const stats = usableProfile(raw);
  const directoryPerson = people.find((p) => p.username.toLowerCase() === subject);
  const name = stats?.person.display_name || directoryPerson?.display_name || subject;
  const who = { username: subject, name, own };
  const visible = (stats?.cards ?? []).map(shapeCard).filter((c) => c.state !== 'hidden');
  const hidden = (stats?.cards ?? []).filter((c) => c.state === 'hidden');
  const failure: Failure | null = error ? failureOf(error) : stats ? null : { kind: 'broken', reference: errorReference(new Error('the profile never arrived')) };
  const settling = isLoading || !me || (isFetching && !stats);

  return (
    // pb-clear-bottom-bar like the other pages: the bar overlays the page, so
    // a fixed pb-6 left the last content under it on a phone.
    <div className="mx-auto w-full min-w-0 max-w-3xl space-y-3 px-1 pb-clear-bottom-bar" data-testid="profile-page">
      <PageHeader
        lead={(
          <span className="relative shrink-0">
            <UserAvatar username={subject} avatar={directoryPerson?.avatar} name={name} size={56} className="ring-1 ring-white/10 sm:hidden" />
            <UserAvatar username={subject} avatar={directoryPerson?.avatar} name={name} size={64} className="ring-1 ring-white/10 hidden sm:block" />
          </span>
        )}
        title={own ? 'My profile' : `${name}'s profile`}
        subtitle={own ? 'Your streaks, scores and habits across Jarvis. Tap any of them to pick it up.' : `What ${firstName(name)} shares with the family. Tap a score to try to beat it.`}
        actions={(
          <>
            {own && (
              <a href="#profile-sharing" className={HEADER_ACTION} data-testid="profile-edit-sharing">
                Edit what you share
              </a>
            )}
            <button type="button" className={HEADER_ACTION} onClick={retry} disabled={isFetching} data-testid="profile-refresh">
              <RefreshCw size={14} aria-hidden className={isFetching ? 'animate-spin' : ''} />Refresh
            </button>
          </>
        )}
      >
        {people.length > 1 && (
          <nav aria-label="Family profiles" className="-mx-1 flex gap-2 overflow-x-auto px-1 pb-1" data-testid="profile-people">
            {people.map((p) => {
              const current = p.username.toLowerCase() === subject;
              return (
                <Link
                  key={p.username}
                  to={p.username.toLowerCase() === me ? '/profile' : `/profile/${encodeURIComponent(p.username)}`}
                  aria-current={current ? 'page' : undefined}
                  data-testid={`profile-person-${p.username}`}
                  className={`flex min-h-11 shrink-0 items-center gap-2 rounded-full border py-1 pl-1 pr-3 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-400/70 ${
                    current ? 'border-amber-300/40 bg-amber-300/10 text-white' : 'border-white/10 text-slate-300 hover:bg-white/5'
                  }`}
                >
                  <UserAvatar username={p.username} avatar={p.avatar} name={p.display_name} size={32} />
                  <span className="max-w-[8rem] truncate">{p.username.toLowerCase() === me ? 'Me' : firstName(p.display_name || p.username)}</span>
                </Link>
              );
            })}
          </nav>
        )}
      </PageHeader>

      {settling ? <ProfileSkeleton /> : failure && !stats ? (
        <ProfilePanel
          kind={failure.kind}
          own={own}
          onRetry={retry}
          reference={failure.kind === 'broken' ? failure.reference : undefined}
        />
      ) : (
        <>
          {/* A refresh that failed keeps what is on screen, and says it is old. */}
          {error && stats && (
            <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-amber-400/20 bg-amber-400/[0.06] px-3 py-2 text-xs text-amber-200" data-testid="profile-stale">
              <AlertTriangle size={13} aria-hidden />
              <span className="min-w-0 flex-1">Jarvis could not refresh this, so it is showing the copy it read before.</span>
              <button type="button" onClick={retry} className={HEADER_ACTION} disabled={isFetching}>
                <RefreshCw size={14} aria-hidden />Try again
              </button>
            </div>
          )}
          {visible.length === 0 ? (
            <EmptyState
              icon={<Lock size={18} aria-hidden />}
              title="Nothing shared yet"
              detail={`${firstName(name)} has not shared anything on their profile yet.`}
              testId="profile-nothing-shared"
            />
          ) : (
            <div className="grid min-w-0 gap-3" data-testid="profile-cards">
              {visible.map((card) => <ProfileAreaCard key={card.area} card={card} who={who} />)}
            </div>
          )}
          {!own && hidden.length > 0 && visible.length > 0 && (
            <p className="flex items-center gap-2 px-2 text-xs text-slate-500" data-testid="profile-private-areas">
              <Lock size={12} aria-hidden />
              {firstName(name)} keeps {hidden.map((c) => AREA_TITLES[c.area].toLowerCase()).join(', ')} private.
            </p>
          )}
          {own && <SharingPanel sharing={stats?.sharing} />}
        </>
      )}
    </div>
  );
}