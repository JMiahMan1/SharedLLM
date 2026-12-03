import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { server } from '../test/setup';
import { makeWeatherForecast, WEATHER_T0 } from '../test/weatherForecast';
import { renderWeatherPage } from '../test/weatherPage';

const auth = vi.hoisted(() => ({ role: 'user' }));
vi.mock('../context/AuthContext', () => ({ useAuth: () => auth }));

beforeEach(() => {
  auth.role = 'user';
});

describe('Weather page', () => {
  it('renders the hero, today plan and 24 hours, the week, and every detail tile', async () => {
    server.use(
      http.get('/api/weather', () =>
        HttpResponse.json(makeWeatherForecast({ aqi: { us_aqi: 42, pm2_5: 8.4 } })),
      ),
    );
    renderWeatherPage();

    const hero = await screen.findByTestId('weather-hero');
    expect(hero).toHaveTextContent('Franklin');
    expect(hero).toHaveTextContent('64°F');
    expect(hero).toHaveTextContent('Clear');
    expect(hero).toHaveTextContent('Feels like 63°F');
    expect(hero).toHaveTextContent('High 75° | Low 50°');
    expect(hero.querySelector('[data-testid="weather-scene"]')).toBeInTheDocument();

    expect(screen.getByTestId('weather-planning-hints')).toHaveTextContent('Rain likely 2 PM-4 PM.');
    expect(screen.getAllByText('Precip chance').length).toBeGreaterThanOrEqual(1);

    // The strip has 24 hours plus the sunrise and sunset in their real place.
    expect(screen.getAllByTestId(/^hour-\d+$/)).toHaveLength(24);
    expect(screen.getByTestId('hourly-sunrise-marker')).toBeInTheDocument();
    expect(screen.getByTestId('hourly-sunset-marker')).toBeInTheDocument();
    expect(screen.getAllByTitle('Chance of precipitation').length).toBeGreaterThan(0);

    // Seven days by default with a range bar each; tapping opens the day sheet.
    expect(screen.getAllByTestId(/^day-row-/)).toHaveLength(7);
    expect(screen.queryByTestId('toggle-days')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('day-row-2026-11-03'));
    const daySheet = await screen.findByTestId('day-detail-2026-11-03');
    expect(daySheet).toHaveTextContent('Waxing Crescent');
    expect(daySheet).toHaveTextContent('% lit');
    expect(daySheet).toHaveTextContent('80%');
    fireEvent.click(screen.getByRole('button', { name: 'Close sheet' }));

    // Every detail metric is present, including AQI and the sun arc.
    expect(screen.getByTestId('tile-uv')).toHaveTextContent('5');
    expect(screen.getByTestId('tile-uv')).toHaveTextContent('Moderate');
    expect(screen.getByTestId('tile-wind')).toHaveTextContent('S | Gusts 14 mph');
    expect(screen.getByTestId('tile-humidity')).toHaveTextContent('58%');
    expect(screen.getByTestId('tile-pressure')).toHaveTextContent('1016');
    expect(screen.getByTestId('tile-visibility')).toHaveTextContent('10 mi');
    expect(screen.getByTestId('tile-precip')).toHaveTextContent('0.25 in');
    expect(screen.getByTestId('tile-aqi')).toHaveTextContent('42 AQI');
    expect(screen.getByTestId('sun-arc')).toBeInTheDocument();
    expect(screen.getByTestId('tile-moon')).toHaveTextContent('Waxing Crescent');
  });

  it('opens a tile, an hour, and a day in the detail sheet and closes them', async () => {
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())));
    renderWeatherPage();

    await screen.findByTestId('weather-hero');
    fireEvent.click(screen.getByTestId('tile-uv'));
    const uv = await screen.findByTestId('detail-uv');
    expect(uv).toHaveTextContent('Today max');
    expect(screen.getByTestId('weather-detail-sheet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close sheet' }));
    expect(screen.queryByTestId('weather-detail-sheet')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId(`hour-${WEATHER_T0 + 3600}`));
    expect(await screen.findByTestId(`hour-detail-${WEATHER_T0 + 3600}`)).toHaveTextContent('Precip chance');
    fireEvent.click(screen.getByRole('button', { name: 'Close sheet' }));

    fireEvent.click(screen.getByTestId('day-row-2026-11-04'));
    expect(await screen.findByTestId('day-detail-2026-11-04')).toHaveTextContent('Hour by hour');
  });

  it('shows the stale and alerts banners, the moon at night, and hides AQI when absent', async () => {
    const forecast = makeWeatherForecast({
      stale: true,
      heads_up: [{ id: 'rain', kind: 'rain', title: 'Rain alert', body: 'Heavy rain at 3 PM', starts_at: 0 }],
      aqi: null,
    });
    forecast.current.is_day = false;
    server.use(http.get('/api/weather', () => HttpResponse.json(forecast)));

    renderWeatherPage();

    expect(await screen.findByTestId('weather-stale-banner')).toHaveTextContent('Showing cached forecast');
    expect(screen.getByTestId('weather-alerts-banner')).toHaveTextContent('Rain alert');
    expect(screen.getByTestId('weather-alerts-banner')).toHaveTextContent('Weather reminders');
    expect(screen.queryByTestId('tile-aqi')).not.toBeInTheDocument();
    expect(screen.getByTestId('weather-hero').querySelector('[data-testid="moon-phase-glyph"]')).toBeInTheDocument();
  });

  it('opens and closes official alert deep links and active alert buttons', async () => {
    server.use(
      http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())),
      http.get('/api/weather/alerts', () => HttpResponse.json({ items: [{
        id: 'storm-1',
        event: 'Severe Thunderstorm Warning',
        severity: 'Severe',
        urgency: 'Immediate',
        headline: 'Severe thunderstorm warning for Franklin',
        description: 'Damaging wind and heavy rain are approaching Franklin.',
        instruction: 'Move indoors and stay away from windows.',
        area: 'Williamson County',
        onset: WEATHER_T0,
        ends: WEATHER_T0 + 7200,
        title: 'Severe thunderstorm warning',
        body: 'Damaging wind and heavy rain are possible.',
        cancelled: false,
        link: '/weather?alert=storm-1',
      }] })),
    );
    renderWeatherPage('/weather?alert=storm-1');

    const detail = await screen.findByTestId('weather-alert-detail');
    expect(await within(detail).findByText('Move indoors and stay away from windows.')).toBeInTheDocument();
    expect(detail).toHaveTextContent('Williamson County');
    fireEvent.click(screen.getByRole('button', { name: 'Close alert details' }));
    expect(screen.queryByTestId('weather-alert-detail')).not.toBeInTheDocument();

    const activeAlerts = await screen.findByTestId('weather-active-alerts');
    fireEvent.click(within(activeAlerts).getByRole('button', { name: /Severe thunderstorm warning/ }));
    expect(await screen.findByTestId('weather-alert-detail')).toHaveTextContent('Damaging wind and heavy rain');
  });

  it('shows the weather and energy line to admins', async () => {
    auth.role = 'admin';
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
    renderWeatherPage();
    expect(await screen.findByTestId('weather-energy')).toHaveTextContent('Yesterday: 34.0 kWh tracked.');
  });

  it('keeps the hidden overflow guard on the page', async () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 390 });
    server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())));
    renderWeatherPage();
    const page = await screen.findByTestId('weather-page');
    expect(page.className).toContain('overflow-x-hidden');
  });

  describe('responsive layouts', () => {
    const realMatchMedia = window.matchMedia;

    function matchMediaFor(width: number) {
      return ((query: string) => {
        const min = Number(query.match(/min-width:\s*(\d+)px/)?.[1]);
        if (min != null) {
          return {
            matches: width >= min,
            media: query,
            addEventListener: vi.fn(),
            removeEventListener: vi.fn(),
            dispatchEvent: vi.fn(),
            onchange: null,
          };
        }
        return { matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(), onchange: null };
      }) as unknown as typeof window.matchMedia;
    }

    afterEach(() => {
      Object.defineProperty(window, 'matchMedia', { value: realMatchMedia, configurable: true, writable: true });
    });

    it('opens the detail sheet as a side panel on desktop (>=900px)', async () => {
      Object.defineProperty(window, 'matchMedia', { value: matchMediaFor(1440), configurable: true, writable: true });
      server.use(
        http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast({ aqi: { us_aqi: 42, pm2_5: 8.4 } })))
      );
      renderWeatherPage();
      await screen.findByTestId('weather-hero');
      const uv = screen.getByTestId('tile-uv');
      uv.focus();
      fireEvent.click(uv);
      const sheet = await screen.findByTestId('weather-detail-sheet');
      expect(sheet).toHaveAttribute('role', 'dialog');
      expect(screen.getByRole('button', { name: 'Close sheet' })).toHaveFocus();
      expect(document.body.style.overflow).toBe('hidden');
      fireEvent.keyDown(document, { key: 'Escape' });
      expect(screen.queryByTestId('weather-detail-sheet')).not.toBeInTheDocument();
      expect(document.body.style.overflow).toBe('');
      expect(uv).toHaveFocus();
    });

    it('constrains the hero to a readable width on desktop', async () => {
      Object.defineProperty(window, 'matchMedia', { value: matchMediaFor(1440), configurable: true, writable: true });
      server.use(http.get('/api/weather', () => HttpResponse.json(makeWeatherForecast())));
      renderWeatherPage();
      const hero = await screen.findByTestId('weather-hero');
      expect(hero).toHaveClass('max-w-[720px]');
    });
  });
});
