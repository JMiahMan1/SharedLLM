import { useState } from 'react';
import { Car, ChevronDown, ChevronUp, Footprints, Navigation, X } from 'lucide-react';
import { useDirections, type RouteEnd, type TravelMode } from '../../hooks/useDirections';
import type { DirectionsResponse, DirectionsRoute, LaneStep } from '../../types/api';
import { arrivalTime, formatRouteDistance, formatRouteDuration, routeLabel, tradeoff } from '../../lib/routeFormat';

/** External hand-off stays available when another maps app is preferred. */
function mapsAppUrl(to: RouteEnd, mode: TravelMode): string {
  const travelmode = mode === 'walking' ? 'walking' : 'driving';
  return `https://www.google.com/maps/dir/?api=1&destination=${to.lat.toFixed(6)},${to.lon.toFixed(6)}&travelmode=${travelmode}`;
}

const PROBLEMS: Record<NonNullable<DirectionsResponse['problem']>, string> = {
  outside_map: "That's outside the area our map covers, so there's no route here. The maps app can still route it.",
  no_route: 'No road or path connects these two places.',
  unavailable: 'Directions are unavailable right now.',
};

/** A straight arrow, turned to match the manoeuvre; a u-turn gets its own bend. */
const ARROW_PATH = 'M6 10.5V2.5M3 5.5 6 2.5l3 3';
const UTURN_PATH = 'M3.5 10.5V6a2.5 2.5 0 0 1 5 0v2.5M7 7l1.5 1.5L10 7';

/** How a lane's arrow points, from the manoeuvre OSRM named for it. */
function laneArrow(indications: string[]): { path: string; rotate: number } {
  const first = indications[0] ?? 'straight';
  if (first.includes('uturn')) return { path: UTURN_PATH, rotate: 0 };
  const side = first.includes('left') ? -1 : first.includes('right') ? 1 : 0;
  return { path: ARROW_PATH, rotate: side * (first.includes('slight') ? 45 : 90) };
}

/** "Use the 2 left lanes": what a step's lane boxes read out as. */
function laneAriaLabel(lanes: LaneStep[]): string {
  const usable = lanes.filter((lane) => lane.valid);
  const direction = (usable[0] ?? lanes[0])?.indications[0] ?? 'straight';
  const count = usable.length || lanes.length;
  const word = direction === 'uturn' ? 'u-turn' : direction;
  return `Use ${count === 1 ? 'the' : `the ${count}`} ${word} lane${count === 1 ? '' : 's'}`;
}

/** One lane box: the manoeuvre's arrow, solid when that is the lane to use. */
function LaneBox({ lane }: { lane: LaneStep }) {
  const arrow = laneArrow(lane.indications);
  return (
    <span
      aria-hidden="true"
      className={`inline-flex h-6 w-6 items-center justify-center rounded border ${
        lane.valid ? 'border-sky-300/70 bg-sky-400/10 text-sky-200' : 'border-white/10 text-slate-500 opacity-50'
      }`}
    >
      <svg width="12" height="12" viewBox="0 0 12 12" style={arrow.rotate ? { transform: `rotate(${arrow.rotate}deg)` } : undefined}>
        <path d={arrow.path} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </span>
  );
}

