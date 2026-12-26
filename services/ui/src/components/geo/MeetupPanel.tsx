/**
 * "Meet in the middle": pick the people who are meeting, see the household's
 * saved places or, when a kind is chosen, real places of that kind near the
 * middle ranked by how long the slowest person drives or walks there, and hand
 * the chosen place off to directions. The picked set and mode are the request;
 * results come from /api/geo/meetup through React Query so the sheet can close
 * and reopen without losing them. Coordinates are never printed as text, only
 * the place name and times.
 */
import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Car, Footprints, Navigation, X } from 'lucide-react';
import { api } from '../../services/api';
import type { MeetupPlace, NearbyKind } from '../../types/api';
import { formatRouteDuration } from '../../lib/routeFormat';
import { fuelPriceText, PLACE_KINDS, toggleKind } from '../../lib/nearbyPlacesLayer';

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
  const [kinds, setKinds] = useState<NearbyKind[]>([]);

  const sorted = useMemo(() => [...picked].sort(), [picked]);
  // Show "You" first, then the rest, while the query key stays sorted so the
  // cache does not depend on pick order.
  const display = useMemo(() => [...picked].sort((a, b) => (a === me ? -1 : b === me ? 1 : a.localeCompare(b))), [picked, me]);
  const peopleKey = sorted.join(',');
  const ready = sorted.length >= 2;

  const query = useQuery({
    queryKey: ['geo', 'meetup', sorted, mode, kinds],
    queryFn: ({ signal }) => api.getMeetup(peopleKey, mode, undefined, signal, kinds.length ? kinds : undefined),
    enabled: ready,
    staleTime: 60_000,
    retry: false,
  });

  // A different crowd, mode, or kind is a different answer; the old selection
  // means nothing there.
  useEffect(() => {
    onSelect(null);
    // onSelect is a stable state setter from Wander.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [peopleKey, mode, kinds.join(',')]);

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
        <h3 className="min-w-0 break-words [overflow-wrap:anywhere] text-sm font-semibold text-slate-200">Meet in the middle</h3>
        <button type="button" onClick={onClose} aria-label="Close" className="glass-button flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-slate-300">
          <X size={16} />
        </button>
      </div>

      <div className="mt-3 flex flex-wrap gap-2" aria-label="Who is meeting">
        {chip(me, 'You')}
        {members.map((m) => chip(m.username, firstName(m.name)))}
      </div>
      {atMax && <p className="mt-1 text-xs text-slate-500">Up to 6 people</p>}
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

      <div role="group" aria-label="Meet at" className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          data-testid="meetup-kind-saved"
          aria-pressed={kinds.length === 0}
          onClick={() => setKinds([])}
          className={`min-h-11 rounded-full px-3 text-sm font-medium ring-1 ${
            kinds.length === 0 ? 'bg-sky-400/15 text-sky-200 ring-sky-400/50' : 'text-slate-300 ring-white/10'
          }`}
        >
          Saved places
        </button>
        {PLACE_KINDS.map(({ kind, label, color }) => {
          const on = kinds.includes(kind);
          return (
            <button
              key={kind}
              type="button"
              data-testid={`meetup-kind-${kind}`}
              aria-pressed={on}
              onClick={() => setKinds((k) => toggleKind(k, kind))}
              className={`min-h-11 rounded-full px-3 text-sm font-medium ring-1 ${
                on ? 'bg-sky-400/15 text-sky-200 ring-sky-400/50' : 'text-slate-300 ring-white/10'
              }`}
            >
              {on && <span aria-hidden="true" className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ backgroundColor: color }} />}
              {label}
            </button>
          );
        })}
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
                <p key={`${s.user_id}-${i}`} className="text-xs text-slate-500">
                  {s.reason === 'stale'
                    ? `${nameOf(s.user_id)}'s location is too old to use`
                    : `${nameOf(s.user_id)} is not sharing location with you`}
                </p>
              ))}
              {query.data.places.length === 0 ? (
                <p className="text-sm text-slate-400">
                  {query.data.nearby_available === false
                    ? 'Place search is unavailable right now. Try Saved places.'
                    : kinds.length > 0
                      ? `No ${kinds.map((k) => PLACE_KINDS.find((p) => p.kind === k)?.label.toLowerCase() ?? k).join(' or ')} found between everyone.`
                      : 'None of your saved places work for everyone. Save a place on the map to use it here.'}
                </p>
              ) : (
                <>
                  <div className="mt-1 space-y-2">
                    {query.data.places.map((place, i) => {
                      const kindLabel = place.kind ? (PLACE_KINDS.find((k) => k.kind === place.kind)?.label ?? place.kind) : null;
                      const kindLine = kindLabel
                        ? [kindLabel, place.brand && place.brand !== place.name ? place.brand : null, place.address ?? null]
                            .filter((part): part is string => part != null)
                            .join(' - ')
                        : null;
                      return (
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
                              <span className="min-w-0 break-words [overflow-wrap:anywhere] text-sm font-semibold text-slate-100">
                                <span aria-hidden="true" className="mr-1.5 text-slate-500">{i + 1}.</span>
                                {place.name}
                              </span>
                              {i === 0 && <span className="shrink-0 rounded-full bg-emerald-400/15 px-2 py-0.5 text-xs font-bold uppercase tracking-wide text-emerald-300">Fairest</span>}
                            </span>
                            {kindLine && <span className="text-xs text-slate-400">{kindLine}</span>}
                            <span className="text-xs text-slate-300">Everyone there in about {formatRouteDuration(place.max_s)}</span>
                            <span className="text-xs text-slate-500">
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
                      );
                    })}
                  </div>
                  {fuelPriceText(query.data.fuel_prices) && (
                    <p data-testid="meetup-fuel-prices" className="mt-2 text-[11px] text-slate-400">
                      {fuelPriceText(query.data.fuel_prices)}
                    </p>
                  )}
                </>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
