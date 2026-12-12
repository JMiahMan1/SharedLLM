import { Car, Footprints, Navigation, X } from 'lucide-react';
import { useDirections, type RouteEnd, type TravelMode } from '../../hooks/useDirections';
import type { DirectionsResponse } from '../../types/api';
import { arrivalTime, formatRouteDistance, formatRouteDuration } from '../../lib/routeFormat';

/** The phone's maps app, for turn-by-turn while actually driving. */
function mapsAppUrl(to: RouteEnd, mode: TravelMode): string {
  const travelmode = mode === 'walking' ? 'walking' : 'driving';
  return `https://www.google.com/maps/dir/?api=1&destination=${to.lat.toFixed(6)},${to.lon.toFixed(6)}&travelmode=${travelmode}`;
}

const PROBLEMS: Record<NonNullable<DirectionsResponse['problem']>, string> = {
  outside_map: "That's outside the area our map covers, so there's no route here. The maps app can still route it.",
  no_route: 'No road or path connects these two places.',
  unavailable: 'Directions are unavailable right now.',
};

/**
 * Directions on Wander: the route's time and distance, the alternatives, and
 * each turn. The line itself is drawn on the map above (LiveFamilyMap's
 * `route`); this panel owns the request so both read the same answer.
 */
export default function DirectionsPanel({
  from,
  locating = false,
  to,
  mode,
  selected,
  onModeChange,
  onSelect,
  onClose,
}: {
  /** Where you are; null while it is not known. */
  from: RouteEnd | null;
  /** Still asking the browser where you are. */
  locating?: boolean;
  to: RouteEnd;
  mode: TravelMode;
  selected: number;
  onModeChange: (mode: TravelMode) => void;
  onSelect: (index: number) => void;
  onClose: () => void;
}) {
  const query = useDirections(from, to, mode);
  const routes = query.data?.routes ?? [];
  const route = routes[Math.min(selected, routes.length - 1)];
  // Read when the answer arrived, not during render.
  const answeredAt = query.dataUpdatedAt;

  let status: string | null = null;
  if (!from) status = locating ? 'Finding where you are...' : 'Your position is not known. Turn on location sharing in the app, or allow this browser to use your location.';
  else if (query.isPending) status = 'Finding a route...';
  else if (query.isError) status = PROBLEMS.unavailable;
  else if (query.data?.problem) status = PROBLEMS[query.data.problem];

  return (
    <section className="glass-panel rounded-2xl border border-white/5 p-4" aria-label={`Directions to ${to.name}`} data-testid="directions-panel">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] uppercase tracking-wider text-slate-500">Directions</p>
          <h3 className="truncate font-semibold text-slate-100">To {to.name}</h3>
          {route && (
            <p className="mt-0.5 text-sm text-slate-300" data-testid="directions-summary">
              <span className="font-semibold text-sky-300">{formatRouteDuration(route.duration_s)}</span>
              {' | '}
              {formatRouteDistance(route.distance_m)}
              {answeredAt ? ` | arrive about ${arrivalTime(route.duration_s, answeredAt)}` : ''}
            </p>
          )}
        </div>
        <button type="button" onClick={onClose} aria-label="Close directions" className="glass-button flex min-h-11 min-w-11 items-center justify-center rounded-xl text-slate-300">
          <X size={16} />
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <div role="radiogroup" aria-label="Travel by" className="flex gap-1">
          {(['driving', 'walking'] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="radio"
              aria-checked={mode === m}
              onClick={() => onModeChange(m)}
              className={`glass-button flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-xs ${
                mode === m ? 'ring-1 ring-sky-400/60 text-sky-200' : 'text-slate-400'
              }`}
            >
              {m === 'driving' ? <Car size={14} /> : <Footprints size={14} />}
              {m === 'driving' ? 'Drive' : 'Walk'}
            </button>
          ))}
        </div>
        <a
          href={mapsAppUrl(to, mode)}
          target="_blank"
          rel="noopener noreferrer"
          className="glass-button ml-auto flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-xs font-semibold text-sky-200"
        >
          <Navigation size={13} /> Open in maps app
        </a>
      </div>

      {status && (
        <p className="mt-3 text-sm text-slate-400" role="status" data-testid="directions-status">
          {status}
        </p>
      )}

      {routes.length > 1 && (
        <div className="mt-3 flex flex-wrap gap-2" role="radiogroup" aria-label="Routes">
          {routes.map((r, i) => (
            <button
              key={i}
              type="button"
              role="radio"
              aria-checked={i === selected}
              onClick={() => onSelect(i)}
              className={`glass-button min-h-11 rounded-xl px-3 py-1.5 text-left text-xs ${
                i === selected ? 'ring-1 ring-sky-400/60 text-slate-100' : 'text-slate-400'
              }`}
            >
              <span className="block font-semibold">{formatRouteDuration(r.duration_s)}</span>
              <span className="block max-w-[14rem] truncate">{r.summary ? `via ${r.summary}` : formatRouteDistance(r.distance_m)}</span>
            </button>
          ))}
        </div>
      )}

      {route && route.steps.length > 0 && (
        <ol className="mt-3 max-h-72 divide-y divide-white/5 overflow-y-auto pr-1" data-testid="directions-steps">
          {route.steps.map((step, i) => (
            <li key={i} className="flex items-baseline justify-between gap-3 py-2 text-sm">
              <span className="text-slate-200">{step.text}</span>
              {step.distance_m > 0 && i < route.steps.length - 1 && (
                <span className="shrink-0 text-xs text-slate-500">{formatRouteDistance(step.distance_m)}</span>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
