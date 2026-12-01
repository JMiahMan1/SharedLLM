import { describe, expect, it } from 'vitest';
import { Cloud, CloudRain, Moon, Sun } from 'lucide-react';
import {
  cleanReminder, convertThreshold, dayLabel, hourLabel, inUnits, parseLocation, parseReminders, removeReminder, unitSuffix, upsertReminder,
  weatherIcon, type WeatherReminder, type WeatherResponse,
} from './weather';

describe('weather reminders setting', () => {
  it('keeps valid rules and drops the rest', () => {
    const rules = parseReminders(JSON.stringify([
      { id: 'Hay', kind: 'rain', title: ' Cover the hay ', people: [' Alex ', ''], threshold: '70' },
      { kind: 'tornado', title: 'nope' },
      'junk',
      { id: 'hay', kind: 'wind' },
      { id: 'pipes', kind: 'freeze', location: { name: 'Barn', latitude: '36.1', longitude: -86.7 }, enabled: false },
    ]));
    expect(rules).toEqual([
      { id: 'hay', kind: 'rain', title: 'Cover the hay', people: ['alex'], threshold: 70 },
      {
        id: 'pipes', kind: 'freeze', title: 'Freeze coming', people: [],
        location: { name: 'Barn', latitude: 36.1, longitude: -86.7 }, enabled: false,
      },
    ]);
    expect(parseReminders('not json')).toEqual([]);
    expect(parseReminders(undefined)).toEqual([]);
  });

  it('cleans, upserts by id and removes', () => {
    const rule: WeatherReminder = { id: 'hay', kind: 'rain', title: '', people: [], hours: 99, note: '  ' };
    expect(cleanReminder(rule)).toEqual({ id: 'hay', kind: 'rain', title: 'Rain on the way', people: [], hours: 48 });
    const list = upsertReminder([], rule);
    const edited = upsertReminder(list, { ...rule, title: 'Cover the hay' });
    expect(edited).toHaveLength(1);
    expect(edited[0].title).toBe('Cover the hay');
    expect(removeReminder(edited, 'hay')).toEqual([]);
  });

  it('reads a location only when it is a real place', () => {
    expect(parseLocation('{"latitude": 36, "longitude": -86.8}')).toEqual({ latitude: 36, longitude: -86.8 });
    expect(parseLocation({ latitude: 91, longitude: 0 })).toBeNull();
    expect(parseLocation('')).toBeNull();
  });
});

describe('weather wording', () => {
  it('labels hours in the forecast zone and days by weekday', () => {
    // 21:00 UTC is 3 PM at UTC-6, whatever zone the test runs in.
    expect(hourLabel(Date.UTC(2026, 10, 3, 21) / 1000, -6 * 3600)).toBe('3 PM');
    expect(hourLabel(Date.UTC(2026, 10, 3, 6) / 1000, -6 * 3600)).toBe('12 AM');
    expect(dayLabel('2026-11-03', 0)).toBe('Today');
    expect(dayLabel('2026-11-04', 1)).toMatch(/Wed/);
  });

  it('picks icons, with a moon for a clear night', () => {
    expect(weatherIcon('clear')).toBe(Sun);
    expect(weatherIcon('clear', false)).toBe(Moon);
    expect(weatherIcon('rain')).toBe(CloudRain);
    expect(weatherIcon('unknown')).toBe(Cloud);
  });
});

