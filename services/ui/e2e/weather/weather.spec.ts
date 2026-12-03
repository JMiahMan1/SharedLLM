/**
 * Weather across form factors (docs/WEATHER.md), hermetic: every API call is
 * mocked, nothing reaches a server.
 *
 * Each viewport (a small phone, a Pixel, an iPad both ways, a desktop) is
 * checked on the dashboard (the widget at every size, and the Climate
 * widget's outdoor badge), the calendar (every view), Settings and Admin,
 * and again with the weather service broken (5xx, not set up, timing out,
 * no forecast days). The rules are the same everywhere: no horizontal page
 * scroll, no widget card wider than its cell, no "Widget failed", no page
 * error, and no other part of the page affected when weather is away.
 *
 * Runs once (desktop project or a local config); it sweeps its own viewports.
 */
import { expect, test, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';
import { shotPath } from '../fixtures/climateMocks';
import { INTEGRATIONS_STATUS_PATH, integrationsStatus } from '../fixtures/serverCalls';

type Scenario = 'ok' | 'error' | 'unset' | 'slow' | 'empty';
type Size = 'small' | 'medium' | 'wide' | 'tall';

const VIEWPORTS = [
  { name: 'phone-390', width: 390, height: 844, mobile: true },
  { name: 'pixel-412', width: 412, height: 915, mobile: true },
  { name: 'ipad-768', width: 768, height: 1024, mobile: true },
  { name: 'desktop-1024', width: 1024, height: 768, mobile: false },
  { name: 'ipad-1180', width: 1180, height: 820, mobile: true },
  { name: 'desktop-1440', width: 1440, height: 900, mobile: false },
];

const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

function forecast() {
  const now = Date.now() / 1000;
  const hour = now - (now % 3600);
  const icons = ['clear', 'partly_cloudy', 'rain', 'storm', 'snow', 'cloudy', 'drizzle'] as const;
  const labels = ['Clear', 'Partly cloudy', 'Rain', 'Thunderstorm', 'Snow', 'Overcast', 'Drizzle'];
  return {
    source: 'open-meteo',
    location: { name: 'Home', latitude: 36, longitude: -86.8 },
    timezone: 'America/Chicago',
    utc_offset_seconds: -new Date().getTimezoneOffset() * 60,
    units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
    current: { ts: now, temp: 61.4, feels_like: 59, humidity: 83, precip: 0, code: 2, label: 'Partly cloudy',
      icon: 'partly_cloudy', wind: 4, gust: 16, is_day: true, wind_dir: 180, uv: 5, pressure: 1016,
      visibility: 16093, dew_point: 49 },
    hourly: Array.from({ length: 48 }, (_, i) => ({
      time: '', ts: hour + i * 3600, temp: 55 + (i % 12), precip_prob: i % 7 === 3 ? 85 : 10, precip: 0, snow: 0,
      code: 1, label: i % 7 === 3 ? 'Rain' : 'Mostly clear', icon: i % 7 === 3 ? 'rain' : 'clear', wind: 5, gust: 12,
      humidity: 70 + (i % 10), uv: i % 24 < 7 || i % 24 > 18 ? 0 : 4, visibility: 16093, dew_point: 48,
      is_day: (() => { const h = new Date((hour + i * 3600) * 1000).getHours(); return h >= 7 && h < 19; })(),
    })),
    daily: Array.from({ length: 10 }, (_, i) => {
      const d = new Date();
      d.setDate(d.getDate() + i);
      return { date: ymd(d), ts: 0, high: 78 - i * 3, low: 57 - i * 4, precip: i === 2 ? 0.7 : 0,
        precip_prob: i === 2 ? 82 : 5, snow: 0, gust: 20, code: 0, label: labels[i % labels.length],
        icon: icons[i % icons.length], sunrise: `${ymd(d)}T06:42`, sunset: `${ymd(d)}T21:18`,
        daylight: 52560, uv_max: 5, precip_hours: i === 2 ? 3 : 0,
        moon_phase: i === 0 ? 'Waxing Crescent' : 'Waxing Gibbous', moon_illumination: 38 + i * 3,
        moon_age_days: 4.2 + i };
    }),
    fetched_at: now,
    personal: false,
    heads_up: [
      { id: 'hay', kind: 'rain', title: 'Cover the hay', body: 'Barn: Rain likely from 3 PM (85% chance, about 0.40 in). Tarps are in the barn.', starts_at: now },
      { id: 'pipes', kind: 'freeze', title: 'Drip the taps', body: 'Down to 29°F around 5 AM tomorrow.', starts_at: now + 3600 },
    ],
  };
}

const ALERT = {
  id: 'storm-1',
  event: 'Severe Thunderstorm Warning',
  severity: 'Severe',
  urgency: 'Immediate',
  headline: 'Severe thunderstorm warning for the home area',
  description: 'A severe thunderstorm is approaching the home area with damaging wind and heavy rain.',
  instruction: 'Move indoors and stay away from windows until the storm passes.',
  area: 'Northern Williamson County and Davidson County',
  onset: Math.floor(Date.now() / 1000) - 3600,
  ends: Math.floor(Date.now() / 1000) + 14400,
  title: 'Severe thunderstorm warning',
  body: 'Damaging wind and heavy rain are possible.',
  cancelled: false,
  link: '/weather?alert=storm-1',
};

const ENERGY = {
  units: '°F', days: [], model: { baseline_kwh: 10, kwh_per_degree_day: 0.8, r2: 0.9, days: 12 },
  insights: ['Yesterday: 34.0 kWh tracked, heat ran 6.0 h, outside averaged 35°F.',
    'Tracked energy: about 0.80 kWh per degree-day of heating or cooling, on top of 10.0 kWh a day (12 days, r² 0.9).'],
  projection: Array.from({ length: 7 }, (_, i) => ({ date: ymd(new Date(Date.now() + i * 86400000)), kwh: 20 + i })),
};

const WIDGETS = ['weather', 'climate', 'energy_insights', 'ambient_timer', 'quick_notes', 'active_media', 'chores_progress',
  'upcoming_events', 'quick_assistant', 'device_control', 'workspaces', 'health_activity', 'health_today', 'presence',
  'bible_daily', 'recommendations'];

async function mockAll(page: Page, scenario: Scenario, size: Size = 'medium') {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  if (scenario === 'ok') {
    page.on('console', (message) => {
      const text = message.text();
      // Background polling can be cancelled while a dashboard test navigates away.
      if (message.type() === 'error' && !text.includes('[API] Response error: canceled')) {
        errors.push(`console: ${text}`);
      }
    });
  }

  const catchAll = async (route: Route) => {
    const req = route.request();
    if (req.method() !== 'GET') return route.fulfill({ json: { status: 'SUCCESS', message: 'e2e' } });
    const p = new URL(req.url()).pathname;
    if (/\/api\/(health|info)\b/.test(p)) return route.fulfill({ json: { status: 'ok', version: 'e2e', git_sha: 'e2e' } });
    if (/\/api\/(config|calendar\/settings)\b/.test(p)) return route.fulfill({ json: { status: 'SUCCESS', settings: {}, config: {} } });
    // Hub widgets (Climate, devices, energy) mount only when a home hub is reported on:
    // an empty body here silently removed the Climate widget from the dashboard.
    if (p === INTEGRATIONS_STATUS_PATH) return route.fulfill({ json: integrationsStatus() });
    if (p === '/api/users/security/sign-in-reset/last') return route.fulfill({ json: null });
    if (/\/api\/telemetry\//.test(p)) return route.fulfill({ json: { notifications: [], jobs: [] } });
    return route.fulfill({ json: [] });
  };
  await page.route((u: URL) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/execute/') || u.pathname === '/health', catchAll);

  await page.route('**/api/widgets/settings', (route) => route.fulfill({ json: {
    widgets: WIDGETS.map((key, i) => ({
      widget_key: key, visibility: key === 'weather' || key === 'climate' ? 'visible' : 'hidden', order_index: i,
      size: key === 'weather' ? size : 'medium', is_pinned: false, sort_mode: null, pinned_devices: [],
      config: key === 'climate' ? { devices: ['climate.hall'] } : {}, updated_at: 0,
    })),
    quick_assistant_enabled: false,
  } }));
  await page.route('**/execute/entity/search', (route) => route.fulfill({ json: { status: 'ok', result: [{
    entity_id: 'climate.hall', friendly_name: 'Hall', state: 'heat', domain: 'climate', last_updated: new Date().toISOString(),
    attributes: { hvac_mode: 'heat', hvac_action: 'heating', current_temperature: 68, temperature: 70, hvac_modes: ['off', 'heat'],
      min_temp: 50, max_temp: 90 },
  }] } }));
  await page.route('**/api/communication/calendar/events**', (route) => {
    const at = new Date();
    at.setHours(15, 0, 0, 0);
    return route.fulfill({ json: { status: 'SUCCESS', detail: { integrations: [] }, events: [
      { id: 'e1', summary: 'Feed store run', start_time: at.toISOString(), end_time: new Date(at.getTime() + 3600e3).toISOString(), calendar: 'family' },
    ] } });
  });

  // Weather itself, by scenario.
  await page.route('**/api/weather', (route) => {
    if (scenario === 'ok') return route.fulfill({ json: forecast() });
    if (scenario === 'empty') return route.fulfill({ json: { ...forecast(), hourly: [], daily: [], heads_up: [] } });
    if (scenario === 'unset') return route.fulfill({ status: 404, json: { detail: 'No home location' } });
    if (scenario === 'slow') return new Promise<void>(() => { /* never answers */ });
    return route.fulfill({ status: 502, json: { detail: 'The weather service did not answer' } });
  });
  await page.route('**/api/weather/alerts', (route) =>
    route.fulfill({ json: { items: scenario === 'ok' ? [ALERT] : [] } }));
  await page.route('**/api/weather/energy**', (route) =>
    scenario === 'ok' ? route.fulfill({ json: ENERGY }) : route.fulfill({ status: 502, json: {} }));
  await page.route('**/api/weather/integrations', (route) => scenario === 'ok'
    ? route.fulfill({ json: { events: ['forecast.updated', 'condition.changed', 'alert.started', 'day.completed'],
      services: ['execution', 'geo', 'health', 'identity', 'telemetry'], metric_modes: [], metric_aggs: [], kinds: [],
      stream: 'weather:events', metrics: [{ name: 'eggs', label: 'Eggs', unit: 'eggs', agg: 'sum', source: 'pushed' }] } })
    : route.fulfill({ status: 502, json: {} }));
  await page.route('**/api/weather/correlations**', (route) => scenario === 'ok'
    ? route.fulfill({ json: { units: '°F', today: '', insights: ENERGY.insights, metrics: [{ name: 'energy_kwh', label: 'Tracked energy', days: 12 }] } })
    : route.fulfill({ status: 502, json: {} }));
  await page.route('**/api/users/me/weather', (route) => scenario === 'ok'
    ? route.fulfill({ json: { status: 'SUCCESS', location: null, units: null } })
    : route.fulfill({ status: 502, json: {} }));
  await page.route('**/api/settings', (route) => route.fulfill({ json: [
    { key: 'weather_reminders', value: JSON.stringify([
      { id: 'hay', kind: 'rain', title: 'Cover the hay', note: 'Tarps are in the barn.', people: ['alex'],
        location: { name: 'Barn', latitude: 36.1, longitude: -86.7 } },
      { id: 'barn', kind: 'rain', title: 'Close the barn door', notify: false,
        actions: [{ type: 'ha_service', service: 'cover.close_cover', entity_id: 'cover.barn_door' }] },
    ]) },
    { key: 'weather_units', value: 'imperial' }, { key: 'weather_location', value: '' },
    { key: 'weather_metrics', value: JSON.stringify([{ name: 'solar', label: 'Solar', entity_id: 'sensor.solar_power', mode: 'power' }]) },
    { key: 'weather_hooks', value: JSON.stringify([{ id: 'h', events: ['alert.started'], service: 'geo', path: '/api/hooks/weather' }]) },
  ] }));
  await seedAuth(page);
  return errors;
}

/** Page-level layout facts that must hold at every width. */
async function layout(page: Page) {
  return page.evaluate(() => {
    const doc = document.documentElement;
    const cards = Array.from(document.querySelectorAll<HTMLElement>(
      '[data-testid="weather-widget"], [data-testid="weather-settings"], [data-testid="weather-reminders"], [data-testid="weather-integrations"]'));
    return {
      pageOverflow: doc.scrollWidth - doc.clientWidth,
      cardOverflow: cards.map((c) => ({ id: c.dataset.testid, over: c.scrollWidth - c.clientWidth }))
        .filter((c) => c.over > 1),
      widgetFailed: document.body.innerText.includes('Widget failed'),
    };
  });
}

test.describe('weather across form factors', () => {
  test.beforeEach(({ browserName }, testInfo) => {
    void browserName;
    // One run is enough: this spec sweeps its own viewports.
    test.skip(!!testInfo.project.name && testInfo.project.name !== 'hermetic-desktop', 'runs in one project');
  });

  for (const vp of VIEWPORTS) {
    test.describe(vp.name, () => {
      test.use({ viewport: { width: vp.width, height: vp.height }, isMobile: vp.mobile, hasTouch: vp.mobile });

      for (const size of ['small', 'medium', 'wide', 'tall'] as Size[]) {
        test(`dashboard widget ${size}`, async ({ page }) => {
          const errors = await mockAll(page, 'ok', size);
          await page.goto('/');
          const widget = page.getByTestId('weather-widget');
          await expect(widget).toBeVisible();
          await expect(page.getByTestId('weather-now')).toHaveText('61°F');
          if (size !== 'small') {
            await expect(page.getByTestId('weather-heads-up')).toContainText('Cover the hay');
            const strip = page.getByRole('list', { name: 'Next 12 hours' });
            await expect(strip).toBeVisible();
            expect(await strip.evaluate((el) => getComputedStyle(el).touchAction)).toContain('pan-x');
          }
          if (size === 'wide' || size === 'tall') await expect(page.getByRole('list', { name: 'This week' })).toBeVisible();
          if (size === 'tall') await expect(page.getByTestId('weather-energy')).toContainText('kWh');
          await expect(page.getByTestId('climate-outdoor')).toHaveText('Out 61°');
          const facts = await layout(page);
          expect(facts.pageOverflow, 'page scrolls sideways').toBeLessThanOrEqual(1);
          expect(facts.cardOverflow).toEqual([]);
          expect(facts.widgetFailed).toBe(false);
          expect(errors).toEqual([]);
          await widget.screenshot({ path: shotPath(`weather-${vp.name}-widget-${size}`) });
        });
      }

      for (const scenario of ['error', 'unset', 'slow', 'empty'] as Scenario[]) {
        test(`dashboard and calendar stay intact when weather is ${scenario}`, async ({ page }) => {
          const errors = await mockAll(page, scenario);
          await page.goto('/');
          // The Climate widget is unaffected: no badge, controls still there.
          await expect(page.getByText('Hall').first()).toBeVisible();
          // No forecast, no badge ("empty" still has a current reading, so it keeps one).
          if (scenario !== 'empty') await expect(page.getByTestId('climate-outdoor')).toHaveCount(0);
          if (scenario === 'error' || scenario === 'unset') {
            await expect(page.getByTestId('weather-widget').or(page.getByRole('status').filter({ hasText: /forecast/ })).first())
              .toBeVisible({ timeout: 20_000 });
          }
          let facts = await layout(page);
          expect(facts.pageOverflow).toBeLessThanOrEqual(1);
          expect(facts.widgetFailed).toBe(false);
          await page.screenshot({ path: shotPath(`weather-${vp.name}-dashboard-${scenario}`) });

          await page.goto('/calendar');
          await expect(page.getByText('Feed store run').first()).toBeVisible();
          await expect(page.getByTestId('day-weather')).toHaveCount(0);
          facts = await layout(page);
          expect(facts.pageOverflow).toBeLessThanOrEqual(1);
          expect(errors).toEqual([]);
        });
      }

      test('calendar shows each day\'s weather in every view', async ({ page }) => {
        const errors = await mockAll(page, 'ok');
        await page.goto('/calendar');
        await expect(page.getByText('Feed store run').first()).toBeVisible();
        for (const view of ['Agenda', 'Week', 'Month', 'Day']) {
          await page.getByRole('button', { name: view, exact: true }).first().click();
          await expect(page.getByTestId('day-weather').first()).toBeVisible();
          const facts = await layout(page);
          expect(facts.pageOverflow, `${view} scrolls sideways`).toBeLessThanOrEqual(1);
          // Nothing the weather adds spills out of the cell it sits in.
          const spill = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('[data-testid="day-weather"]'))
            .filter((el) => {
              const b = el.getBoundingClientRect();
              const host = el.closest('button, [class*="rounded"]') as HTMLElement | null;
              if (!host || !b.width) return false;
              const h = host.getBoundingClientRect();
              return b.right > h.right + 1 || b.left < h.left - 1;
            }).length);
          expect(spill, `${view}: weather spills out of its day`).toBe(0);
          await page.screenshot({ path: shotPath(`weather-${vp.name}-calendar-${view.toLowerCase()}`) });
        }
        await page.getByRole('button', { name: 'Day', exact: true }).first().click();
        await expect(page.getByTestId('day-weather').first()).toContainText('Clear');
        expect(errors).toEqual([]);
      });

      test('weather page: phone-first layout, sheets and tap targets', async ({ page }) => {
        const errors = await mockAll(page, 'ok');
        await page.goto('/weather');
        const pageEl = page.getByTestId('weather-page');
        await expect(pageEl).toBeVisible();
        await expect(page.getByTestId('weather-hero')).toContainText('Home');
        await expect(page.getByTestId('weather-hero')).toContainText('61°F');
        await expect(page.getByTestId('weather-planning-hints')).toBeVisible();
        await expect(page.getByTestId('weather-hourly-strip')).toBeVisible();
        await expect(page.getByTestId('weather-daily-list')).toBeVisible();
        await expect(page.getByTestId('weather-detail-tiles')).toBeVisible();
        for (const metric of ['uv', 'wind', 'humidity', 'pressure', 'visibility', 'precip', 'sun', 'moon']) {
          await expect(page.getByTestId(`tile-${metric}`)).toBeVisible();
        }
        await page.screenshot({ path: shotPath(`weather-viewport-${vp.name}`) });
        await expect(page.getByTestId(/^day-row-/)).toHaveCount(7);
        await page.getByTestId('toggle-days').click();
        await expect(page.getByTestId(/^day-row-/)).toHaveCount(10);
        await expect(page.getByTestId('toggle-days')).toHaveText('Show 7 days');
        await expect(page.getByTestId('weather-active-alerts')).toContainText('Severe thunderstorm warning');

        const facts = await page.evaluate(() => {
          const pageNode = document.querySelector<HTMLElement>('[data-testid="weather-page"]');
          const targets = Array.from(pageNode?.querySelectorAll<HTMLElement>('button, a') ?? [])
            .filter((node) => node.offsetParent && node.getBoundingClientRect().width > 0)
            .map((node) => {
              const box = node.getBoundingClientRect();
              return {
                label: (node.getAttribute('aria-label') || node.textContent || node.tagName).trim().slice(0, 40),
                w: Math.round(box.width),
                h: Math.round(box.height),
              };
            })
            .filter((target) => target.h < 44 || target.w < 44);
          const strip = document.querySelector<HTMLElement>('[data-testid="weather-hourly-strip"]');
          const hero = document.querySelector<HTMLElement>('[data-testid="weather-hero"]');
          const tiles = document.querySelector<HTMLElement>('[data-testid="weather-detail-tiles"]');
          const planner = document.querySelector<HTMLElement>('[data-testid="weather-today-planner"]')?.getBoundingClientRect();
          const daily = document.querySelector<HTMLElement>('[data-testid="weather-daily-list"]')?.getBoundingClientRect();
          const plannerDailyOverlap = planner && daily
            ? Math.max(0, Math.min(planner.bottom, daily.bottom) - Math.max(planner.top, daily.top))
            : 0;
          let columns = 'single';
          if (hero && tiles) {
            const hb = hero.getBoundingClientRect();
            const tb = tiles.getBoundingClientRect();
            const verticalOverlap = Math.min(hb.bottom, tb.bottom) - Math.max(hb.top, tb.top);
            // Side-by-side: vertical overlap with horizontally separated columns.
            if (verticalOverlap > 40 && Math.abs(hb.left - tb.left) > 60) columns = 'multi';
          }
          return {
            pageOverflow: pageNode ? pageNode.scrollWidth - pageNode.clientWidth : 0,
            docOverflow: document.documentElement.scrollWidth - window.innerWidth,
            nestedInteractive: pageNode?.querySelectorAll('button button, button a, a button, a a').length ?? 0,
            plannerDailyOverlap,
            targets,
            stripScrolls: strip ? strip.scrollWidth > strip.clientWidth : false,
            columns,
          };
        });
        expect(facts.pageOverflow, 'weather page scrolls sideways').toBeLessThanOrEqual(1);
        expect(facts.docOverflow, 'document scrolls sideways').toBeLessThanOrEqual(0);
        expect(facts.nestedInteractive, 'nested interactive elements').toBe(0);
        expect(facts.plannerDailyOverlap, 'today plan and forecast overlap').toBe(0);
        expect(facts.targets, 'tap targets under 44px').toEqual([]);
        expect(facts.columns, `${vp.name}: expected ${vp.width >= 1024 ? 'multi' : 'single'}-column layout`).toBe(
          vp.width >= 1024 ? 'multi' : 'single'
        );
        // Phone and tablet: the 24 hours scroll inside their own strip. Wide desktop: they wrap.
        expect(facts.stripScrolls, `${vp.name}: hourly strip scroll`).toBe(vp.width < 1200);
        await pageEl.screenshot({ path: shotPath(`weather-page-${vp.name}`) });

        const uv = page.getByTestId('tile-uv');
        await uv.click();
        const sheet = page.getByTestId('weather-detail-sheet');
        await expect(sheet).toContainText('UV index');
        await expect(sheet.getByRole('button', { name: 'Close sheet' })).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(sheet).toHaveCount(0);
        await expect(uv).toBeFocused();

        const hour = page.getByTestId(/^hour-\d+$/).first();
        await hour.click();
        await expect(page.getByTestId(/^hour-detail-/)).toBeVisible();
        await page.getByRole('button', { name: 'Close sheet' }).click();
        await expect(sheet).toHaveCount(0);

        await page.getByTestId(/^day-row-/).first().click();
        await expect(page.getByTestId(/^day-detail-/)).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(sheet).toHaveCount(0);

        await page.getByRole('button', { name: /Severe thunderstorm warning/ }).click();
        const alertDetail = page.getByTestId('weather-alert-detail');
        await expect(alertDetail).toContainText('Move indoors and stay away from windows');
        await expect(page).toHaveURL(/\/weather\?alert=storm-1$/);
        await page.getByRole('button', { name: 'Close alert details' }).click();
        await expect(alertDetail).toHaveCount(0);

        await page.goto('/weather?alert=storm-1');
        await expect(alertDetail).toContainText('Severe thunderstorm warning');
        await expect(alertDetail).toContainText('Northern Williamson County and Davidson County');
        await page.screenshot({ path: shotPath(`weather-alert-${vp.name}`) });
        expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
          'alert detail scrolls the document sideways').toBeLessThanOrEqual(0);
        await page.getByRole('button', { name: 'Close alert details' }).click();
        await expect(alertDetail).toHaveCount(0);
        expect(errors).toEqual([]);
      });

      test('settings and admin panels fit', async ({ page }) => {
        const errors = await mockAll(page, 'ok');
        await page.goto('/settings');
        const mine = page.getByTestId('weather-settings');
        await mine.scrollIntoViewIfNeeded();
        await expect(mine).toBeVisible();
        await mine.getByRole('radio', { name: 'A place I choose' }).click();
        await expect(mine.getByLabel('My weather latitude')).toBeVisible();
        let facts = await layout(page);
        expect(facts.pageOverflow).toBeLessThanOrEqual(1);
        expect(facts.cardOverflow).toEqual([]);
        await mine.screenshot({ path: shotPath(`weather-${vp.name}-settings`) });

        await page.goto('/admin');
        const tab = page.getByRole('tab', { name: /users/i }).or(page.getByRole('button', { name: /users/i })).first();
        if (await tab.isVisible().catch(() => false)) await tab.click();
        const reminders = page.getByTestId('weather-reminders');
        await reminders.scrollIntoViewIfNeeded();
        await expect(reminders).toContainText('Cover the hay');
        await expect(reminders).toContainText('runs cover.close_cover on cover.barn_door');
        const integrations = page.getByTestId('weather-integrations');
        await expect(integrations).toContainText('0.80 kWh per degree-day');
        facts = await layout(page);
        expect(facts.pageOverflow).toBeLessThanOrEqual(1);
        expect(facts.cardOverflow).toEqual([]);
        // Every control a thumb uses is at least 40px tall on touch screens.
        if (vp.mobile) {
          const small = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>(
            '[data-testid="weather-reminders"] button, [data-testid="weather-integrations"] button, [data-testid="weather-settings"] button'))
            // The shared (?) help button is app-wide and out of scope here.
            .filter((b) => b.offsetParent && b.getBoundingClientRect().height < 40 && !b.getAttribute('aria-label')?.startsWith('Help with'))
            .map((b) => (b.getAttribute('aria-label') || b.textContent || '').trim()));
          expect(small, 'tap targets under 40px').toEqual([]);
        }
        await reminders.screenshot({ path: shotPath(`weather-${vp.name}-admin-reminders`) });
        await integrations.screenshot({ path: shotPath(`weather-${vp.name}-admin-integrations`) });
        expect(errors).toEqual([]);
      });
    });
  }
});