/**
 * Directions on Wander: the arrival time up top, the route choices with what
 * each trades, and the turns behind a Steps button. The line itself is drawn
 * on the map above (LiveFamilyMap's `routes`); this panel owns the request so
 * both read the same answer.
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
  onStart,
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
  /** Supplied only for a phone route from the device's own position. */
  onStart?: (route: DirectionsRoute) => void;
}) {
  const query = useDirections(from, to, mode);
  const routes = query.data?.routes ?? [];
  const route = routes[Math.min(selected, routes.length - 1)];
  const fastest = routes[0];
  // Read when the answer arrived, not during render.
  const answeredAt = query.dataUpdatedAt;
  // The turns are detail; keep them out of the sheet until asked for.
  const [stepsOpen, setStepsOpen] = useState(false);

  let status: string | null = null;
  if (!from) status = locating ? 'Finding where you are...' : 'Your position is not known. Turn on location sharing in the app, or allow this browser to use your location.';
  else if (query.isPending) status = 'Finding a route...';
  else if (query.isError) status = PROBLEMS.unavailable;
  else if (query.data?.problem) status = PROBLEMS[query.data.problem];

  return (
    <section className="glass-panel rounded-2xl border border-white/5 p-4" aria-label={`Directions to ${to.name}`} data-testid="directions-panel">
      <div className="flex items-center justify-between gap-3">
        <h3 className="min-w-0 truncate text-sm font-semibold text-slate-200">To {to.name}</h3>
        <button type="button" onClick={onClose} aria-label="Close directions" className="glass-button flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-slate-300">
          <X size={16} />
        </button>
      </div>

      {route && (
        <>
          {/* The arrival is what a family plans around; time and distance sit beside it. */}
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            {answeredAt ? (
              <span className="text-3xl font-semibold tracking-tight text-slate-50" data-testid="directions-arrive">
                Arrive {arrivalTime(route.duration_s, answeredAt)}
              </span>
            ) : null}
            <span className="text-sm text-slate-400" data-testid="directions-summary">
              {formatRouteDuration(route.duration_s)} &middot; {formatRouteDistance(route.distance_m)}
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">Usual speeds, without live traffic</p>
        </>
      )}

      {/* Drive and Walk split the row evenly, like a phone's own picker. */}
      <div role="radiogroup" aria-label="Travel by" className="mt-3 grid grid-cols-2 gap-1 rounded-xl bg-white/5 p-1">
        {(['driving', 'walking'] as const).map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            onClick={() => onModeChange(m)}
            className={`flex min-h-11 items-center justify-center gap-1.5 rounded-lg text-sm font-medium ${
              mode === m ? 'bg-sky-400/15 text-sky-200 ring-1 ring-sky-400/50' : 'text-slate-400'
            }`}
          >
            {m === 'driving' ? <Car size={16} /> : <Footprints size={16} />}
            {m === 'driving' ? 'Drive' : 'Walk'}
          </button>
        ))}
      </div>

      {status && (
        <p className="mt-3 text-sm text-slate-400" role="status" data-testid="directions-status">
          {status}
        </p>
      )}

      {route && onStart && (
        <button
          type="button"
          onClick={() => onStart(route)}
          className="mt-3 flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-sky-400 px-4 text-sm font-semibold text-slate-950 hover:bg-sky-300"
        >
          <Navigation size={17} aria-hidden="true" /> Start
        </button>
      )}

      {routes.length > 0 && (
        <div className="mt-3 space-y-2" role="radiogroup" aria-label="Routes">
          {routes.map((r, i) => {
            const label = routeLabel(r.label);
            const note = fastest ? tradeoff(r, fastest) : '';
            return (
              <button
                key={i}
                type="button"
                role="radio"
                aria-checked={i === selected}
                onClick={() => onSelect(i)}
                className={`flex w-full items-center gap-3 rounded-xl p-3 text-left ${
                  i === selected ? 'border-2 border-sky-400/80 bg-sky-400/5' : 'border-2 border-white/10'
                }`}
              >
                <span className="shrink-0 text-lg font-semibold text-slate-100">{formatRouteDuration(r.duration_s)}</span>
                <span className="min-w-0 flex-1">
                  {/* Wrap, never truncate: a road name cut mid-word reads as broken. */}
                  <span className="block text-xs font-medium text-slate-300 line-clamp-2">
                    {label}
                    {label && r.summary && <> &middot; </>}
                    {r.summary ? `via ${r.summary}` : label ? '' : formatRouteDistance(r.distance_m)}
                  </span>
                  {note && <span className="mt-0.5 block text-xs text-slate-500">{note}</span>}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {route && route.steps.length > 0 && (
        <div className="mt-3">
          <button
            type="button"
            onClick={() => setStepsOpen((open) => !open)}
            aria-expanded={stepsOpen}
            className="glass-button flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl text-xs font-semibold text-sky-200"
          >
            {stepsOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />} Steps
          </button>
          {stepsOpen && (
            <ol className="mt-1 max-h-72 divide-y divide-white/5 overflow-y-auto pr-1" data-testid="directions-steps">
              {route.steps.map((step, i) => (
                <li key={i} className="flex items-baseline justify-between gap-3 py-2 text-sm">
                  <span className="min-w-0">
                    <span className="text-slate-200">{step.text}</span>
                    {step.lanes && step.lanes.length > 0 && (
                      <span className="mt-1 flex flex-wrap gap-1" role="img" aria-label={laneAriaLabel(step.lanes)}>
                        {step.lanes.map((lane, j) => (
                          <LaneBox key={j} lane={lane} />
                        ))}
                      </span>
                    )}
                  </span>
                  {step.distance_m > 0 && i < route.steps.length - 1 && (
                    <span className="shrink-0 text-xs text-slate-500">{formatRouteDistance(step.distance_m)}</span>
                  )}
                </li>
              ))}
            </ol>
          )}
        </div>
      )}

      <a
        href={mapsAppUrl(to, mode)}
        target="_blank"
        rel="noopener noreferrer"
        className="mt-3 flex min-h-11 items-center justify-center gap-1.5 rounded-xl text-xs text-slate-400 hover:text-slate-200 hover:underline"
      >
        <Navigation size={13} /> Open in another maps app
      </a>
    </section>
  );
}
