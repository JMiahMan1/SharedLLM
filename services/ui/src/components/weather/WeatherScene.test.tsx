import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { WeatherScene } from './WeatherScene';
import type { WeatherResponse } from '../../lib/weather';

const OFFSET = -6 * 3600;
const SUNRISE = Date.UTC(2026, 10, 3, 12, 30) / 1000;
const SUNSET = Date.UTC(2026, 10, 3, 23, 30) / 1000;
const NOON = (SUNRISE + SUNSET) / 2;

function makeForecast(overrides: Partial<WeatherResponse['current']> = {}): WeatherResponse {
  return {
    source: 'open-meteo',
    location: { name: 'Home', latitude: 36, longitude: -86.8 },
    timezone: 'America/Chicago',
    utc_offset_seconds: OFFSET,
    units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
    current: {
      ts: NOON,
      temp: 68,
      feels_like: 68,
      humidity: 50,
      precip: 0,
      code: 0,
      label: 'Clear',
      icon: 'clear',
      wind: 8,
      gust: 14,
      is_day: true,
      cloud: 0,
      ...overrides,
    },
    hourly: [],
    daily: [
      {
        date: '2026-11-03',
        ts: SUNRISE,
        high: 74,
        low: 50,
        precip: 0,
        precip_prob: 10,
        snow: 0,
        gust: 14,
        code: 0,
        label: 'Clear',
        icon: 'clear',
        sunrise: '2026-11-03T06:30',
        sunset: '2026-11-03T17:30',
        moon_phase: 'Waxing Crescent',
        moon_illumination: 30,
        moon_age_days: 5,
      },
    ],
    fetched_at: NOON,
  };
}

