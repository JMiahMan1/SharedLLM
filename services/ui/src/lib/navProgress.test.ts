import { describe, expect, it } from 'vitest';
import type { DirectionsRoute, RouteStep } from '../types/api';
import { navState, projectOnRoute } from './navProgress';
import type { NavPosition } from './navProgress';

const METRES_PER_DEGREE = Math.PI * 6_371_000 / 180;
const lonAtEquator = (metres: number): number => metres / METRES_PER_DEGREE;
const latAtEquator = (metres: number): number => metres / METRES_PER_DEGREE;

const step = (text: string, distance_m: number, type = 'turn'): RouteStep => ({
  text,
  distance_m,
  duration_s: distance_m * 0.6,
  type,
  modifier: '',
  location: null,
});

const steps = (): RouteStep[] => [
  step('Depart', 300, 'depart'),
  step('Turn left', 400),
  step('Turn right', 250),
  step('Arrive', 50, 'arrive'),
];

const testRoute = (fields: Partial<DirectionsRoute> = {}): DirectionsRoute => ({
  distance_m: 1000,
  duration_s: 600,
  summary: 'Test route',
  geometry: [[0, 0], [lonAtEquator(1000), 0]],
  steps: steps(),
  ...fields,
});

const positionAt = (alongM: number, northM = 0, accuracy = 5): NavPosition => ({
  lon: lonAtEquator(alongM),
  lat: latAtEquator(northM),
  accuracy,
  speed: 4,
  heading: 90,
  at: 1_700_000_000_000,
});

describe('projectOnRoute', () => {
  it('projects onto a segment and reports offset and distance along the route', () => {
    const result = projectOnRoute(
      [[0, 0], [lonAtEquator(1000), 0]],
      { lon: lonAtEquator(250), lat: latAtEquator(40) },
    );

    expect(result).not.toBeNull();
    expect(result!.point[0]).toBeCloseTo(lonAtEquator(250), 10);
    expect(result!.point[1]).toBeCloseTo(0, 10);
    expect(result!.distanceM).toBeCloseTo(40, 8);
    expect(result!.alongM).toBeCloseTo(250, 8);
  });

  it('scales longitude using the segment latitude', () => {
    const endLon = 10 + 1000 / (METRES_PER_DEGREE * Math.cos(60 * Math.PI / 180));
    const result = projectOnRoute(
      [[10, 60], [endLon, 60]],
      { lon: (10 + endLon) / 2, lat: 60 + latAtEquator(30) },
    );

    expect(result!.point[0]).toBeCloseTo((10 + endLon) / 2, 10);
    expect(result!.point[1]).toBeCloseTo(60, 10);
    expect(result!.distanceM).toBeCloseTo(30, 8);
    expect(result!.alongM).toBeCloseTo(500, 8);
  });

  it('chooses the nearest segment and includes earlier segment lengths', () => {
    const cornerLon = lonAtEquator(1000);
    const result = projectOnRoute(
      [[0, 0], [cornerLon, 0], [cornerLon, latAtEquator(1000)]],
      { lon: cornerLon + lonAtEquator(20), lat: latAtEquator(600) },
    );

    expect(result!.point[0]).toBeCloseTo(cornerLon, 10);
    expect(result!.point[1]).toBeCloseTo(latAtEquator(600), 10);
    expect(result!.distanceM).toBeCloseTo(20, 3);
    expect(result!.alongM).toBeCloseTo(1600, 3);
  });

  it('clamps projections to the route endpoints', () => {
    const geometry: [number, number][] = [[0, 0], [lonAtEquator(1000), 0]];
    const before = projectOnRoute(geometry, { lon: lonAtEquator(-20), lat: 0 });
    const after = projectOnRoute(geometry, { lon: lonAtEquator(1020), lat: 0 });

    expect(before).toMatchObject({ point: [0, 0], distanceM: 20, alongM: 0 });
    expect(after!.point[0]).toBeCloseTo(lonAtEquator(1000), 10);
    expect(after!.distanceM).toBeCloseTo(20, 8);
    expect(after!.alongM).toBeCloseTo(1000, 8);
  });

  it('handles an empty geometry and a single point geometry', () => {
    expect(projectOnRoute([], { lon: 0, lat: 0 })).toBeNull();
    expect(projectOnRoute([[2, 3]], { lon: 2, lat: 3 })).toEqual({
      point: [2, 3],
      distanceM: 0,
      alongM: 0,
    });
  });
});

