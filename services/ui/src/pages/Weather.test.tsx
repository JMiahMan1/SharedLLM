import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import Weather from './Weather';
import { server } from '../test/setup';
import type { WeatherResponse } from '../lib/weather';

const auth = vi.hoisted(() => ({ role: 'user' }));
vi.mock('../context/AuthContext', () => ({ useAuth: () => auth }));

const T0 = Date.UTC(2026, 10, 3, 12) / 1000; // 6 AM at UTC-6
const DAY0 = Date.UTC(2026, 10, 3, 6) / 1000; // midnight UTC-6

function makeForecast(overrides: Partial<WeatherResponse> = {}): WeatherResponse {
  const daily = Array.from({ length: 7 }, (_, i) => ({
    date: `2026-11-${String(3 + i).padStart(2, '0')}`,
    ts: DAY0 + i * 86400,
    high: 75 - i,
    low: 50 + i,
    precip: i === 0 ? 0.25 : 0,
    precip_prob: i === 0 ? 80 : 10,
    snow: 0,
    gust: 18,
    code: i === 0 ? 63 : 0,
    label: i === 0 ? 'Rain' : 'Clear',
    icon: (i === 0 ? 'rain' : 'clear') as WeatherResponse['current']['icon'],
    sunrise: `2026-11-${String(3 + i).padStart(2, '0')}T06:30`,
    sunset: `2026-11-${String(3 + i).padStart(2, '0')}T17:15`,
    uv_max: 7,
    precip_hours: i === 0 ? 2 : 0,
    moon_phase: 'Waxing Crescent',
    moon_illumination: 24.5,
    moon_age_days: 4.2,
    hints: i === 0 ? ['Rain likely 2 PM-4 PM.', 'Best outdoor window 9 AM-1 PM.'] : ['Clear sky.'],
  }));

  const hourly = Array.from({ length: 24 }, (_, i) => ({
    time: '',
    ts: T0 + i * 3600,
    temp: 55 + i,
    precip_prob: i === 8 ? 80 : 5,
    precip: i === 8 ? 0.2 : 0,
    snow: 0,
    code: i === 8 ? 63 : 0,
    label: i === 8 ? 'Rain' : 'Clear',
    icon: (i === 8 ? 'rain' : 'clear') as WeatherResponse['current']['icon'],
    wind: 6,
    gust: 12,
    uv: i === 6 ? 7 : 1,
    is_day: i >= 1 && i <= 11 ? 1 : 0,
  }));

  return {
    source: 'open-meteo',
    location: { name: 'Franklin', latitude: 35.9, longitude: -86.8 },
    timezone: 'America/Chicago',
    utc_offset_seconds: -6 * 3600,
    units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
    current: {
      ts: T0 + 3600,
      temp: 64.2,
      feels_like: 63.0,
      humidity: 58,
      precip: 0,
      code: 0,
      label: 'Clear',
      icon: 'clear',
      wind: 7,
      gust: 14,
      wind_dir: 180,
      pressure: 1016,
      uv: 5,
      visibility: 16100,
      dew_point: 49,
      is_day: true,
    },
    hourly,
    daily,
    fetched_at: T0,
    heads_up: [],
    hints: ['Rain likely 2 PM-4 PM.', 'Best outdoor window 9 AM-1 PM.'],
    ...overrides,
  };
}

function renderWeatherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Weather />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Weather page', () => {
  it('renders hero, hints, 24h strip with sunrise/sunset, 5-day list, and detail tiles', async () => {
    server.use(
      http.get('/api/weather', () =>
        HttpResponse.json(
          makeForecast({
            aqi: { us_aqi: 42, pm2_5: 8.4 },
          }),
        ),
      ),
    );
    renderWeatherPage();

    const hero = await screen.findByTestId('weather-hero');
    expect(hero).toHaveTextContent('Franklin');
    expect(hero).toHaveTextContent('64°F');
    expect(hero).toHaveTextContent('Feels like 63°F');

    expect(screen.getByTestId('weather-planning-hints')).toHaveTextContent('Rain likely 2 PM-4 PM.');
    expect(screen.getAllByText('Precip chance').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByTitle('Chance of precipitation').length).toBeGreaterThan(0);
    expect(screen.getByTestId('hourly-sunrise-marker')).toBeInTheDocument();
    expect(screen.getByTestId('hourly-sunset-marker')).toBeInTheDocument();

    // 5 days by default, expand to 7
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(5);
    fireEvent.click(screen.getByTestId('toggle-7-days'));
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(7);

    // Tap a day to expand its details
    fireEvent.click(screen.getByTestId('day-row-2026-11-03'));
    const dayDetail = screen.getByTestId('day-detail-2026-11-03');
    expect(dayDetail).toHaveTextContent('Waxing Crescent');
    expect(dayDetail).toHaveTextContent('% lit');
    expect(dayDetail).toHaveTextContent('80% precip');

    // Detail tiles including AQI and sun arc
    expect(screen.getByTestId('tile-uv')).toHaveTextContent('5');
    expect(screen.getByTestId('tile-wind')).toHaveTextContent('S | Gusts 14 mph');
    expect(screen.getByTestId('tile-humidity')).toHaveTextContent('58%');
    expect(screen.getByTestId('tile-pressure')).toHaveTextContent('1016');
    expect(screen.getByTestId('tile-visibility')).toHaveTextContent('10 mi');
    expect(screen.getByTestId('tile-precip')).toHaveTextContent('0.25 in');
    expect(screen.getByTestId('tile-aqi')).toHaveTextContent('42 AQI');
    expect(screen.getByTestId('sun-arc')).toBeInTheDocument();
    expect(screen.getByTestId('tile-moon')).toHaveTextContent('Waxing Crescent');
  });

  it('shows moon glyph at night, stale banner, alerts banner, and hides AQI when absent', async () => {
    const fc = makeForecast({
      stale: true,
      heads_up: [{ id: 'rain', kind: 'rain', title: 'Rain alert', body: 'Heavy rain at 3 PM', starts_at: T0 }],
      aqi: null,
    });
    fc.current.is_day = false;
    fc.current.icon = 'clear';
    server.use(http.get('/api/weather', () => HttpResponse.json(fc)));

    renderWeatherPage();

    expect(await screen.findByTestId('weather-stale-banner')).toHaveTextContent('Showing cached forecast');
    expect(screen.getByTestId('weather-alerts-banner')).toHaveTextContent('Rain alert');
    expect(screen.queryByTestId('tile-aqi')).not.toBeInTheDocument();
    expect(screen.getByTestId('weather-hero').querySelector('[data-testid="moon-phase-glyph"]')).toBeInTheDocument();
  });

  it('prevents horizontal page overflow on mobile (390px)', async () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 390 });
    server.use(http.get('/api/weather', () => HttpResponse.json(makeForecast())));
    renderWeatherPage();
    const page = await screen.findByTestId('weather-page');
    expect(page.className).toContain('overflow-x-hidden');
  });
});
