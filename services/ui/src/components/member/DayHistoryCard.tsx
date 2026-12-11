import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { Marker, NavigationControl, type GeoJSONSource } from 'maplibre-gl';
import { Car, ChevronLeft, ChevronRight, History, MapPin } from 'lucide-react';
import { api } from '../../services/api';
import MemberCard from './MemberCard';
import { localDay } from '../../lib/healthHub';
import { getMapStyle, resolveMapScheme, subscribeMapStyle, type MapScheme } from '../../lib/mapStyle';
import { createVectorMap, schemeAtMapCentre, setMapScheme } from '../../lib/vectorMap';
import type { DayStop, DayTimelineEntry, PersonDay, TripLocation } from '../../types/api';

/** How far back the history goes: geo keeps breadcrumbs this long. */
export const HISTORY_DAYS = 30;

const clock = (s: number) => new Date(s * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const placeName = (l: TripLocation | undefined | null) => l?.zone || l?.name || l?.address || 'somewhere';

function duration(seconds: number): string {
  const mins = Math.max(1, Math.round(seconds / 60));
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

function shiftDay(day: string, by: number): string {
  const [y, m, d] = day.split('-').map(Number);
  return localDay(new Date(y, m - 1, d + by));
}

function dayLabel(day: string, today: string): string {
  if (day === today) return 'Today';
  if (day === shiftDay(today, -1)) return 'Yesterday';
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
}

/** The day's path with its stops numbered, on the same light/dark map as Wander. */
function DayMap({ data }: { data: PersonDay }) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!ref.current || data.points.length === 0) return undefined;
    const container = ref.current;
    const coordinates = data.points.map((p) => [p.lon, p.lat] as [number, number]);
    let scheme: MapScheme = resolveMapScheme(getMapStyle(), Date.now(), data.points[0]);
    const map = createVectorMap(container, {
      center: coordinates[0],
      zoom: 12,
      scheme,
      cooperativeGestures: true,
    });
    map.addControl(new NavigationControl({ showCompass: false }), 'top-left');
    let closed = false;

    const route = {
      type: 'Feature' as const,
      properties: {},
      geometry: { type: 'LineString' as const, coordinates },
    };
    const addRoute = () => {
      if (closed) return;
      const source = map.getSource('day-route') as GeoJSONSource | undefined;
      if (source) {
        source.setData(route);
        return;
      }
      map.addSource('day-route', { type: 'geojson', data: route });
      map.addLayer({
        id: 'day-route-line',
        type: 'line',
        source: 'day-route',
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': '#22d3ee', 'line-width': 3, 'line-opacity': 0.85 },
      });
    };

    data.stops.forEach((stop: DayStop, i) => {
      const element = document.createElement('div');
      element.textContent = String(i + 1);
      element.style.cssText =
        'display:flex;align-items:center;justify-content:center;width:24px;height:24px;border-radius:9999px;' +
        'box-sizing:border-box;background:#0891b2;border:2px solid #fff;color:#fff;' +
        'font:700 11px/1 ui-sans-serif,system-ui,sans-serif;box-shadow:0 2px 6px rgba(0,0,0,.4);';
      element.title = stop.place || `Stop ${i + 1}`;
      element.setAttribute('role', 'img');
      element.setAttribute('aria-label', stop.place || `Stop ${i + 1}`);
      new Marker({ element, anchor: 'center' }).setLngLat([stop.lon, stop.lat]).addTo(map);
    });

    map.on('load', () => {
      if (closed) return;
      addRoute();
      const lons = coordinates.map((point) => point[0]);
      const lats = coordinates.map((point) => point[1]);
      map.fitBounds(
        [
          [Math.min(...lons), Math.min(...lats)],
          [Math.max(...lons), Math.max(...lats)],
        ],
        { padding: 20, maxZoom: 16 },
      );
    });

    // Auto follows sunrise and sunset where the map is looking, just as the
    // live family map does; the setting can pin it light or dark.
    const applyScheme = () => {
      if (closed) return;
      const next = schemeAtMapCentre(map);
      if (next === scheme) return;
      scheme = next;
      map.once('style.load', addRoute);
      setMapScheme(map, next);
    };
    const schemeTimer = window.setInterval(applyScheme, 60_000);
    const stopWatching = subscribeMapStyle(applyScheme);
    map.on('moveend', applyScheme);

    return () => {
      closed = true;
      window.clearInterval(schemeTimer);
      stopWatching();
      map.remove();
    };
  }, [data]);
  if (data.points.length === 0) return null;
  return <div ref={ref} className="relative z-0 w-full rounded-xl" style={{ height: 260 }} data-testid="day-history-map" />;
}

