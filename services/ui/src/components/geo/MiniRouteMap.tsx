import { useEffect, useRef } from 'react';
import { Marker, type Map as MapLibreMap } from 'maplibre-gl';
import { createVectorMap } from '../../lib/vectorMap';

interface MiniRouteMapProps {
  points: Array<{ lat: number; lon: number }>;
  height?: number;
  className?: string;
  /** When set, the thumbnail is clickable and opens the full route map. */
  onClick?: () => void;
  title?: string;
}

function dot(color: string): HTMLElement {
  const element = document.createElement('div');
  element.style.cssText =
    `width:10px;height:10px;border-radius:9999px;box-sizing:border-box;` +
    `background:${color};border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.45);`;
  return element;
}

/**
 * Lightweight static route preview on the household vector basemap.
 * Renders a polyline fitted to the breadcrumb bounds. Interaction is off
 * (it's a thumbnail), but an optional onClick opens the full Route Map modal.
 */
export default function MiniRouteMap({ points, height = 140, className = '', onClick, title }: MiniRouteMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    const valid = points.filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon));
    if (valid.length === 0) return;

    const coordinates = valid.map((p) => [p.lon, p.lat] as [number, number]);
    const map = createVectorMap(containerRef.current, {
      center: coordinates[0],
      zoom: 12,
      interactive: false,
      attribution: false,
    });
    mapRef.current = map;
    let cancelled = false;

    const fit = () => {
      if (coordinates.length === 1) {
        map.jumpTo({ center: coordinates[0], zoom: 15 });
        return;
      }
      const lons = coordinates.map((point) => point[0]);
      const lats = coordinates.map((point) => point[1]);
      map.fitBounds(
        [
          [Math.min(...lons), Math.min(...lats)],
          [Math.max(...lons), Math.max(...lats)],
        ],
        { padding: 12, maxZoom: 16 },
      );
    };

    map.on('load', () => {
      if (cancelled) return;
      if (coordinates.length > 1) {
        map.addSource('route', {
          type: 'geojson',
          data: {
            type: 'Feature',
            properties: {},
            geometry: { type: 'LineString', coordinates },
          },
        });
        map.addLayer({
          id: 'route-line',
          type: 'line',
          source: 'route',
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#3b82f6', 'line-width': 3, 'line-opacity': 0.9 },
        });
      }
      fit();
    });

    // Start (green) / end (red) markers, drawn above the line.
    new Marker({ element: dot('#16a34a'), anchor: 'center' })
      .setLngLat(coordinates[0])
      .addTo(map);
    if (coordinates.length > 1) {
      new Marker({ element: dot('#dc2626'), anchor: 'center' })
        .setLngLat(coordinates[coordinates.length - 1])
        .addTo(map);
    }

    return () => {
      cancelled = true;
      map.remove();
      mapRef.current = null;
    };
  }, [points]);

  if (points.length === 0) {
    return null;
  }

  const clickable = Boolean(onClick);
  return (
    <div
      ref={containerRef}
      className={`relative z-0 ${className}${clickable ? ' cursor-pointer hover:opacity-90 transition-opacity' : ''}`}
      style={{ height, width: '100%' }}
      onClick={clickable ? onClick : undefined}
      onKeyDown={clickable ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick?.(); } } : undefined}
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      title={title || (clickable ? 'Open route map' : undefined)}
      aria-label={clickable ? 'Open full route map' : undefined}
    />
  );
}