describe('navState', () => {
  it('uses cumulative step starts, skips depart, and supplies the following step', () => {
    const state = navState(testRoute(), positionAt(200));

    expect(state!.nextStep?.text).toBe('Turn left');
    expect(state!.distanceToNextM).toBeCloseTo(100, 8);
    expect(state!.followingStep?.text).toBe('Turn right');
  });

  it('advances to later manoeuvres only when their start is ahead', () => {
    const betweenTurns = navState(testRoute(), positionAt(350));
    const atSecondTurn = navState(testRoute(), positionAt(700));

    expect(betweenTurns!.nextStep?.text).toBe('Turn right');
    expect(betweenTurns!.distanceToNextM).toBeCloseTo(350, 8);
    expect(betweenTurns!.followingStep?.text).toBe('Arrive');
    expect(atSecondTurn!.nextStep?.text).toBe('Arrive');
    expect(atSecondTurn!.distanceToNextM).toBeCloseTo(250, 8);
    expect(atSecondTurn!.followingStep).toBeNull();
  });

  it('scales remaining distance and time by route progress', () => {
    const state = navState(testRoute(), positionAt(250));

    expect(state!.distanceTravelledM).toBeCloseTo(250, 8);
    expect(state!.distanceLeftM).toBeCloseTo(750, 8);
    expect(state!.timeLeftS).toBeCloseTo(450, 8);
    expect(state!.distanceToNextM).toBeCloseTo(50, 8);
  });

  it('returns no next distance after the final manoeuvre', () => {
    const state = navState(testRoute(), positionAt(1000));

    expect(state!.distanceTravelledM).toBe(1000);
    expect(state!.distanceLeftM).toBe(0);
    expect(state!.timeLeftS).toBe(0);
    expect(state!.nextStep).toBeNull();
    expect(state!.distanceToNextM).toBeNull();
    expect(state!.followingStep).toBeNull();
  });

  it('marks a good accuracy fix off route beyond 50 metres', () => {
    expect(navState(testRoute(), positionAt(500, 50))!.offRoute).toBe(false);
    expect(navState(testRoute(), positionAt(500, 60))!.offRoute).toBe(true);
  });

  it('allows for poor accuracy without hiding genuinely distant fixes', () => {
    expect(navState(testRoute(), positionAt(500, 75, 100))!.offRoute).toBe(false);
    expect(navState(testRoute(), positionAt(500, 125, 100))!.offRoute).toBe(true);
    expect(navState(testRoute(), positionAt(500, 55, 60))!.offRoute).toBe(false);
  });

  it('arrives within 30 metres of the route end', () => {
    const arrived = navState(testRoute(), positionAt(1000, 30));
    const notArrived = navState(testRoute(), positionAt(1000, 31));

    expect(arrived!.arrived).toBe(true);
    expect(notArrived!.arrived).toBe(false);
  });

  it('uses previous progress to choose the matching side of a doubled back route', () => {
    const route = testRoute({
      distance_m: 2000,
      duration_s: 1200,
      geometry: [[0, 0], [lonAtEquator(1000), 0], [0, 0]],
      steps: [],
    });
    const position = positionAt(400);

    expect(navState(route, position)!.distanceTravelledM).toBeCloseTo(400, 8);
    expect(navState(route, position, 900)!.distanceTravelledM).toBeCloseTo(1600, 8);
  });

  it('considers projections a few metres apart when preventing regressions', () => {
    const laneOffset = latAtEquator(1);
    const route = testRoute({
      distance_m: 2000,
      geometry: [
        [0, 0],
        [lonAtEquator(1000), 0],
        [lonAtEquator(1000), laneOffset],
        [0, laneOffset],
      ],
      steps: [],
    });

    const state = navState(route, positionAt(400), 900);
    expect(state!.distanceTravelledM).toBeGreaterThan(1500);
    expect(state!.distanceTravelledM).toBeLessThan(1700);
  });

  it('returns null when a route has no geometry', () => {
    expect(navState(testRoute({ geometry: [] }), positionAt(0))).toBeNull();
  });
});
