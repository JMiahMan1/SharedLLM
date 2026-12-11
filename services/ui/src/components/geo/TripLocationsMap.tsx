import { useEffect, useRef } from 'react';
import { Marker, NavigationControl, Popup, type Map as MapLibreMap } from 'maplibre-gl';
import { escapeHtml } from '../../lib/avatarMarker';
import { createVectorMap } from '../../lib/vectorMap';

export interface TripEndpoint {
  name: string;
  lat: number | null;
  lon: number | null;
  source: string | null;
}

interface TripLocationsMapProps {
  start: TripEndpoint;
  end: TripEndpoint;
  /** Optional breadcrumb path between the two points */
  path?: Array<{ lat: number; lon: number }>;
}

function endpointDot(color: string): HTMLElement {
  const element = document.createElement('div');
  element.style.cssText =
    `width:16px;height:16px;border-radius:9999px;box-sizing:border-box;` +
    `background:${color};border:3px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.6);cursor:pointer;`;
  return element;
}

/**
 * Interactive MapLibre map showing a trip's start and destination with the
 * actual GPS path between them. Fully draggable/zoomable (unlike MiniRouteMap).
 */
export default function TripLocationsMap({ start, end, path = [] }: TripLocationsMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    const validPath = path.filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon));
    const seed: [number, number] =
      start.lat != null && start.lon != null
        ? [start.lon, start.lat]
        : end.lat != null && end.lon != null
          ? [end.lon, end.lat]
          : [-98.35, 39.5];
    const map = createVectorMap(containerRef.current, { center: seed, zoom: 12 });
    mapRef.current = map;
    map.addControl(new NavigationControl({ showCompass: false }), 'top-left');

    const bounds: Array<[number, number]> = [];
    let closed = false;

    const endpoint = (
      name: string,
      lat: number | null,
      lon: number | null,
      color: string,
      label: string,
    ) => {
      if (lat == null || lon == null) return;
      const lngLat: [number, number] = [lon, lat];
      const element = endpointDot(color);
      element.tabIndex = 0;
      element.setAttribute('role', 'img');
      element.setAttribute('aria-label', `${label}: ${name}`);
      new Marker({ element, anchor: 'center' }).setLngLat(lngLat).addTo(map);
      bounds.push(lngLat);

      const popup = new Popup({ offset: [0, -10], closeButton: true }).setHTML(
        `<b>${label}</b><br/>${escapeHtml(name)}`,
      );
      const open = () => {
        popup.setLngLat(lngLat).addTo(map);
      };
      element.addEventListener('click', (event) => {
        event.stopPropagation();
        open();
      });
      element.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          open();
        }
      });
    };

    endpoint(start.name, start.lat, start.lon, '#16a34a', 'Start');
    endpoint(end.name, end.lat, end.lon, '#dc2626', 'Destination');
    for (const point of validPath) bounds.push([point.lon, point.lat]);

    const fit = () => {
      if (bounds.length === 1) {
        map.jumpTo({ center: bounds[0], zoom: 15 });
      } else if (bounds.length > 1) {
        const lons = bounds.map((point) => point[0]);
        const lats = bounds.map((point) => point[1]);
        map.fitBounds(
          [
            [Math.min(...lons), Math.min(...lats)],
            [Math.max(...lons), Math.max(...lats)],
          ],
          { padding: 40, maxZoom: 16 },
        );
      }
    };
    fit();

    map.on('load', () => {
      if (closed || validPath.length < 2) return;
      map.addSource('trip-path', {
        type: 'geojson',
        data: {
          type: 'Feature',
          properties: {},
          geometry: {
            type: 'LineString',
            coordinates: validPath.map((point) => [point.lon, point.lat]),
          },
        },
      });
      map.addLayer({
        id: 'trip-path-line',
        type: 'line',
        source: 'trip-path',
        layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': '#3b82f6', 'line-width': 3, 'line-opacity': 0.85 },
      });
    });

    const resizeTimer = window.setTimeout(() => map.resize(), 150);

    return () => {
      closed = true;
      window.clearTimeout(resizeTimer);
      map.remove();
      mapRef.current = null;
    };
  }, [start, end, path]);

  return <div ref={containerRef} className="relative z-0 w-full rounded-xl overflow-hidden border border-white/10" style={{ height: 360 }} />;
}
