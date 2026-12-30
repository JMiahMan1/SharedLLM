import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Weather page: forecast, alert detail, stale and empty states. Every label is
 * 12 px or larger, nothing cut off or overlapping, at 100% and 130% text.
 * All names and readings are made up.
 */
const expect = baseExpect.configure({ timeout: 30_000 });

interface Run { errors: string[]; found: string[] }

const NOW = Math.floor(Date.now() / 1000);
const HOUR = NOW - (NOW % 3600);

function forecastBody() {
  return {
    source: 'open-meteo',
    location: { name: 'Springfield, Tennessee', latitude: 36.5, longitude: -86.9 },
    timezone: 'America/Chicago',
    utc_offset_seconds: -18000,
    units: { system: 'imperial', temp: '°F', wind: 'mph', precip: 'in' },
    current: {
      ts: NOW, temp: 72.4, feels_like: 74, humidity: 58, precip: 0, code: 2,
      label: 'Partly cloudy', icon: 'partly_cloudy', wind: 6, gust: 14, is_day: true,
      wind_dir: 210, uv: 5, pressure: 1014, visibility: 16093, dew_point: 56,
    },
    hourly: Array.from({ length: 24 }, (_, i) => ({
      ts: HOUR + i * 3600, temp: 68 + (i % 6), precip_prob: i === 5 ? 60 : 10,
      precip: 0, snow: 0, code: i === 5 ? 61 : 2, label: i === 5 ? 'Light rain' : 'Partly cloudy',
      icon: i === 5 ? 'rain' : 'partly_cloudy', wind: 6, gust: 12, humidity: 60,
      uv: i < 6 ? 0 : 4, visibility: 16093, dew_point: 54, is_day: i >= 7 && i <= 19,
    })),
    daily: Array.from({ length: 7 }, (_, i) => {
      const d = new Date(Date.now() + i * 86400000);
      const date = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
      return {
        date, ts: HOUR + i * 86400, high: 78 - i, low: 58 - i, precip: i === 2 ? 0.3 : 0,
        precip_prob: i === 2 ? 70 : 10, snow: 0, gust: 18, code: i === 2 ? 61 : 2,
        label: i === 2 ? 'Light rain' : 'Partly cloudy', icon: i === 2 ? 'rain' : 'partly_cloudy',
        sunrise: `${date}T06:30`, sunset: `${date}T19:45`, daylight: 47700, uv_max: 6,
        precip_hours: i === 2 ? 2 : 0, moon_phase: 'Waxing Gibbous', moon_illumination: 62, moon_age_days: 9.1,
      };
    }),
    fetched_at: NOW - 120,
    personal: false,
    heads_up: [
      { id: 'heads-up-rain', kind: 'rain', title: 'Rain this afternoon', body: 'Light rain likely around 4 PM. Bring in the cushions.', starts_at: NOW + 3600 },
    ],
  };
}

const ALERT = {
  id: 'alert-severe-thunderstorm-warning-1',
  event: 'Severe Thunderstorm Warning',
  severity: 'Severe',
  urgency: 'Immediate',
  headline: 'Severe thunderstorm warning for the home area',
  description: 'A severe thunderstorm is moving through the area with damaging wind gusts and heavy rain. Small hail is also possible.',
  instruction: 'Move indoors now. Stay away from windows and wait until the storm has passed before going outside.',
  area: 'Northern Williamson County and Davidson County',
  onset: NOW - 1800,
  ends: NOW + 7200,
  title: 'Severe thunderstorm warning',
  body: 'Damaging wind and heavy rain are possible.',
  cancelled: false,
  link: '/weather?alert=alert-severe-thunderstorm-warning-1',
};

async function mockWeather(page: Page, opts?: { stale?: boolean; empty?: boolean; alert?: boolean }): Promise<void> {
  const stale = opts?.stale ?? false;
  const empty = opts?.empty ?? false;
  const alert = opts?.alert ?? false;
  const body = forecastBody();
  if (stale) {
    body.fetched_at = NOW - 6 * 3600;
    (body as Record<string, unknown>).stale = true;
  }
  if (empty) {
    body.daily = [];
    body.hourly = [];
  }
  await page.route('**/api/weather/alerts*', (route) =>
    route.fulfill({ json: { items: alert ? [ALERT] : [] } }),
  );
  await page.route('**/api/weather/energy*', (route) =>
    route.fulfill({ json: { units: '°F', days: [], model: null, insights: [], projection: [] } }),
  );
  await page.route('**/api/weather/correlations*', (route) =>
    route.fulfill({ json: { generated_at: NOW, window_days: 60, unit: '°F', series: [], notes: [] } }),
  );
  await page.route('**/api/weather', (route) => route.fulfill({ json: body }));
}

async function startMocks(page: Page): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) {
      errors.push(m.text().slice(0, 400));
    }
  });
  await quietHotReload(page);
  return { errors, found: [] };
}

async function look(page: Page, where: string, zoom: number, info: TestInfo): Promise<string[]> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText), ...await page.evaluate(findCollisions)].map(
    (f) => `${where}: ${f}`,
  );
  await expectNoHorizontalOverflow(page);
  if (info.project.use.hasTouch) {
    await expectTapTargets(page.locator('body'));
  } else {
    await expectTapTargets(page.locator('main'));
  }
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3200 });
  await page.waitForTimeout(150);
  await shot(page, info, where);
  await page.setViewportSize(size);
  return found;
}

async function weatherPage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const run = await startMocks(page);

  // Forecast with an alert detail open (covers alert banner labels).
  await mockHome(page, 'admin');
  await mockWeather(page, { alert: true });
  await page.goto('/weather?alert=alert-severe-thunderstorm-warning-1');
  await page.waitForLoadState('networkidle');
  await expect(page.getByTestId('weather-alert-detail')).toBeVisible();
  run.found.push(...await look(page, 'weather-alert', zoom, info));

  // Normal forecast (hero, planner, forecast list, detail tiles).
  await mockHome(page, 'admin');
  await mockWeather(page);
  await page.goto('/weather');
  await page.waitForLoadState('networkidle');
  await expect(page.getByText('Springfield, Tennessee')).toBeVisible();
  run.found.push(...await look(page, 'weather-forecast', zoom, info));

  // Stale cached forecast.
  await mockHome(page, 'admin');
  await mockWeather(page, { stale: true });
  await page.goto('/weather');
  await page.waitForLoadState('networkidle');
  await expect(page.getByText('Springfield, Tennessee')).toBeVisible();
  run.found.push(...await look(page, 'weather-stale', zoom, info));

  return run;
}

function pageTests(desc: string, visit: (page: Page, zoom: number, info: TestInfo) => Promise<Run>): void {
  test.describe(desc, () => {
    test.describe.configure({ timeout: 180_000 });

    for (const zoom of [1, 1.3]) {
      test(`${desc} at 360px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(!['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name), 'sets its own phone size');
        await page.setViewportSize({ width: 360, height: 740 });
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} at 320px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(!['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name), 'sets its own phone size');
        await page.setViewportSize({ width: 320, height: 740 });
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`${desc} on hermetic-desktop with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-desktop', 'desktop only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} on hermetic-tablet-portrait with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-tablet-portrait', 'tablet only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} on hermetic-tablet-landscape with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-tablet-landscape', 'tablet landscape only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
    }
  });
}

pageTests('Weather page readable labels', weatherPage);
