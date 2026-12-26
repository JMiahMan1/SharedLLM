import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { LocateFixed, Volume2, VolumeX } from 'lucide-react';
import { api } from '../../services/api';
import { directionsQueryKey, type RouteEnd, type TravelMode } from '../../hooks/useDirections';
import type { DirectionsRoute, RouteStep } from '../../types/api';
import { navState, type NavPosition, type NavState } from '../../lib/navProgress';
import { arrivalTime, formatRouteDistance, formatRouteDuration } from '../../lib/routeFormat';
import { laneAriaLabel } from '../../lib/laneSteps';
import { holdScreenOn, type AwakeHold } from '../../lib/keepAwake';
import DirectionStepRow, { LaneBox } from './DirectionStep';

const REROUTE_COOLDOWN_MS = 15_000;
const REROUTE_DELAY_MS = 8_000;
const ARRIVAL_DELAY_MS = 5_000;
const MUTE_STORAGE_KEY = 'wander.nav.muted';

function speechVoicesAvailable(): boolean {
  return Boolean(
    typeof SpeechSynthesisUtterance !== 'undefined'
    && window.speechSynthesis
    && window.speechSynthesis.getVoices().length > 0,
  );
}

/** Spoken units are words, while the banner keeps the compact route format. */
function spokenDistance(distanceM: number): string {
  if (distanceM < 160) {
    const feet = Math.max(50, Math.round(distanceM * 3.28084 / 50) * 50);
    return `${feet} feet`;
  }
  const miles = distanceM / 1609.344;
  const rounded = miles < 10 ? miles.toFixed(1) : String(Math.round(miles));
  return `${rounded} ${rounded === '1.0' || rounded === '1' ? 'mile' : 'miles'}`;
}

function turnKind(step: RouteStep | null): string {
  if (!step) return 'straight';
  const modifier = step.modifier.toLowerCase();
  if (step.type === 'arrive') return 'arrive';
  if (modifier.includes('uturn')) return 'uturn';
  if (step.type.includes('roundabout') || step.type.includes('rotary')) return 'roundabout';
  if (modifier.includes('left')) return modifier.includes('slight') ? 'slight-left' : modifier.includes('sharp') ? 'sharp-left' : 'left';
  if (modifier.includes('right')) return modifier.includes('slight') ? 'slight-right' : modifier.includes('sharp') ? 'sharp-right' : 'right';
  return 'straight';
}

