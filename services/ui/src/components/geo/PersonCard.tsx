/**
 * The person card: what the phone's Wander sheet shows when a family member
 * is chosen (its fourth branch, beside directions and All Trips). One screen
 * for one person: where they are and when the app heard so, whether they are
 * on the way to a place, ways to act on that, "Tell me when" watches, and
 * where they have been today. Every request gets a quiet one-line loading or
 * error state, never a spinner wall, and a person's coordinates are never
 * printed as text.
 */
import { useMemo, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Battery, BatteryCharging, Check, MapPin, MessageCircle, Route, Users, X } from 'lucide-react';
import { api } from '../../services/api';
import type { PersonWatch } from '../../types/api';
import { personWatchesQueryKey, type ZonePlace } from '../../lib/wanderQueries';
import { errorText } from '../../lib/errorText';
import { arrivalTime, formatRouteDuration } from '../../lib/routeFormat';
import { memberPath } from '../../lib/memberPage';
import { localDay } from '../../lib/healthHub';
import { activityLabel, type FamilyMemberStatus } from '../../lib/familyCards';
import { relativeTime } from '../../lib/wanderTrips';
import UserAvatar from '../UserAvatar';

interface PersonCardProps {
  member: FamilyMemberStatus;
  /** Who the heading, the day and the watches are about (their username). */
  username: string;
  /** Their profile picture, when the directory has one (else an initial). */
  avatar?: string | null;
  /** The family's places, for the "isn't at ... by ..." form. */
  places: ZonePlace[];
  onClose: () => void;
  /** Open directions to them; offered only when their position is known. */
  onDirections?: () => void;
  /** Open "meet in the middle" with them; offered only when supplied. */
  onMeet?: () => void;
}

/** A quiet one-line request state: text, not a spinner wall. */
function QuietLine({ children, error }: { children: ReactNode; error?: boolean }) {
  return (
    <p role={error ? 'alert' : undefined} className={`text-xs ${error ? 'text-red-400' : 'text-slate-500'}`}>
      {children}
    </p>
  );
}

