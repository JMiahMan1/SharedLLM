import { useCallback, useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { userLocationsQuery } from '../lib/wanderQueries';
import { buildLiveMembers, RECENT_THRESHOLD_MS } from '../components/geo/liveLocations';

export interface MyPosition {
  lat: number;
  lon: number;
}

/**
 * Where you are, for directions: your own phone's latest fix (the shared
 * location feed) while it is recent; otherwise, only when `wanted`, this
 * browser's position. Neither leaves the household's server.
 */
export function useMyPosition(username: string, wanted: boolean): { position: MyPosition | null; locating: boolean } {
  const select = useCallback(
    (raw: Parameters<typeof buildLiveMembers>[0]) => {
      const me = buildLiveMembers(raw, Date.now(), RECENT_THRESHOLD_MS).find(
        (m) => m.userId.toLowerCase() === username && m.freshness !== 'stale',
      );
      return me ? { lat: me.lat, lon: me.lon } : null;
    },
    [username],
  );
  const { data: phone = null, isPending } = useQuery({ ...userLocationsQuery, select, enabled: Boolean(username) });
  const [browser, setBrowser] = useState<MyPosition | null>(null);
  const [asking, setAsking] = useState(false);
  const needBrowser = wanted && !phone && !isPending && !browser && typeof navigator !== 'undefined' && Boolean(navigator.geolocation);

  useEffect(() => {
    if (!needBrowser) return;
    let live = true;
    const timer = window.setTimeout(() => live && setAsking(true), 0);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        if (!live) return;
        setBrowser({ lat: pos.coords.latitude, lon: pos.coords.longitude });
        setAsking(false);
      },
      () => live && setAsking(false),
      { enableHighAccuracy: true, timeout: 10_000, maximumAge: 60_000 },
    );
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [needBrowser]);

  return { position: phone ?? browser, locating: (wanted && isPending) || asking };
}
