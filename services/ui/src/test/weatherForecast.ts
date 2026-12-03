import type { WeatherResponse } from '../lib/weather';

export const WEATHER_T0 = Date.UTC(2026, 10, 3, 12) / 1000; // 6 AM at UTC-6
export const WEATHER_DAY0 = Date.UTC(2026, 10, 3, 6) / 1000; // midnight UTC-6

/** A week of plausible forecast data with 48 hours behind it. */
export function makeWeatherForecast(overrides: Partial<WeatherResponse> = {}): WeatherResponse {
  const daily = Array.from({ length: 7 }, (_, i) => ({
    date: `2026-11-${String(3 + i).padStart(2, '0')}`,
    ts: WEATHER_DAY0 + i * 86400,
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
    daylight: 38700,
    moon_phase: i === 3 ? 'Full Moon' : 'Waxing Crescent',
    moon_illumination: i === 3 ? 100 : 24.5,
    moon_age_days: 4.2 + i,
    hints: i === 0 ? ['Rain likely 2 PM-4 PM.', 'Best outdoor window 9 AM-1 PM.'] : ['Clear sky.'],
  }));

  const hourly = Array.from({ length: 48 }, (_, i) => ({
    time: '',
    ts: WEATHER_T0 + i * 3600,
    temp: 55 + (i % 14),
    precip_prob: i === 8 ? 80 : 5,
    precip: i === 8 ? 0.2 : 0,
    snow: 0,
    code: i === 8 ? 63 : 0,
    label: i === 8 ? 'Rain' : 'Clear',
    icon: (i === 8 ? 'rain' : 'clear') as WeatherResponse['current']['icon'],
    wind: 6 + (i % 4),
    gust: 12 + (i % 6),
    uv: i >= 6 && i <= 12 ? 7 : 1,
    humidity: 55 + (i % 10),
    feels_like: 54 + (i % 14),
    wind_dir: 180,
    is_day: i >= 1 && i <= 11 ? 1 : 0,
    visibility: 16100,
    dew_point: 49,
    surface_pressure: 1016,
  }));

  return {
    source: 'open-meteo',
    location: { name: 'Franklin', latitude: 35.9, longitude: -86.8 },
    timezone: 'America/Chicago',
    utc_offset_seconds: -6 * 3600,
    units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
    current: {
      ts: WEATHER_T0 + 3600,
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
    fetched_at: WEATHER_T0,
    heads_up: [],
    hints: ['Rain likely 2 PM-4 PM.', 'Best outdoor window 9 AM-1 PM.'],
    ...overrides,
  };
}
