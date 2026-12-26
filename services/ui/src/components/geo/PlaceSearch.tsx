import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { MapPin, Search, Star, X } from 'lucide-react';
import { api } from '../../services/api';
import type { PlaceSearchResult } from '../../types/api';

/** One of the family's own places, matched on the device as you type. */
export interface LocalSearchPlace {
  id: string;
  name: string;
  lat: number;
  lon: number;
}

/** A pick: a search result, or one of the family's places (`local`). */
export type PlaceSearchPick = PlaceSearchResult & { local?: boolean };

interface Props {
  onPick: (pick: PlaceSearchPick) => void;
  /** The family's places (zones and saved places), matched by name first. */
  localPlaces?: LocalSearchPlace[];
  /** Where to prefer results near, read when the search is sent (the map's centre). */
  getNear?: () => { lat: number; lon: number } | null;
  placeholder?: string;
  className?: string;
  /** Accessible name of the input. */
  label?: string;
}

/** The server matches whole words, so it is asked once typing pauses. */
const DEBOUNCE_MS = 400;
const MIN_SERVER_CHARS = 3;
const MAX_LOCAL = 4;

/**
 * Search box for addresses, businesses and places.
 *
 * The family's own places match as you type, on the device. Everything else
 * comes from the household's address search (GET /api/geo/search), which
 * matches whole words ("Phoenix", not "Phoen"), so it is asked when typing
 * pauses or on Enter. Nothing typed here goes to an outside service.
 */
export default function PlaceSearch({
  onPick,
  localPlaces = [],
  getNear,
  placeholder = 'Search an address or place',
  className = '',
  label = 'Search places',
}: Props) {
  const [text, setText] = useState('');
  const [sent, setSent] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const rootRef = useRef<HTMLDivElement | null>(null);
  /** Where the sent search prefers results near, read when it was sent. */
  const [near, setNear] = useState<{ lat: number; lon: number } | null>(null);

  const query = text.trim();

  // Send what was typed once typing pauses.
  // (A shorter query just leaves the last one unused: results show only while
  // they match what is typed.)
  useEffect(() => {
    if (query.length < MIN_SERVER_CHARS) return;
    const timer = window.setTimeout(() => {
      setNear(getNear?.() ?? null);
      setSent(query);
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [query, getNear]);

  // Rounded like the server's cache, so panning a little does not search again.
  const nearKey = near ? `${near.lat.toFixed(1)},${near.lon.toFixed(1)}` : '-';
  const remote = useQuery({
    queryKey: ['place-search', sent.toLowerCase(), nearKey],
    queryFn: ({ signal }) => api.searchPlaces(sent, near, signal),
    enabled: sent.length >= MIN_SERVER_CHARS,
    staleTime: 5 * 60_000,
    retry: false,
  });

  const localMatches = useMemo<PlaceSearchPick[]>(() => {
    const q = query.toLowerCase();
    if (q.length < 1) return [];
    return localPlaces
      .filter((p) => p.name.toLowerCase().includes(q))
      .sort((a, b) => Number(!a.name.toLowerCase().startsWith(q)) - Number(!b.name.toLowerCase().startsWith(q)))
      .slice(0, MAX_LOCAL)
      .map((p) => ({ name: p.name, address: 'Your place', lat: p.lat, lon: p.lon, kind: 'saved', bbox: null, local: true }));
  }, [query, localPlaces]);

  const remoteMatches: PlaceSearchPick[] = sent === query ? remote.data?.results ?? [] : [];
  const options = [...localMatches, ...remoteMatches];
  const waiting = query.length >= MIN_SERVER_CHARS && (sent !== query || remote.isFetching);
  const unavailable = sent === query && (remote.isError || remote.data?.available === false);

  // Close when focus or a tap goes elsewhere.
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, []);

  const pick = (option: PlaceSearchPick) => {
    setText(option.name);
    setOpen(false);
    setActive(-1);
    onPick(option);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setActive((i) => Math.min(options.length - 1, i + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((i) => Math.max(-1, i - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (active >= 0 && options[active]) {
        pick(options[active]);
      } else if (query.length >= MIN_SERVER_CHARS) {
        setNear(getNear?.() ?? null);
        setSent(query);
        setOpen(true);
      }
    } else if (e.key === 'Escape') {
      if (open) setOpen(false);
      else setText('');
    }
  };

  const showList = open && query.length >= 1;
  let status = '';
  if (showList && options.length === 0) {
    if (unavailable) status = 'Search is unavailable right now.';
    else if (waiting) status = query.length < MIN_SERVER_CHARS ? '' : 'Searching...';
    else if (query.length >= MIN_SERVER_CHARS) status = 'No matches. Try a whole word, a street address or a town.';
  }

  return (
    <div ref={rootRef} className={`relative ${className}`} data-testid="place-search">
      <div className="glass-panel flex min-h-11 items-center gap-2 rounded-xl border border-white/10 px-3">
        <Search size={15} className="shrink-0 text-slate-400" aria-hidden="true" />
        <input
          type="search"
          role="combobox"
          aria-label={label}
          aria-expanded={showList && (options.length > 0 || Boolean(status))}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
          value={text}
          placeholder={placeholder}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKeyDown}
          className="min-w-[14em] flex-1 bg-transparent py-2 text-base text-slate-100 placeholder:text-slate-500 focus:outline-none [&::-webkit-search-cancel-button]:hidden"
        />
        {text && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setText('');
              setActive(-1);
            }}
            className="-mr-2 flex min-h-11 min-w-11 items-center justify-center text-slate-400 hover:text-slate-200"
          >
            <X size={15} />
          </button>
        )}
      </div>
      {showList && (options.length > 0 || status) && (
        <ul
          id={listId}
          role="listbox"
          aria-label="Search results"
          className="glass-panel absolute left-0 right-0 z-20 mt-1 max-h-72 overflow-y-auto rounded-xl border border-white/10 bg-slate-900/95 py-1 shadow-xl"
        >
          {options.map((option, i) => (
            <li
              key={`${option.local ? 'l' : 'r'}:${option.name}:${option.lat}:${option.lon}`}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              onPointerDown={(e) => e.preventDefault()}
              onClick={() => pick(option)}
              className={`flex min-h-11 cursor-pointer items-center gap-2 px-3 py-1.5 text-sm ${
                i === active ? 'bg-white/10' : 'hover:bg-white/5'
              }`}
            >
              {option.local ? (
                <Star size={14} className="shrink-0 text-amber-300" aria-hidden="true" />
              ) : (
                <MapPin size={14} className="shrink-0 text-purple-300" aria-hidden="true" />
              )}
              <span className="min-w-0">
                <span className="block break-words [overflow-wrap:anywhere] text-slate-100">{option.name}</span>
                {option.address && <span className="block break-words [overflow-wrap:anywhere] text-xs text-slate-400">{option.address}</span>}
              </span>
            </li>
          ))}
          {status && (
            <li role="presentation" className="px-3 py-2 text-xs text-slate-400" data-testid="place-search-status">
              {status}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
