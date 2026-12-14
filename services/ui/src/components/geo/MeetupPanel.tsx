/**
 * "Meet in the middle": pick the people who are meeting, see the household's
 * saved places ranked by how long the slowest person drives or walks there,
 * and hand the chosen place off to directions. The picked set and mode are
 * the request; results come from /api/geo/meetup through React Query so the
 * sheet can close and reopen without losing them. Coordinates are never
 * printed as text, only the place name and times.
 */
import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Car, Footprints, Navigation, X } from 'lucide-react';
import { api } from '../../services/api';
import type { MeetupPlace } from '../../types/api';
import { formatRouteDuration } from '../../lib/routeFormat';

export interface MeetupMember {
  /** Login name, as the meetup endpoint wants it. */
  username: string;
  /** Full name; only the first word is shown. */
  name: string;
}

const MAX_PEOPLE = 6;

/** First word of a full name, the way Wander addresses people. */
const firstName = (full: string) => full.trim().split(/\s+/)[0] || full;

export default function MeetupPanel({
  currentUsername,
  members,
  focusUsername,
  onClose,
  onDirections,
  onPlacesChange,
  selected,
  onSelect,
}: {
  /** The signed-in user; always the first chip and labelled "You". */
  currentUsername: string;
  /** Family members who share location right now, without the current user. */
  members: MeetupMember[];
  /** Person the meetup was opened from (the person card), if any. */
  focusUsername?: string | null;
  onClose: () => void;
  /** Hand the chosen place to directions; replaces the meetup sheet. */
  onDirections: (place: { name: string; lat: number; lon: number }) => void;
  /** Report the shown places up so the map can draw pins; null when none. */
  onPlacesChange?: (places: MeetupPlace[] | null) => void;
  /** Index of the selected result row, if any. */
  selected: number | null;
  onSelect: (index: number | null) => void;
}) {
  const me = currentUsername.toLowerCase();
  const [picked, setPicked] = useState<string[]>(() => {
    const initial = [me];
    const focus = focusUsername?.toLowerCase();
    if (focus && focus !== me && members.some((m) => m.username.toLowerCase() === focus)) {
      initial.push(focus);
    }
    return initial;
  });
  const [mode, setMode] = useState<'driving' | 'walking'>('driving');

  const sorted = useMemo(() => [...picked].sort(), [picked]);
  // Show "You" first, then the rest, while the query key stays sorted so the
  // cache does not depend on pick order.
  const display = useMemo(() => [...picked].sort((a, b) => (a === me ? -1 : b === me ? 1 : a.localeCompare(b))), [picked, me]);
  const peopleKey = sorted.join(',');
  const ready = sorted.length >= 2;

  const query = useQuery({
    queryKey: ['geo', 'meetup', sorted, mode],
    queryFn: () => api.getMeetup(peopleKey, mode),
    enabled: ready,
    staleTime: 60_000,
    retry: false,
  });

  // A different crowd or mode is a different answer; the old selection means
  // nothing there.
  useEffect(() => {
    onSelect(null);
    // onSelect is a stable state setter from Wander.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [peopleKey, mode]);

  const places = query.data?.places ?? null;
  useEffect(() => {
    onPlacesChange?.(places);
  }, [places, onPlacesChange]);
  useEffect(() => () => onPlacesChange?.(null), [onPlacesChange]);

  const toggle = (username: string) => {
    setPicked((prev) => {
      const key = username.toLowerCase();
      if (prev.includes(key)) return prev.filter((p) => p !== key);
      if (prev.length >= MAX_PEOPLE) return prev;
      return [...prev, key];
    });
  };

  const atMax = picked.length >= MAX_PEOPLE;
  const nameOf = (username: string) =>
    username.toLowerCase() === me ? 'You' : firstName(members.find((m) => m.username.toLowerCase() === username.toLowerCase())?.name ?? username);
  const status = (query.error as { response?: { status?: number } } | null)?.response?.status;

  const chip = (username: string, label: string) => {
    const key = username.toLowerCase();
    const on = picked.includes(key);
    const disabled = !on && atMax;
    return (
      <button
        key={key}
        type="button"
        data-testid={`meetup-chip-${key}`}
        aria-pressed={on}
        disabled={disabled}
        onClick={() => toggle(key)}
        className={`min-h-11 rounded-full px-3 text-sm font-medium ring-1 disabled:cursor-not-allowed disabled:opacity-40 ${
          on ? 'bg-sky-400/15 text-sky-200 ring-sky-400/50' : 'text-slate-300 ring-white/10'
        }`}
      >
        {label}
      </button>
    );
  };

  return (
    <section className="glass-panel rounded-2xl border border-white/5 p-4" data-testid="meetup-panel" aria-label="Meet in the middle">
      <div className="flex items-center justify-between gap-3">
        <h3 className="min-w-0 truncate text-sm font-semibold text-slate-200">Meet in the middle</h3>
        <button type="button" onClick={onClose} aria-label="Close" className="glass-button flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-slate-300">
          <X size={16} />
        </button>
      </div>

      <div className="mt-3 flex flex-wrap gap-2" aria-label="Who is meeting">
        {chip(me, 'You')}
        {members.map((m) => chip(m.username, firstName(m.name)))}
      </div>
      {atMax && <p className="mt-1 text-[11px] text-slate-500">Up to 6 people</p>}
      {!ready && <p className="mt-2 text-sm text-slate-400" role="status">Pick at least 2 people</p>}

      <div role="radiogroup" aria-label="Travel by" className="mt-3 grid grid-cols-2 gap-1 rounded-xl bg-white/5 p-1">
        {(['driving', 'walking'] as const).map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            onClick={() => setMode(m)}
            className={`flex min-h-11 items-center justify-center gap-1.5 rounded-lg text-sm font-medium ${
              mode === m ? 'bg-sky-400/15 text-sky-200 ring-1 ring-sky-400/50' : 'text-slate-400'
            }`}
          >
            {m === 'driving' ? <Car size={16} /> : <Footprints size={16} />}
            {m === 'driving' ? 'Drive' : 'Walk'}
          </button>
        ))}
      </div>

      {ready && (
        <div className="mt-3">
          {query.isPending && <p className="text-sm text-slate-400" role="status">Working out where to meet...</p>}
          {query.isError && (
            <div role="alert">
              <p className="text-sm text-slate-400">
                {status === 400 ? 'Not enough people have a recent location' : 'Could not work out meeting places right now'}
              </p>
              {status !== 400 && (
                <button type="button" onClick={() => query.refetch()} className="mt-2 min-h-11 rounded-xl bg-white/5 px-4 text-sm font-medium text-slate-200 ring-1 ring-white/10 hover:bg-white/10">
                  Retry
                </button>
              )}
            </div>
          )}
          {query.data && (
            <>
              {query.data.skipped.map((s, i) => (
                <p key={`${s.user_id}-${i}`} className="text-[11px] text-slate-500">
                  {s.reason === 'stale'
                    ? `${nameOf(s.user_id)}'s location is too old to use`
                    : `${nameOf(s.user_id)} is not sharing location with you`}
                </p>
              ))}
              {query.data.places.length === 0 ? (
                <p className="text-sm text-slate-400">None of your saved places work for everyone. Save a place on the map to use it here.</p>
              ) : (
                <div className="mt-1 space-y-2">
                  {query.data.places.map((place, i) => (
                    <div key={`${place.name}-${i}`}>
                      <button
                        type="button"
                        data-testid={`meetup-place-${i}`}
                        aria-pressed={selected === i}
                        onClick={() => onSelect(selected === i ? null : i)}
                        className={`flex w-full min-h-11 flex-col items-start gap-0.5 rounded-xl px-3 py-2 text-left ring-1 ${
                          selected === i ? 'bg-sky-400/15 ring-sky-400/50' : 'bg-white/5 ring-white/10 hover:bg-white/10'
                        }`}
                      >
                        <span className="flex w-full items-center justify-between gap-2">
                          <span className="min-w-0 truncate text-sm font-semibold text-slate-100">
                            <span aria-hidden="true" className="mr-1.5 text-slate-500">{i + 1}.</span>
                            {place.name}
                          </span>
                          {i === 0 && <span className="shrink-0 rounded-full bg-emerald-400/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-emerald-300">Fairest</span>}
                        </span>
                        <span className="text-xs text-slate-300">Everyone there in about {formatRouteDuration(place.max_s)}</span>
                        <span className="text-[11px] text-slate-500">
                          {display.map((p) => `${nameOf(p)} ${formatRouteDuration(place.per_person[p] ?? 0)}`).join(', ')}
                        </span>
                      </button>
                      {selected === i && (
                        <button
                          type="button"
                          data-testid="meetup-directions"
                          onClick={() => onDirections({ name: place.name, lat: place.lat, lon: place.lon })}
                          className="mt-1.5 flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl bg-purple-500/20 text-sm font-semibold text-purple-200 ring-1 ring-purple-400/30 hover:bg-purple-500/30"
                        >
                          <Navigation size={15} />
                          Directions
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