for (const scheme of ['dark', 'light'] as const) {
  for (const width of [390, 412, 768, 1024, 1440]) {
    test(`local weather capture ${scheme} ${width}`, async ({ page }) => {
      await page.addInitScript((mode) => {
        localStorage.setItem('jarvis_theme_mode', mode);
        localStorage.setItem('jarvis_site_theme_id', mode === 'light' ? 'clean-athletic' : 'aurora');
      }, scheme);
      // A tall viewport so the app shell's inner scroll area is not needed and
      // one shot holds the whole page.
      await page.setViewportSize({ width, height: 2400 });
      await mockAll(page, 'ok');
      await page.goto('/weather');
      await expect(page.getByTestId('weather-hero')).toBeVisible();
      await page.screenshot({ path: shotPath(`weather-visual-${scheme}-${width}`), fullPage: true });
      console.log('weather-capture', scheme, width, await page.evaluate(() => {
        const pageBox = document.querySelector('[data-testid="weather-page"]')?.getBoundingClientRect();
        const mainBox = document.querySelector('main')?.getBoundingClientRect();
        return {
          innerWidth: window.innerWidth,
          clientWidth: document.documentElement.clientWidth,
          page: pageBox ? { x: pageBox.x, width: pageBox.width, height: pageBox.height } : null,
          main: mainBox ? { x: mainBox.x, width: mainBox.width } : null,
          scheme: document.documentElement.dataset.themeScheme,
        };
      }));
    });
  }
}
