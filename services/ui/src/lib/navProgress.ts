import type { DirectionsRoute, RouteStep } from '../types/api';

export type LonLat = [number, number];

/** The position fields used by navigation, plus the fields supplied by live fixes. */
export interface NavPosition {
  lat: number;
  lon: number;
  accuracy?: number | null;
  speed?: number | null;
  heading?: number | null;
  at?: number | null;
}

export type NavPoint = Pick<NavPosition, 'lat' | 'lon'>;

export interface RouteProjection {
  /** The nearest point on the route, as [lon, lat]. */
  point: LonLat;
  /** Distance from the supplied point to the projected point, in metres. */
  distanceM: number;
  /** Distance from the route start to the projected point, in metres. */
  alongM: number;
}

export interface NavState {
  distanceTravelledM: number;
  distanceLeftM: number;
  nextStep: RouteStep | null;
  distanceToNextM: number | null;
  followingStep: RouteStep | null;
  timeLeftS: number;
  offRoute: boolean;
  arrived: boolean;
}

interface SegmentProjection extends RouteProjection {
  segmentLengthM: number;
}

const EARTH_RADIUS_M = 6_371_000;
const EQUIVALENT_PROJECTION_M = 5;
const PROGRESS_ROUNDING_M = 0.001;
const OFF_ROUTE_M = 50;
const ARRIVAL_M = 30;

function radians(degrees: number): number {
  return degrees * Math.PI / 180;
}

/** A local equirectangular plane, with one longitude scale for a whole segment. */
function plane(referenceLat: number) {
  const xScale = EARTH_RADIUS_M * Math.cos(radians(referenceLat));
  const yScale = EARTH_RADIUS_M;
  return {
    x(lon: number): number {
      return radians(lon) * xScale;
    },
    y(lat: number): number {
      return radians(lat) * yScale;
    },
  };
}

function pointDistanceM(a: LonLat, b: LonLat): number {
  const p = plane((a[1] + b[1]) / 2);
  return Math.hypot(p.x(b[0]) - p.x(a[0]), p.y(b[1]) - p.y(a[1]));
}

function projectOnSegment(a: LonLat, b: LonLat, point: NavPoint, segmentStartM: number): SegmentProjection {
  const p = plane((a[1] + b[1]) / 2);
  const ax = p.x(a[0]);
  const ay = p.y(a[1]);
  const dx = p.x(b[0]) - ax;
  const dy = p.y(b[1]) - ay;
  const px = p.x(point.lon) - ax;
  const py = p.y(point.lat) - ay;
  const lengthSquared = dx * dx + dy * dy;
  const segmentLengthM = Math.sqrt(lengthSquared);
  const fraction = lengthSquared > 0 ? Math.max(0, Math.min(1, (px * dx + py * dy) / lengthSquared)) : 0;
  const projectedX = fraction * dx;
  const projectedY = fraction * dy;

  return {
    point: [a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction],
    distanceM: Math.hypot(px - projectedX, py - projectedY),
    alongM: segmentStartM + segmentLengthM * fraction,
    segmentLengthM,
  };
}

function projections(geometry: LonLat[], point: NavPoint): SegmentProjection[] {
  if (geometry.length === 0) return [];
  if (geometry.length === 1) {
    return [{
      point: [...geometry[0]],
      distanceM: pointDistanceM(geometry[0], [point.lon, point.lat]),
      alongM: 0,
      segmentLengthM: 0,
    }];
  }

  const result: SegmentProjection[] = [];
  let segmentStartM = 0;
  for (let i = 0; i < geometry.length - 1; i += 1) {
    const projection = projectOnSegment(geometry[i], geometry[i + 1], point, segmentStartM);
    result.push(projection);
    segmentStartM += projection.segmentLengthM;
  }
  return result;
}

