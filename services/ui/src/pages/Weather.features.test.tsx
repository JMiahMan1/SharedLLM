import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { server } from '../test/setup';
import { makeWeatherForecast } from '../test/weatherForecast';
import { renderWeatherPage } from '../test/weatherPage';

const auth = vi.hoisted(() => ({ role: 'user' }));
vi.mock('../context/AuthContext', () => ({ useAuth: () => auth }));

beforeEach(() => {
  auth.role = 'user';
});

/**
 * The feature-loss gate for docs/design/WEATHER_REDESIGN.md section 4.
 *
 * Each test names the inventory rows it covers and asserts that the person
 * can still see or do the thing on the rebuilt /weather page. Rows about the
 * backend, admin panels, widgets and other pages are unchanged in this phase
 * and are covered by their own suites; this file is the page's user-visible
 * half of the table.
 */
describe('Weather feature inventory (redesign section 4)', () => {
  it('keeps rows 1-9: current reading, condition, feels like, high/low, place, refresh, settings, scene, sun arc', async () => {
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())));
    renderWeatherPage();

    const hero = await screen.findByTestId('weather-hero');
    // 1: current temperature. 2: condition label and icon. 3: feels like.
    // 4: today high/low. 5: location name.
    expect(hero).toHaveTextContent('64°F');
    expect(hero).toHaveTextContent('Clear');
    expect(hero).toHaveTextContent('Feels like 63°F');
    expect(hero).toHaveTextContent('High 75° | Low 50°');
    expect(hero).toHaveTextContent('Franklin');
    expect(hero.querySelector('[data-testid="weather-scene"]')).toBeInTheDocument();
    // 6: refresh button. 7: settings link.
    expect(within(hero).getByRole('button', { name: 'Refresh forecast' })).toBeInTheDocument();
    expect(within(hero).getByRole('link', { name: 'Weather settings' })).toHaveAttribute('href', '/settings');
    // 8: the animated scene reports its phase and reduced-motion state.
    const scene = hero.querySelector('[data-testid="weather-scene"]');
    expect(scene).toHaveAttribute('data-scene-phase');
    expect(scene).toHaveAttribute('data-reduced-motion');
    // 9: sun arc and both times.
    const arc = screen.getByTestId('sun-arc');
    expect(arc).toHaveTextContent('6:30 AM');
    expect(arc).toHaveTextContent('5:15 PM');
  });

  it('keeps rows 10-19: stale notice, alerts, hints, 24 hours with sun markers, and the day list', async () => {
    const forecast = makeWeatherForecast({
      stale: true,
      heads_up: [{ id: 'rain', kind: 'rain', title: 'Rain alert', body: 'Heavy rain at 3 PM', starts_at: 0 }],
    });
    server.use(http.get('/api/weather', () => HttpResponse.json(forecast)));
    renderWeatherPage();

    // 10: stale data banner. 11: heads-up banner.
    expect(await screen.findByTestId('weather-stale-banner')).toHaveTextContent('Showing cached forecast');
    expect(screen.getByTestId('weather-alerts-banner')).toHaveTextContent('Rain alert');
    // 12: planning hints.
    expect(screen.getByTestId('weather-planning-hints')).toHaveTextContent('Rain likely 2 PM-4 PM.');
    // 13: 24-hour strip. 14: each hour has a time, icon, temperature and chance.
    const strip = screen.getByTestId('weather-hourly-strip');
    expect(within(strip).getAllByTestId(/^hour-\d+$/)).toHaveLength(24);
    const firstHour = within(strip).getAllByTestId(/^hour-\d+$/)[0];
    expect(firstHour).toHaveTextContent('6 AM');
    expect(firstHour).toHaveTextContent('55°');
    expect(firstHour.querySelector('svg')).toBeInTheDocument();
    expect(within(strip).getAllByTitle('Chance of precipitation').length).toBeGreaterThan(0);
    // 15: sunrise and sunset markers.
    expect(within(strip).getByTestId('hourly-sunrise-marker')).toBeInTheDocument();
    expect(within(strip).getByTestId('hourly-sunset-marker')).toBeInTheDocument();
    // 16: the day list shows a week by default and can expand to 10.
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(7);
    // 17: weekday, icon, chance, low and high. 18: the range bar.
    const row = screen.getByTestId('day-row-2026-11-03');
    expect(row).toHaveTextContent('Today');
    expect(row).toHaveTextContent('80%');
    expect(row).toHaveTextContent('50°');
    expect(row).toHaveTextContent('75°');
    expect(screen.getByTestId('day-range-2026-11-03').getAttribute('style')).toContain('width');
    // 19: tapping a day opens its hour-by-hour detail, sun and moon.
    fireEvent.click(row);
    const detail = await screen.findByTestId('day-detail-2026-11-03');
    expect(detail).toHaveTextContent('Hour by hour');
    expect(detail).toHaveTextContent('Sun and moon');
    expect(detail).toHaveTextContent('Waxing Crescent');
  });

  it('keeps rows 16 and 29: the list expands to the tenth day and every tile opens a sheet', async () => {
    const base = makeWeatherForecast();
    const extra = base.daily.slice(0, 3).map((day, index) => ({
      ...day,
      date: `2026-11-${String(10 + index).padStart(2, '0')}`,
      ts: day.ts + 7 * 86400,
    }));
    server.use(
      http.get('/api/weather', () =>
        HttpResponse.json({ ...base, daily: [...base.daily, ...extra], aqi: { us_aqi: 42, pm2_5: 8.4 } }),
      ),
    );
    renderWeatherPage();

    await screen.findByTestId('weather-hero');
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(7);
    fireEvent.click(screen.getByTestId('toggle-days'));
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(10);

    for (const key of ['uv', 'wind', 'humidity', 'pressure', 'visibility', 'precip', 'aqi', 'sun', 'moon']) {
      fireEvent.click(screen.getByTestId(`tile-${key}`));
      expect(await screen.findByTestId(`detail-${key}`)).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Close sheet' }));
    }
  });

  it('keeps rows 20-27: all detail readings, with AQI present', async () => {
    server.use(
      http.get('/api/weather', () =>
        HttpResponse.json(makeWeatherForecast({ aqi: { us_aqi: 42, pm2_5: 8.4 } })),
      ),
    );
    renderWeatherPage();

    expect(await screen.findByTestId('tile-uv')).toHaveTextContent('5');
    expect(screen.getByTestId('tile-uv')).toHaveTextContent('Moderate');
    expect(screen.getByTestId('tile-wind')).toHaveTextContent('7 mph');
    expect(screen.getByTestId('tile-wind')).toHaveTextContent('Gusts 14 mph');
    expect(screen.getByTestId('tile-humidity')).toHaveTextContent('58%');
    expect(screen.getByTestId('tile-humidity')).toHaveTextContent('Dew point 49°F');
    expect(screen.getByTestId('tile-pressure')).toHaveTextContent('1016 hPa');
    expect(screen.getByTestId('tile-visibility')).toHaveTextContent('10 mi');
    expect(screen.getByTestId('tile-precip')).toHaveTextContent('0.25 in');
    expect(screen.getByTestId('tile-aqi')).toHaveTextContent('42 AQI');
    expect(screen.getByTestId('tile-aqi')).toHaveTextContent('PM2.5 8.4 ug/m3');
    // 27 and 28: sunrise and sunset arc, moon phase and illumination.
    expect(within(screen.getByTestId('tile-sun')).getByTestId('sun-arc')).toBeInTheDocument();
    expect(screen.getByTestId('tile-moon')).toHaveTextContent('Waxing Crescent');
    expect(screen.getByTestId('tile-moon')).toHaveTextContent('% lit');
  });

  it('keeps rows 47-50: the settings route, units, and household or personal place', async () => {
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast({ personal: true }))));
    const { unmount } = renderWeatherPage();
    const hero = await screen.findByTestId('weather-hero');
    expect(within(hero).getByRole('link', { name: 'Weather settings' })).toHaveAttribute('href', '/settings');
    expect(hero).toHaveTextContent('My place');
    expect(hero).toHaveTextContent('°F');
    unmount();

    // The household default has its own label, and the household units apply.
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast({ personal: false }))));
    renderWeatherPage();
    const household = await screen.findByTestId('weather-hero');
    expect(household).toHaveTextContent('Household');
    expect(household).toHaveTextContent('°F');
  });

  it('keeps the reminders route and the admin energy line (rows 51-55 and 62)', async () => {
    server.use(
      http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())),
      http.get('/api/weather/energy', () =>
        HttpResponse.json({
          units: '°F',
          days: [],
          model: null,
          projection: [{ date: '2026-11-04', hdd: 2, cdd: 0, kwh: 20 }],
          insights: ['Yesterday: 34.0 kWh tracked.'],
        }),
      ),
    );
    const first = renderWeatherPage();
    // A person without alerts can still reach the reminders screen.
    expect(await screen.findByRole('link', { name: 'Weather reminders' })).toHaveAttribute('href', '/settings');
    expect(screen.queryByTestId('weather-energy')).not.toBeInTheDocument();
    first.unmount();

    // Admins get the same link into the admin panel and the energy line.
    auth.role = 'admin';
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())));
    renderWeatherPage();
    expect(await screen.findByRole('link', { name: 'Weather reminders' })).toHaveAttribute('href', '/admin');
    expect(await screen.findByTestId('weather-energy')).toHaveTextContent('Yesterday: 34.0 kWh tracked.');
  });
});
