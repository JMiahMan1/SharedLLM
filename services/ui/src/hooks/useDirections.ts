import { useQuery } from '@tanstack/react-query';
import { api } from '../services/api';

export interface RouteEnd {
  name: string;
  lat: number;
  lon: number;
}

export type TravelMode = 'driving' | 'walking';

export function directionsQueryKey(from: RouteEnd | null, to: RouteEnd, mode: TravelMode) {
  // Rounded so the start creeping a few metres (a new fix every 30 s) does not re-route.
  const point = (p: RouteEnd | null) => (p ? `${p.lat.toFixed(3)},${p.lon.toFixed(3)}` : 'none');
  return ['directions', point(from), point(to), mode] as const;
}

/** The route between two ends; Wander's map and this panel share the one answer. */
export function useDirections(from: RouteEnd | null, to: RouteEnd | null, mode: TravelMode) {
  return useQuery({
    queryKey: to ? directionsQueryKey(from, to, mode) : ['directions', 'none'],
    queryFn: ({ signal }) => api.getRoute(from!, to!, mode, signal),
    enabled: Boolean(from && to),
    // As you move the start changes; keep showing the last route to the same
    // place by the same mode until the new one arrives, so the line never blinks out.
    placeholderData: (previous, previousQuery) => {
      const key = previousQuery?.queryKey;
      return key && key[2] === (to ? directionsQueryKey(from, to, mode)[2] : null) && key[3] === mode ? previous : undefined;
    },
    retry: false,
    staleTime: 5 * 60_000,
  });
}
