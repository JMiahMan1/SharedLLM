import type { LaneStep, RouteStep } from '../../types/api';
import { formatRouteDistance } from '../../lib/routeFormat';
import { laneAriaLabel } from '../../lib/laneSteps';

const ARROW_PATH = 'M6 10.5V2.5M3 5.5 6 2.5l3 3';
const UTURN_PATH = 'M3.5 10.5V6a2.5 2.5 0 0 1 5 0v2.5M7 7l1.5 1.5L10 7';

/** How a lane's arrow points, from the manoeuvre OSRM named for it. */
function laneArrow(indications: string[]): { path: string; rotate: number } {
  const first = indications[0] ?? 'straight';
  if (first.includes('uturn')) return { path: UTURN_PATH, rotate: 0 };
  const side = first.includes('left') ? -1 : first.includes('right') ? 1 : 0;
  return { path: ARROW_PATH, rotate: side * (first.includes('slight') ? 45 : 90) };
}

/** One lane box: the manoeuvre's arrow, solid when that is the lane to use. */
export function LaneBox({ lane }: { lane: LaneStep }) {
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

/** The same step row serves route planning and the remaining-turns list. */
export default function DirectionStepRow({ step, showDistance }: { step: RouteStep; showDistance: boolean }) {
  return (
    <li className="flex items-baseline justify-between gap-3 py-2 text-sm">
      <span className="min-w-0">
        <span className="text-slate-200">{step.text}</span>
        {step.lanes && step.lanes.length > 0 && (
          <span className="mt-1 flex flex-wrap gap-1" role="img" aria-label={laneAriaLabel(step.lanes)}>
            {step.lanes.map((lane, index) => (
              <LaneBox key={index} lane={lane} />
            ))}
          </span>
        )}
      </span>
      {showDistance && step.distance_m > 0 && (
        <span className="shrink-0 text-xs text-slate-500">{formatRouteDistance(step.distance_m)}</span>
      )}
    </li>
  );
}