function nearestProjections(candidates: SegmentProjection[]): SegmentProjection[] {
  if (candidates.length === 0) return [];
  const nearestDistance = Math.min(...candidates.map((candidate) => candidate.distanceM));
  return candidates.filter((candidate) => candidate.distanceM <= nearestDistance + EQUIVALENT_PROJECTION_M);
}

function nearestPrevious(
  candidates: SegmentProjection[],
  previousProgressM: number,
): SegmentProjection {
  return candidates.reduce((best, candidate) => {
    const progressDifference = Math.abs(candidate.alongM - previousProgressM);
    const bestDifference = Math.abs(best.alongM - previousProgressM);
    if (progressDifference < bestDifference - PROGRESS_ROUNDING_M) return candidate;
    if (Math.abs(progressDifference - bestDifference) <= PROGRESS_ROUNDING_M && candidate.distanceM < best.distanceM) {
      return candidate;
    }
    return best;
  });
}

function publicProjection(projection: SegmentProjection): RouteProjection {
  return {
    point: projection.point,
    distanceM: projection.distanceM,
    alongM: projection.alongM,
  };
}

/** Project a point onto every route segment and return the closest result. */
export function projectOnRoute(geometry: LonLat[], point: NavPoint): RouteProjection | null {
  const nearest = projections(geometry, point).reduce<SegmentProjection | null>(
    (best, candidate) => !best || candidate.distanceM < best.distanceM ? candidate : best,
    null,
  );
  return nearest ? publicProjection(nearest) : null;
}

function nextManoeuvre(steps: RouteStep[], progressM: number): {
  step: RouteStep;
  following: RouteStep | null;
  distanceM: number;
} | null {
  let startM = 0;
  for (let i = 0; i < steps.length; i += 1) {
    const step = steps[i];
    if (step.type !== 'depart' && startM > progressM + PROGRESS_ROUNDING_M) {
      return {
        step,
        following: steps[i + 1] ?? null,
        distanceM: Math.max(0, startM - progressM),
      };
    }
    startM += Math.max(0, step.distance_m);
  }
  return null;
}

/**
 * Derive navigation progress from a route and a live position.
 * Pass the returned distanceTravelledM back as previousProgressM on the next fix.
 */
export function navState(route: DirectionsRoute, position: NavPosition, previousProgressM?: number): NavState | null {
  const candidates = projections(route.geometry, position);
  if (candidates.length === 0) return null;

  const nearest = candidates.reduce(
    (best, candidate) => candidate.distanceM < best.distanceM ? candidate : best,
  );
  let selected = nearest;
  if (previousProgressM !== undefined && Number.isFinite(previousProgressM)) {
    const previous = Math.max(0, previousProgressM);
    const equivalent = nearestProjections(candidates);
    const nonRegressing = equivalent.filter(
      (candidate) => candidate.alongM >= previous - PROGRESS_ROUNDING_M,
    );
    selected = nearestPrevious(nonRegressing.length > 0 ? nonRegressing : equivalent, previous);
  }

  const distanceTravelledM = Math.min(route.distance_m, selected.alongM);
  const distanceLeftM = Math.max(0, route.distance_m - distanceTravelledM);
  const next = nextManoeuvre(route.steps, distanceTravelledM);
  const accuracy = position.accuracy !== null && position.accuracy !== undefined && Number.isFinite(position.accuracy)
    ? Math.max(0, position.accuracy)
    : 0;
  const routeEnd = route.geometry[route.geometry.length - 1];
  const endDistanceM = pointDistanceM(routeEnd, [position.lon, position.lat]);

  return {
    distanceTravelledM,
    distanceLeftM,
    nextStep: next?.step ?? null,
    distanceToNextM: next?.distanceM ?? null,
    followingStep: next?.following ?? null,
    timeLeftS: route.distance_m > 0 ? route.duration_s * distanceLeftM / route.distance_m : 0,
    offRoute: nearest.distanceM > Math.max(OFF_ROUTE_M, accuracy),
    arrived: endDistanceM <= ARRIVAL_M,
  };
}