/** A 12-hour clock time ("4:30 PM") from a 24-hour "HH:MM" value. */
function twelveHour(hhmm: string): string {
  const [h, m] = hhmm.split(':').map(Number);
  const at = new Date();
  at.setHours(h, m, 0, 0);
  return at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/** A household clock time for a point in the day, from epoch seconds. */
const clock = (at: number) => new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

const HOME_ZONE = 'zone.home';
/** A newest stop whose last fix is this recent is where they still are. */
const STILL_THERE_S = 10 * 60;

export default function PersonCard({ member, username, avatar, places, onClose, onDirections, onMeet }: PersonCardProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const user = username.toLowerCase();

  // The chat list opens a direct conversation through Talk, then selects the
  // returned room. Reuse that route so this also starts a first conversation.
  const message = useMutation({
    mutationFn: async () => {
      const response = await api.openTalkConversation({ target_user: user });
      if (response.status !== 'SUCCESS') throw new Error(response.message || 'Could not open that conversation');
      const token = (response.detail as { conversation?: { token?: string } } | undefined)?.conversation?.token;
      if (!token) throw new Error('The conversation did not return a room to open');
      return token;
    },
    onSuccess: (token) => {
      void queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
      navigate(`/family?chat=${encodeURIComponent(token)}`);
    },
  });

  // Where they are headed: polled every minute while the card is open (the
  // server caches the decision for a minute), sharing the member row's cache
  // so opening the card reuses what it already fetched.
  const heading = useQuery({
    queryKey: ['heading', username],
    queryFn: () => api.getHeading(username),
    retry: false,
    refetchInterval: 60_000,
  });
  const headingTarget = heading.data?.heading_to;
  // "Arrives about 5:42" from the fetch time plus the ETA: computed from the
  // query's own timestamp, not a clock read during render.
  const headingArrival = useMemo(
    () =>
      heading.data?.heading_to && typeof heading.data.eta_s === 'number'
        ? arrivalTime(heading.data.eta_s, heading.dataUpdatedAt)
        : null,
    [heading.data, heading.dataUpdatedAt],
  );

  // Their day: shared with the whole-day view's key, so "Whole day" opens on
  // what is already on screen.
  const today = useMemo(() => localDay(), []);
  const day = useQuery({
    queryKey: ['person-day', username, today],
    queryFn: () => api.getPersonDay(username, today),
    staleTime: 60_000,
  });

  // The viewer's waiting watches, keyed the same way everywhere they are read.
  const watches = useQuery({
    queryKey: personWatchesQueryKey(),
    queryFn: () => api.getPersonWatches(),
  });
  const addWatch = useMutation({
    mutationFn: (payload: Parameters<typeof api.addPersonWatch>[0]) => api.addPersonWatch(payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: personWatchesQueryKey() }),
  });
  const removeWatch = useMutation({
    mutationFn: (id: string) => api.removePersonWatch(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: personWatchesQueryKey() }),
  });
  const watchPending = addWatch.isPending || removeWatch.isPending;
  const watchError =
    addWatch.isError || removeWatch.isError
      ? errorText(addWatch.error ?? removeWatch.error, 'Could not save that watch')
      : null;

  // This person's waiting watches (fired ones are gone from the list).
  const mine = useMemo(
    () => (watches.data?.watches ?? []).filter((w) => w.person === user),
    [watches.data, user],
  );
  const arriveWatch = mine.find((w) => w.on === 'arrive' && w.zone === HOME_ZONE);
  // "Leaves" only makes sense when they are somewhere the family knows.
  const leavePlace = places.find((p) => p.name.toLowerCase() === member.zone.toLowerCase());
  const leaveWatch = leavePlace ? mine.find((w) => w.on === 'leave' && w.zone === leavePlace.id) : undefined;
  const notThereWatch = mine.find((w) => w.on === 'not_there_by');

  // The "isn't at ... by ..." form: a place and a time of day.
  const [formOpen, setFormOpen] = useState(false);
  const [formZone, setFormZone] = useState('');
  const [formBy, setFormBy] = useState('');

  const toggleWatch = (watch: PersonWatch | undefined, payload: Parameters<typeof api.addPersonWatch>[0]) => {
    if (watch) removeWatch.mutate(watch.id);
    else addWatch.mutate(payload);
  };

  // Today's stops, newest first, at most six rows: one row per arrival and
  // one per departure ("5:30 Left Riverside Park").
  // The newest stop's end is only their latest fix while they are still there,
  // so it counts as "Left" once the day was fetched well after it.
  const todayRows = useMemo(() => {
    const rows: Array<{ at: number; text: string }> = [];
    const stops = day.data?.stops ?? [];
    const newest = stops.reduce((max, s) => Math.max(max, s.since), 0);
    const fetchedAt = day.dataUpdatedAt / 1000;
    for (const stop of stops) {
      const place = stop.place || 'somewhere';
      const stillThere = stop.since === newest && fetchedAt - stop.until < STILL_THERE_S;
      if (stop.until > stop.since && !stillThere) rows.push({ at: stop.until, text: `Left ${place}` });
      rows.push({ at: stop.since, text: `Arrived at ${place}` });
    }
    return rows.sort((a, b) => b.at - a.at).slice(0, 6);
  }, [day.data, day.dataUpdatedAt]);

  const chip = (testId: string, label: string, waiting: boolean, onTap: () => void) => (
    <button
      type="button"
      data-testid={testId}
      aria-pressed={waiting}
      disabled={watchPending}
      onClick={onTap}
      className={`flex min-h-11 items-center gap-1.5 rounded-full border px-3 text-xs transition-colors ${
        waiting
          ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200'
          : 'border-white/10 bg-white/5 text-slate-300 hover:border-purple-500/30'
      }`}
    >
      {waiting && <Check size={13} className="shrink-0" />}
      {label}
    </button>
  );

  return (
    <div data-testid="person-card" className="space-y-3">
      {/* Header: who, how fresh the app's picture of them is, what they are
          doing, and their phone's battery when it is reported. */}
      <div className="flex items-start gap-2.5">
        <UserAvatar username={username} avatar={avatar} name={member.name} size={40} className="shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <h3 data-testid="person-card-name" className="min-w-0 break-words [overflow-wrap:anywhere] text-xs font-bold text-slate-100">
              {member.name}
            </h3>
            <button
              type="button"
              data-testid="person-card-close"
              aria-label="Close"
              onClick={onClose}
              className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10"
            >
              <X size={18} />
            </button>
          </div>
          <p data-testid="person-card-status" className="flex min-w-0 items-center gap-1.5 text-xs text-slate-400">
            <MapPin size={11} className="shrink-0 text-purple-400" />
            <span className="min-w-0 break-words [overflow-wrap:anywhere]">
              {member.lastUpdated ? `Updated ${relativeTime(member.lastUpdated)}` : 'Not reporting'}
              {activityLabel(member) ? ` | ${activityLabel(member)}` : ''}
            </span>
            {member.battery != null && (
              <span className="flex shrink-0 items-center gap-0.5">
                {member.charging ? <BatteryCharging size={11} className="text-emerald-400" /> : <Battery size={11} />}
                {member.battery}%
              </span>
            )}
          </p>
        </div>
      </div>

      {/* On the way: nothing when they are not heading to a family place. */}
      {heading.isPending && <QuietLine>Checking where they are headed...</QuietLine>}
      {heading.isError && (
        <QuietLine error>Could not load where they are headed: {errorText(heading.error, 'try again later')}</QuietLine>
      )}
      {headingTarget && typeof heading.data?.eta_s === 'number' && headingArrival && (
        <div
          data-testid="person-heading"
          className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-emerald-300">
            Heading {headingTarget.name.trim().toLowerCase() === 'home' ? 'home' : `to ${headingTarget.name}`}
          </p>
          <p className="text-base font-bold text-emerald-200">Arrives about {headingArrival}</p>
          <p className="text-xs text-emerald-300">{formatRouteDuration(heading.data.eta_s)} left</p>
        </div>
      )}

      {/* Actions use the same direct-chat route as the chat list. */}
      <div className="flex items-center gap-2">
        {onDirections && (
          <button
            type="button"
            data-testid="person-card-directions"
            onClick={onDirections}
            className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-purple-500/20 text-sm font-semibold text-purple-200 ring-1 ring-purple-400/30 hover:bg-purple-500/30"
          >
            <Route size={15} />
            Directions
          </button>
        )}
        {onMeet && (
          <button
            type="button"
            data-testid="person-card-meet"
            onClick={onMeet}
            className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-sky-500/20 text-sm font-semibold text-sky-200 ring-1 ring-sky-400/30 hover:bg-sky-500/30"
          >
            <Users size={15} />
            Meet
          </button>
        )}
        <button
          type="button"
          data-testid="person-card-message"
          disabled={message.isPending}
          onClick={() => message.mutate()}
          className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-white/5 text-sm font-semibold text-slate-200 ring-1 ring-white/10 hover:bg-white/10 disabled:opacity-50"
        >
          <MessageCircle size={15} />
          Message
        </button>
      </div>
      {message.isPending && <QuietLine>Opening their chat...</QuietLine>}
      {message.isError && <QuietLine error>{errorText(message.error, 'Could not open that conversation')}</QuietLine>}

      {/* Tell me when: the viewer's one-shot watches on this person. */}
      <section data-testid="person-watches" className="space-y-2">
        <h4 className="text-xs font-bold uppercase tracking-wide text-slate-400">Tell me when {member.name}</h4>
        {watches.isPending && <QuietLine>Loading your watches...</QuietLine>}
        {watches.isError && (
          <QuietLine error>Could not load your watches: {errorText(watches.error, 'try again later')}</QuietLine>
        )}
        {watchError && <QuietLine error>{watchError}</QuietLine>}
        <div className="flex flex-wrap gap-2">
          {chip('watch-chip-gets-home', 'Gets home', Boolean(arriveWatch), () =>
            toggleWatch(arriveWatch, { person: user, zone: HOME_ZONE, on: 'arrive' }),
          )}
          {leavePlace &&
            chip('watch-chip-leaves', `Leaves ${leavePlace.name}`, Boolean(leaveWatch), () =>
              toggleWatch(leaveWatch, { person: user, zone: leavePlace.id, on: 'leave' }),
            )}
          {notThereWatch
            ? chip(
                'watch-chip-not-there',
                notThereWatch.by ? `Isn't at ${notThereWatch.zone_name} by ${twelveHour(notThereWatch.by)}` : `Isn't at ${notThereWatch.zone_name}`,
                true,
                () => removeWatch.mutate(notThereWatch.id),
              )
            : chip("watch-chip-not-there", "Isn't at ... by ...", false, () => setFormOpen(true))}
        </div>
        {formOpen && (
          <form
            data-testid="watch-form"
            className="flex flex-wrap items-end gap-2 rounded-xl border border-white/10 bg-white/5 p-2"
            onSubmit={(e) => {
              e.preventDefault();
              addWatch.mutate(
                { person: user, zone: formZone, on: 'not_there_by', by: formBy },
                { onSuccess: () => setFormOpen(false) },
              );
            }}
          >
            <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-slate-400">
              Place
              <select
                data-testid="watch-form-place"
                value={formZone}
                onChange={(e) => setFormZone(e.target.value)}
                className="min-h-11 rounded-lg border border-white/10 bg-slate-900 px-2 text-base text-slate-100"
              >
                <option value="">Choose a place</option>
                {places.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">
              By
              <input
                type="time"
                data-testid="watch-form-time"
                value={formBy}
                onChange={(e) => setFormBy(e.target.value)}
                required
                className="min-h-11 rounded-lg border border-white/10 bg-slate-900 px-2 text-base text-slate-100"
              />
            </label>
            <div className="flex items-center gap-1.5">
              <button
                type="submit"
                disabled={!formZone || !formBy || watchPending}
                className="min-h-11 rounded-lg bg-purple-500/20 px-3 text-xs font-semibold text-purple-200 ring-1 ring-purple-400/30 hover:bg-purple-500/30 disabled:opacity-40"
              >
                Set watch
              </button>
              <button
                type="button"
                onClick={() => setFormOpen(false)}
                className="min-h-11 rounded-lg px-3 text-xs text-slate-400 hover:bg-white/10"
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </section>

      {/* Today: where they have been, newest first. */}
      <section data-testid="person-today" className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-xs font-bold uppercase tracking-wide text-slate-400">Today</h4>
          <Link
            to={memberPath(username, 'location')}
            data-testid="person-today-whole-day"
            className="text-xs text-purple-300 underline-offset-2 hover:underline"
          >
            Whole day
          </Link>
        </div>
        {day.isPending && <QuietLine>Loading their day...</QuietLine>}
        {day.isError && <QuietLine error>Could not load their day: {errorText(day.error, 'try again later')}</QuietLine>}
        {day.data && todayRows.length === 0 && <QuietLine>No stops recorded today yet.</QuietLine>}
        <ul className="space-y-1">
          {todayRows.map((row) => (
            <li key={`${row.at}-${row.text}`} data-testid="person-today-row" className="flex items-baseline gap-2 text-[13px] text-slate-300">
              <span className="w-14 shrink-0 text-right text-slate-500">{clock(row.at)}</span>
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">{row.text}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