describe('WeatherScene', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders clear day noon with sun, landscape, and aria-hidden', () => {
    const { container } = render(<WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={NOON} />);
    const root = screen.getByTestId('weather-scene');
    expect(root).toHaveAttribute('aria-hidden', 'true');
    expect(root).toHaveAttribute('data-scene-phase', 'day');
    expect(container.querySelector('[data-scene-layer="sun"]')).toBeInTheDocument();
    expect(container.querySelector('[data-scene-layer="landscape"]')).toBeInTheDocument();
    expect(container.querySelector('[data-scene-layer="stars"]')).not.toBeInTheDocument();
    expect(container.querySelector('[data-scene-layer="precipitation"]')).not.toBeInTheDocument();
  });

  it('renders clear night with moon phase and stars', () => {
    const midnight = SUNSET + 6 * 3600;
    const { container } = render(
      <WeatherScene forecast={makeForecast({ icon: 'clear', is_day: false, cloud: 5 })} now={midnight} />,
    );
    expect(screen.getByTestId('weather-scene')).toHaveAttribute('data-scene-phase', 'night');
    const moon = screen.getByTestId('scene-moon');
    expect(moon).toHaveAttribute('data-moon-phase', 'Waxing Crescent');
    expect(moon).toHaveAttribute('data-moon-illumination', '30');
    expect(container.querySelector('[data-scene-layer="stars"]')).toBeInTheDocument();
  });

  it('renders dawn and dusk phases near sunrise and sunset', () => {
    const { rerender } = render(<WeatherScene forecast={makeForecast()} now={SUNRISE + 600} />);
    expect(screen.getByTestId('weather-scene')).toHaveAttribute('data-scene-phase', 'dawn');

    rerender(<WeatherScene forecast={makeForecast()} now={SUNSET - 600} />);
    expect(screen.getByTestId('weather-scene')).toHaveAttribute('data-scene-phase', 'dusk');
  });

  it('renders overcast clouds, heavy rain, snow, thunderstorm, and fog layers', () => {
    const { container, rerender } = render(
      <WeatherScene forecast={makeForecast({ icon: 'cloudy', cloud: 95 })} now={NOON} />,
    );
    expect(container.querySelector('[data-scene-layer="clouds"]')?.children.length).toBeGreaterThanOrEqual(4);

    rerender(<WeatherScene forecast={makeForecast({ icon: 'rain', precip: 0.3, cloud: 90 })} now={NOON} />);
    expect(container.querySelector('[data-scene-layer="precipitation"]')).toHaveAttribute('data-precip-kind', 'rain');

    rerender(<WeatherScene forecast={makeForecast({ icon: 'snow', precip: 0.15, cloud: 85 })} now={NOON} />);
    expect(container.querySelector('[data-scene-layer="precipitation"]')).toHaveAttribute('data-precip-kind', 'snow');

    rerender(<WeatherScene forecast={makeForecast({ icon: 'storm', code: 95, precip: 0.4, cloud: 95 })} now={NOON} />);
    expect(container.querySelector('[data-scene-layer="thunder"]')).toBeInTheDocument();
    expect(container.querySelector('[data-scene-layer="precipitation"]')).toHaveAttribute('data-precip-kind', 'rain');

    rerender(<WeatherScene forecast={makeForecast({ icon: 'fog', visibility: 400, cloud: 70 })} now={NOON} />);
    expect(container.querySelector('[data-scene-layer="fog"]')).toBeInTheDocument();
  });

  it('renders a static scene under prefers-reduced-motion: reduce', () => {
    vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => ({
      matches: query === '(prefers-reduced-motion: reduce)',
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));

    const { container } = render(
      <WeatherScene forecast={makeForecast({ icon: 'storm', code: 95, precip: 0.3, cloud: 90 })} now={NOON} />,
    );
    expect(screen.getByTestId('weather-scene')).toHaveAttribute('data-reduced-motion', 'true');
    expect(container.querySelectorAll('.ws-anim')).toHaveLength(0);
  });

  it('caps clouds and particles in compact mode', () => {
    const { container } = render(
      <WeatherScene forecast={makeForecast({ icon: 'rain', precip: 0.3, cloud: 95 })} now={NOON} compact />,
    );
    expect(container.querySelector('[data-scene-layer="clouds"]')?.children.length).toBeLessThanOrEqual(3);
    expect(container.querySelector('[data-scene-layer="precipitation"]')?.children.length).toBeLessThanOrEqual(10);
  });

  it('renders sun with smooth radial gradients and no hard-edged concentric halo rings', () => {
    const { container } = render(<WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={NOON} />);
    const sun = container.querySelector('[data-testid="scene-sun"]');
    expect(sun).toBeInTheDocument();

    const gradients = sun?.querySelectorAll('radialGradient');
    expect(gradients?.length).toBeGreaterThanOrEqual(3);

    const circles = Array.from(sun?.querySelectorAll('circle') ?? []);
    expect(circles.length).toBeGreaterThanOrEqual(3);
    circles.forEach((circle) => {
      expect(circle.getAttribute('fill')).toMatch(/^url\(#/);
    });
  });

  it('uses distinct sun gradient IDs across multiple mounted WeatherScene instances', () => {
    const { container } = render(
      <div>
        <WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={NOON} />
        <WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={NOON} />
      </div>,
    );

    const suns = container.querySelectorAll('[data-testid="scene-sun"]');
    expect(suns).toHaveLength(2);

    const ids = Array.from(container.querySelectorAll('[data-testid="scene-sun"] radialGradient'))
      .map((node) => node.getAttribute('id'))
      .filter((id): id is string => Boolean(id));

    expect(ids.length).toBeGreaterThanOrEqual(6);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('renders daytime and dawn/dusk sun palettes cleanly', () => {
    const { container, rerender } = render(
      <WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={NOON} />,
    );

    const dayStops = Array.from(container.querySelectorAll('[data-testid="scene-sun"] radialGradient stop'))
      .map((stop) => stop.getAttribute('stop-color')?.toLowerCase());
    expect(dayStops).toContain('#fde047');
    expect(dayStops).not.toContain('#fb923c');

    rerender(<WeatherScene forecast={makeForecast({ icon: 'clear', cloud: 0 })} now={SUNRISE + 600} />);
    expect(screen.getByTestId('weather-scene')).toHaveAttribute('data-scene-phase', 'dawn');

    const dawnStops = Array.from(container.querySelectorAll('[data-testid="scene-sun"] radialGradient stop'))
      .map((stop) => stop.getAttribute('stop-color')?.toLowerCase());
    expect(dawnStops).toContain('#fb923c');
  });

  it('renders moon halo with a smooth radial gradient', () => {
    const midnight = SUNSET + 6 * 3600;
    const { container } = render(
      <WeatherScene forecast={makeForecast({ icon: 'clear', is_day: false, cloud: 5 })} now={midnight} />,
    );

    const moon = container.querySelector('[data-testid="scene-moon"]');
    expect(moon).toBeInTheDocument();
    const haloGradient = moon?.querySelector('radialGradient');
    expect(haloGradient).toBeInTheDocument();
    const stops = haloGradient?.querySelectorAll('stop');
    expect(stops?.length).toBeGreaterThanOrEqual(3);
    expect(stops?.[stops.length - 1]?.getAttribute('stop-opacity')).toBe('0');
  });
});