function Entry({ entry, index }: { entry: DayTimelineEntry; index: number }) {
  if (entry.kind === 'stop') {
    return (
      <li className="flex gap-2.5 rounded-xl border border-white/10 bg-white/5 p-2.5 text-xs" data-testid="day-history-stop">
        <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-cyan-600 text-[10px] font-bold text-white">{index}</span>
        <span className="min-w-0">
          <span className="block break-words text-slate-200">{entry.place || 'A place with no name'}</span>
          <span className="block text-[10px] text-slate-500">
            {clock(entry.since)} - {clock(entry.until)} | {duration(entry.until - entry.since)}
          </span>
        </span>
      </li>
    );
  }
  return (
    <li className="flex gap-2.5 rounded-xl border border-white/10 bg-white/5 p-2.5 text-xs" data-testid="day-history-trip">
      <Car size={16} className="mt-0.5 shrink-0 text-emerald-300" />
      <span className="min-w-0">
        <span className="block break-words text-slate-200">
          {placeName(entry.start_location)} to {placeName(entry.end_location)}
        </span>
        <span className="block text-[10px] text-slate-500">
          {clock(entry.start_time)}
          {entry.end_time ? ` - ${clock(entry.end_time)}` : ''} | {(entry.distance_miles ?? 0).toFixed(1)} mi
          {entry.duration_seconds ? ` | ${duration(entry.duration_seconds)}` : ''}
          {entry.top_speed_mph ? ` | top ${Math.round(entry.top_speed_mph)} mph` : ''}
        </span>
      </span>
    </li>
  );
}

/**
 * Where someone went on a given day, for the last 30 days: the path on a map,
 * the places they stayed (numbered), and their trips, in order (Life360's
 * location history). Their sharing consent applies; geo refuses otherwise.
 */
export default function DayHistoryCard({ username, name }: { username: string; name: string }) {
  const today = localDay();
  const [day, setDay] = useState(today);
  const oldest = shiftDay(today, -(HISTORY_DAYS - 1));
  const { data, isLoading, error } = useQuery({
    queryKey: ['person-day', username, day],
    queryFn: () => api.getPersonDay(username, day),
    retry: false,
    staleTime: day === today ? 60_000 : 30 * 60_000,
  });
  const refused = isAxiosError(error) && (error.response?.status === 403 || error.response?.status === 404);
  let stopNumber = 0;
  const picker = (
    <span className="flex items-center gap-1">
      <button
        type="button"
        aria-label="Previous day"
        disabled={day <= oldest}
        onClick={() => setDay(shiftDay(day, -1))}
        className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10 disabled:opacity-30"
      >
        <ChevronLeft size={16} />
      </button>
      <span className="min-w-[5.5rem] text-center text-xs font-medium text-slate-200" data-testid="day-history-day">{dayLabel(day, today)}</span>
      <button
        type="button"
        aria-label="Next day"
        disabled={day >= today}
        onClick={() => setDay(shiftDay(day, 1))}
        className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10 disabled:opacity-30"
      >
        <ChevronRight size={16} />
      </button>
    </span>
  );
  const nothing = data && data.points.length === 0 && data.timeline.length === 0;
  return (
    <MemberCard
      title="Location history"
      icon={History}
      tone="text-cyan-300"
      testId="member-day-history"
      wide
      aside={picker}
      isLoading={isLoading}
      error={refused ? `${name}'s location is not shared with you.` : error ? 'That day could not be loaded.' : null}
      empty={nothing ? `No location recorded for ${name} ${day === today ? 'yet today' : 'that day'}.` : null}
    >
      {data && (
        <div className="space-y-3">
          <DayMap data={data} />
          {data.timeline.length === 0 ? (
            <p className="flex items-center gap-1.5 text-xs text-slate-400">
              <MapPin size={13} /> Moving about, with no stop long enough to list.
            </p>
          ) : (
            <ol className="space-y-2">
              {data.timeline.map((entry) => (
                <Entry key={`${entry.kind}-${entry.at}`} entry={entry} index={entry.kind === 'stop' ? ++stopNumber : 0} />
              ))}
            </ol>
          )}
        </div>
      )}
    </MemberCard>
  );
}