describe('weather integrations', () => {
  it('keeps only actions the server will run', async () => {
    const { parseActions } = await import('./weather');
    expect(parseActions([
      { type: 'ha_service', service: 'Cover.Close_Cover', entity_id: 'cover.barn_door' },
      { type: 'ha_service', service: 'close the door' },
      { type: 'call', service: 'geo', path: '/api/hooks/weather' },
      { type: 'call', service: 'geo', path: 'http://evil.example/' },
      { type: 'call', service: 'geo', path: '/a/../b' },
      { type: 'shell', command: 'rm -rf /' },
    ])).toEqual([
      { type: 'ha_service', service: 'cover.close_cover', entity_id: 'cover.barn_door' },
      { type: 'call', service: 'geo', path: '/api/hooks/weather', method: 'POST' },
    ]);
  });

  it('reads sensor metrics and hooks, and names metrics from labels', async () => {
    const { metricName, parseHooks, parseSensorMetrics } = await import('./weather');
    expect(metricName('Solar panels')).toBe('solar_panels');
    expect(metricName('2nd barn')).toBe('m_2nd_barn');
    expect(parseSensorMetrics(JSON.stringify([
      { name: 'solar', label: 'Solar', entity_id: 'sensor.solar', mode: 'power' },
      { name: 'Bad', entity_id: 'sensor.x', mode: 'power' },
      { name: 'x', entity_id: 'sensor.x', mode: 'vibes' },
    ]))).toEqual([{ name: 'solar', label: 'Solar', entity_id: 'sensor.solar', mode: 'power' }]);
    expect(parseHooks(JSON.stringify([
      { id: 'a', events: ['alert.started', 'nope'], service: 'geo', path: '/h' },
      { events: [], service: 'geo', path: '/h' },
    ]))).toEqual([{ id: 'a', events: ['alert.started'], service: 'geo', path: '/h', method: 'POST', filter: { kinds: [], rules: [] } }]);
  });
});

describe('reminder thresholds across units', () => {
  it('converts each measure and leaves percentages alone', () => {
    expect(convertThreshold('temp', 32, 'imperial', 'metric')).toBe(0);
    expect(convertThreshold('temp', 35, 'metric', 'imperial')).toBe(95);
    expect(convertThreshold('wind', 65, 'metric', 'imperial')).toBe(40.4);
    expect(convertThreshold('snow', 1, 'imperial', 'metric')).toBe(2.5);
    expect(convertThreshold('percent', 60, 'imperial', 'metric')).toBe(60);
    expect(unitSuffix('snow', 'metric')).toBe('cm');
  });

  it('shows a rule in the household units and stamps the units it is saved in', () => {
    const rule = { id: 'p', kind: 'freeze' as const, title: '', people: [], threshold: 32, units: 'imperial' as const };
    expect(inUnits(rule, 'metric')).toMatchObject({ threshold: 0, units: 'metric' });
    expect(inUnits({ ...rule, units: undefined }, 'metric')).toMatchObject({ threshold: 32, units: 'metric' });
    expect(cleanReminder(inUnits(rule, 'metric')).units).toBe('metric');
    expect(parseReminders(JSON.stringify([{ id: 'p', kind: 'freeze', units: 'metric', threshold: 0 }]))[0].units).toBe('metric');
  });
});