/** One inline arrow, rotated from straight for ordinary turns. */
function TurnArrow({ step }: { step: RouteStep | null }) {
  const kind = turnKind(step);
  const rotations: Record<string, number> = {
    'slight-left': -45,
    left: -90,
    'sharp-left': -135,
    'slight-right': 45,
    right: 90,
    'sharp-right': 135,
  };
  let path = 'M24 39V10M14 20 24 10l10 10';
  if (kind === 'uturn') path = 'M13 39V21a11 11 0 0 1 22 0v10M28 25l7 7 7-7';
  if (kind === 'roundabout') path = 'M35 31a12 12 0 1 1-9-19M17 12h10v10';
  if (kind === 'arrive') path = 'M15 40V8m0 2h20l-5 7 5 7H15';
  return (
    <svg
      aria-hidden="true"
      data-testid="nav-turn-arrow"
      data-direction={kind}
      viewBox="0 0 48 48"
      className="h-14 w-14 shrink-0"
    >
      <path
        d={path}
        transform={rotations[kind] ? `rotate(${rotations[kind]} 24 24)` : undefined}
        fill="none"
        stroke="currentColor"
        strokeWidth="4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

interface NavigationViewProps {
  route: DirectionsRoute;
  destination: RouteEnd;
  mode: TravelMode;
  position: NavPosition | null;
  positionError?: string | null;
  onRouteChange: (route: DirectionsRoute) => void;
  onEnd: () => void;
  /** False once the driver pans the map away from their position. */
  following?: boolean;
  onRecentre?: () => void;
}

/** Phone navigation controls float over the same map used to choose the route. */
export default function NavigationView({
  route,
  destination,
  mode,
  position,
  positionError = null,
  onRouteChange,
  onEnd,
  following = true,
  onRecentre,
}: NavigationViewProps) {
  const queryClient = useQueryClient();
  const [stepsOpen, setStepsOpen] = useState(false);
  const [rerouting, setRerouting] = useState(false);
  const [speechAvailable, setSpeechAvailable] = useState(speechVoicesAvailable);
  const [muted, setMuted] = useState(() => window.localStorage.getItem(MUTE_STORAGE_KEY) === 'true');
  const [startedAt] = useState(() => Date.now());
  const [progressSnapshot, setProgressSnapshot] = useState<{
    route: DirectionsRoute;
    position: NavPosition | null;
    state: NavState | null;
  }>({ route, position: null, state: null });
  const handledFixRef = useRef<NavPosition | null>(null);
  const rerouteTimerRef = useRef<number | null>(null);
  const onRouteChangeRef = useRef(onRouteChange);
  const offRouteFixesRef = useRef(0);
  const offRouteSinceRef = useRef(0);
  const lastRerouteAtRef = useRef(Number.NEGATIVE_INFINITY);
  const reroutingRef = useRef(false);
  const activeRef = useRef(true);
  const spokenRef = useRef(new Set<string>());

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setProgressSnapshot((previous) => ({
        route,
        position,
        state: position
          ? navState(route, position, previous.route === route ? previous.state?.distanceTravelledM : undefined)
          : null,
      }));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [position, route]);

  const progress = progressSnapshot.route === route && progressSnapshot.position === position
    ? progressSnapshot.state
    : null;
  const arrived = Boolean(progress?.arrived);
  const nextStepIndex = progress?.nextStep ? route.steps.indexOf(progress.nextStep) : -1;

  useEffect(() => {
    onRouteChangeRef.current = onRouteChange;
  });

  const clearRerouteTimer = () => {
    if (rerouteTimerRef.current !== null) window.clearTimeout(rerouteTimerRef.current);
    rerouteTimerRef.current = null;
  };

  useEffect(() => {
    clearRerouteTimer();
    handledFixRef.current = null;
    offRouteFixesRef.current = 0;
    offRouteSinceRef.current = 0;
    spokenRef.current.clear();
  }, [route]);

  useEffect(() => {
    if (!position || !progress || progress.arrived || handledFixRef.current === position) return;
    handledFixRef.current = position;
    // The pending re-route belongs to fixes, not renders: a parent re-render
    // must not cancel it, so it lives in a ref and only a new fix replaces it.
    clearRerouteTimer();
    if (!progress.offRoute) {
      offRouteFixesRef.current = 0;
      offRouteSinceRef.current = 0;
      return;
    }

    const now = Date.now();
    if (offRouteFixesRef.current === 0) offRouteSinceRef.current = now;
    offRouteFixesRef.current += 1;
    const startReroute = () => {
      if (!activeRef.current || reroutingRef.current) return;
      const startedAt = Date.now();
      if (startedAt - lastRerouteAtRef.current < REROUTE_COOLDOWN_MS) return;
      reroutingRef.current = true;
      lastRerouteAtRef.current = startedAt;
      const from = { name: 'You', lat: position.lat, lon: position.lon };
      setRerouting(true);
      void queryClient.fetchQuery({
        queryKey: directionsQueryKey(from, destination, mode),
        queryFn: ({ signal }) => api.getRoute(from, destination, mode, signal),
        staleTime: 0,
        retry: false,
      }).then((answer) => {
        if (!activeRef.current) return;
        const nextRoute = answer.routes[0];
        if (nextRoute) onRouteChangeRef.current(nextRoute);
      }).catch(() => {
        // The next off-route fix can try again after the cooldown.
      }).finally(() => {
        if (!activeRef.current) return;
        offRouteFixesRef.current = 0;
        offRouteSinceRef.current = 0;
        reroutingRef.current = false;
        setRerouting(false);
      });
    };

    if (reroutingRef.current) return;
    const triggerDelay = offRouteFixesRef.current >= 2
      ? 0
      : Math.max(0, REROUTE_DELAY_MS - (now - offRouteSinceRef.current));
    const cooldownDelay = Math.max(0, REROUTE_COOLDOWN_MS - (now - lastRerouteAtRef.current));
    const delay = Math.max(triggerDelay, cooldownDelay);
    rerouteTimerRef.current = window.setTimeout(() => {
      rerouteTimerRef.current = null;
      startReroute();
    }, delay);
  }, [destination, mode, position, progress, queryClient]);

  useEffect(() => {
    activeRef.current = true;
    return () => {
      activeRef.current = false;
      clearRerouteTimer();
    };
  }, []);

  useEffect(() => {
    if (!arrived) return;
    const timer = window.setTimeout(onEnd, ARRIVAL_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [arrived, onEnd]);

  useEffect(() => {
    let cancelled = false;
    let hold: AwakeHold | null = null;
    void holdScreenOn().then((nextHold) => {
      if (cancelled) void nextHold?.release();
      else hold = nextHold;
    });
    return () => {
      cancelled = true;
      if (hold) void hold.release();
    };
  }, []);

  useEffect(() => {
    const synthesis = window.speechSynthesis;
    if (!synthesis) return;
    const update = () => setSpeechAvailable(speechVoicesAvailable());
    synthesis.addEventListener('voiceschanged', update, { once: true });
    return () => synthesis.removeEventListener('voiceschanged', update);
  }, []);

  useEffect(() => {
    if (!speechAvailable || muted || rerouting || !progress?.nextStep || progress.arrived || nextStepIndex < 0) return;
    const distance = progress.distanceToNextM;
    if (distance === null) return;
    const nearDistance = mode === 'driving' ? 60 : 15;
    const farDistance = mode === 'driving' ? 400 : 60;
    const announcement = distance <= nearDistance ? 'near' : distance <= farDistance ? 'far' : null;
    if (!announcement) return;
    const key = `${nextStepIndex}:${announcement}`;
    if (spokenRef.current.has(key)) return;
    spokenRef.current.add(key);
    const text = announcement === 'far'
      ? `In ${spokenDistance(distance)}, ${progress.nextStep.text}`
      : progress.nextStep.text;
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }, [mode, muted, nextStepIndex, progress, rerouting, speechAvailable]);

  useEffect(() => {
    if (!arrived || muted || !speechAvailable || spokenRef.current.has('arrival')) return;
    spokenRef.current.add('arrival');
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(`You have arrived at ${destination.name}`));
  }, [arrived, destination.name, muted, speechAvailable]);

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    window.localStorage.setItem(MUTE_STORAGE_KEY, String(next));
    if (next) window.speechSynthesis?.cancel();
  };

  const timeLeftS = progress?.timeLeftS ?? route.duration_s;
  const distanceLeftM = progress?.distanceLeftM ?? route.distance_m;
  const remainingSteps = nextStepIndex >= 0
    ? route.steps.slice(nextStepIndex)
    : arrived
      ? []
      : route.steps.filter((step) => step.type !== 'depart');
  const nextStep = progress?.nextStep ?? null;
  const followingStep = progress?.followingStep ?? null;

  return (
    <div className="pointer-events-none absolute inset-0 z-20" aria-label="Turn by turn navigation">
      <div className="absolute inset-x-3 top-3">
        <div className="pointer-events-auto overflow-hidden rounded-2xl shadow-xl" data-testid="nav-banner">
          <div className="flex min-h-24 items-center gap-3 bg-[#0f5132] p-4 text-[#ecfdf5]">
            {rerouting ? (
              <p className="w-full text-center text-xl font-semibold" role="status">Re-routing...</p>
            ) : arrived ? (
              <div>
                <p className="text-2xl font-bold">You have arrived</p>
                <p className="mt-1 text-sm text-[#ecfdf5]/85">{destination.name}</p>
              </div>
            ) : !position ? (
              <p className="w-full text-center text-xl font-semibold" role="status">Finding your location...</p>
            ) : (
              <>
                <TurnArrow step={nextStep} />
                <div className="min-w-0">
                  <p className="text-3xl font-bold tracking-tight" data-testid="nav-turn-distance">
                    {formatRouteDistance(progress?.distanceToNextM ?? distanceLeftM)}
                  </p>
                  <p className="mt-0.5 text-base font-medium leading-snug" data-testid="nav-instruction">
                    {nextStep?.text ?? `Continue to ${destination.name}`}
                  </p>
                </div>
              </>
            )}
          </div>
          {position && !arrived && !rerouting && (followingStep || nextStep?.lanes?.length) && (
            <div className="flex min-h-11 items-center gap-2 bg-[#0a3d25] px-4 py-2 text-[#ecfdf5]" data-testid="nav-then">
              {followingStep && (
                <p className="min-w-0 flex-1 break-words [overflow-wrap:anywhere] text-sm">
                  <span className="mr-2 font-semibold">Then</span>
                  {followingStep.text}
                </p>
              )}
              {nextStep?.lanes && nextStep.lanes.length > 0 && (
                <span className="ml-auto flex shrink-0 gap-1" role="img" aria-label={laneAriaLabel(nextStep.lanes)}>
                  {nextStep.lanes.map((lane, index) => <LaneBox key={index} lane={lane} />)}
                </span>
              )}
            </div>
          )}
        </div>
        {positionError && (
          <p className="pointer-events-auto mt-2 rounded-xl bg-red-950/95 px-3 py-2 text-xs text-red-100" role="alert">
            {positionError}
          </p>
        )}
        <div className="mt-2 flex items-start justify-between gap-2">
          {!following && onRecentre ? (
            <button
              type="button"
              onClick={onRecentre}
              className="pointer-events-auto flex min-h-12 items-center justify-center gap-2 rounded-full bg-slate-950/90 px-4 text-sm font-semibold text-white shadow-lg ring-1 ring-white/15"
            >
              <LocateFixed size={18} aria-hidden="true" /> Recentre
            </button>
          ) : <span />}
          {speechAvailable && (
            <button
              type="button"
              onClick={toggleMute}
              aria-label={muted ? 'Unmute voice' : 'Mute voice'}
              aria-pressed={muted}
              className="pointer-events-auto flex h-12 w-12 items-center justify-center rounded-full bg-slate-950/90 text-white shadow-lg ring-1 ring-white/15"
            >
              {muted ? <VolumeX size={21} /> : <Volume2 size={21} />}
            </button>
          )}
        </div>
      </div>

      <div className="pointer-events-auto absolute inset-x-3 bottom-3 rounded-2xl border border-white/10 bg-slate-950/95 p-4 shadow-xl" data-testid="nav-trip">
        {stepsOpen && (
          <div className="mb-3 border-b border-white/10 pb-3" data-testid="nav-all-steps">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-sm font-semibold text-slate-100">Remaining steps</h2>
              <button type="button" onClick={() => setStepsOpen(false)} className="min-h-11 px-2 text-xs font-semibold text-sky-200">
                Close steps
              </button>
            </div>
            <ol className="max-h-[40vh] divide-y divide-white/5 overflow-y-auto pr-1">
              {remainingSteps.map((step, index) => (
                <DirectionStepRow key={`${nextStepIndex}:${index}`} step={step} showDistance={index < remainingSteps.length - 1} />
              ))}
            </ol>
          </div>
        )}
        <p className="text-3xl font-bold tracking-tight text-emerald-400" data-testid="nav-arrival">
          {arrivalTime(timeLeftS, position?.at ?? startedAt)} arrival
        </p>
        <p className="mt-1 text-sm text-slate-300" data-testid="nav-trip-summary">
          {arrived ? '0 min' : formatRouteDuration(timeLeftS)}, {formatRouteDistance(distanceLeftM)}, usual speeds without live traffic
        </p>
        <div className="mt-3 grid grid-cols-2 gap-2">
          <button
            type="button"
            onClick={onEnd}
            className={`min-h-12 rounded-xl px-4 text-sm font-semibold text-white ${arrived ? 'bg-emerald-600' : 'bg-red-600 hover:bg-red-500'}`}
          >
            {arrived ? 'Done' : 'End'}
          </button>
          <button
            type="button"
            onClick={() => setStepsOpen((open) => !open)}
            aria-expanded={stepsOpen}
            className="min-h-12 rounded-xl bg-white/10 px-4 text-sm font-semibold text-slate-100 hover:bg-white/15"
          >
            All steps
          </button>
        </div>
      </div>
    </div>
  );
}