describe('sceneFor', () => {
  const offset = -6 * 3600;
  // 2026-11-03 06:30 local -> 12:30 UTC; 17:30 local -> 23:30 UTC
  const sunriseTs = Date.UTC(2026, 10, 3, 12, 30) / 1000;
  const sunsetTs = Date.UTC(2026, 10, 3, 23, 30) / 1000;
  const noonTs = (sunriseTs + sunsetTs) / 2;

  function makeForecast(overrides: {
    icon?: WeatherResponse['current']['icon'];
    is_day?: boolean;
    cloud?: number | null;
    precip?: number | null;
    wind?: number | null;
    visibility?: number | null;
    code?: number | null;
    moon_phase?: string;
    moon_illumination?: number;
  } = {}): WeatherResponse {
    return {
      source: 'open-meteo',
      location: { name: 'Home', latitude: 36, longitude: -86.8 },
      timezone: 'America/Chicago',
      utc_offset_seconds: offset,
      units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
      current: {
        ts: noonTs,
        temp: 68,
        feels_like: 68,
        humidity: 50,
        precip: overrides.precip ?? 0,
        code: overrides.code ?? 0,
        label: 'Clear',
        icon: overrides.icon ?? 'clear',
        wind: overrides.wind ?? 8,
        gust: 14,
        is_day: overrides.is_day ?? true,
        cloud: overrides.cloud,
        visibility: overrides.visibility,
        moon_phase: overrides.moon_phase ?? 'Waxing Gibbous',
        moon_illumination: overrides.moon_illumination ?? 72,
      },
      hourly: [],
      daily: [
        {
          date: '2026-11-03',
          ts: sunriseTs,
          high: 74,
          low: 50,
          precip: 0,
          precip_prob: 10,
          snow: 0,
          gust: 14,
          code: 0,
          label: 'Clear',
          icon: overrides.icon ?? 'clear',
          sunrise: '2026-11-03T06:30',
          sunset: '2026-11-03T17:30',
          moon_phase: overrides.moon_phase ?? 'Waxing Gibbous',
          moon_illumination: overrides.moon_illumination ?? 72,
          moon_age_days: 10,
        },
      ],
      fetched_at: noonTs,
    };
  }

  it('derives clear day noon with centered sun and no clouds or stars', async () => {
    const { sceneFor } = await import('./weather');
    const scene = sceneFor(makeForecast({ icon: 'clear', cloud: 0 }), noonTs);
    expect(scene.phase).toBe('day');
    expect(scene.celestial.body).toBe('sun');
    expect(scene.celestial.position).toBeCloseTo(0.5, 2);
    expect(scene.stars.visible).toBe(false);
    expect(scene.clouds.count).toBe(0);
    expect(scene.precipitation.kind).toBe('none');
  });

  it('derives clear night with moon phase and visible stars', async () => {
    const { sceneFor } = await import('./weather');
    const midnightTs = sunsetTs + 6 * 3600;
    const scene = sceneFor(
      makeForecast({ icon: 'clear', is_day: false, cloud: 10, moon_phase: 'Waning Crescent', moon_illumination: 22 }),
      midnightTs,
    );
    expect(scene.phase).toBe('night');
    expect(scene.celestial.body).toBe('moon');
    expect(scene.celestial.moon.phase).toBe('Waning Crescent');
    expect(scene.celestial.moon.illumination).toBe(22);
    expect(scene.stars.visible).toBe(true);
    expect(scene.stars.opacity).toBeGreaterThan(0.5);
  });

  it('blends dawn and dusk smoothly near sunrise and sunset', async () => {
    const { sceneFor } = await import('./weather');
    const dawn = sceneFor(makeForecast({ icon: 'clear' }), sunriseTs + 900);
    expect(dawn.phase).toBe('dawn');
    expect(dawn.twilightWeight).toBeCloseTo(0.75, 2);

    const dusk = sceneFor(makeForecast({ icon: 'clear' }), sunsetTs - 1800);
    expect(dusk.phase).toBe('dusk');
    expect(dusk.twilightWeight).toBeCloseTo(0.5, 2);
  });

  it('handles overcast, heavy rain, snow, thunderstorm, and fog', async () => {
    const { sceneFor } = await import('./weather');

    const overcast = sceneFor(makeForecast({ icon: 'cloudy', cloud: 95 }), noonTs);
    expect(overcast.clouds.count).toBe(6);
    expect(overcast.clouds.opacity).toBeGreaterThan(0.8);

    const rain = sceneFor(makeForecast({ icon: 'rain', precip: 0.3 }), noonTs);
    expect(rain.precipitation.kind).toBe('rain');
    expect(rain.precipitation.intensity).toBe(1);

    const snow = sceneFor(makeForecast({ icon: 'snow', precip: 0.12 }), noonTs);
    expect(snow.precipitation.kind).toBe('snow');
    expect(snow.precipitation.intensity).toBeGreaterThan(0.4);

    const storm = sceneFor(makeForecast({ icon: 'storm', code: 95, precip: 0.4 }), noonTs);
    expect(storm.thunder.active).toBe(true);
    expect(storm.clouds.stormy).toBe(true);
    expect(storm.precipitation.kind).toBe('rain');

    const fog = sceneFor(makeForecast({ icon: 'fog', visibility: 400 }), noonTs);
    expect(fog.fog.active).toBe(true);
    expect(fog.fog.opacity).toBeGreaterThan(0.5);
  });
});
