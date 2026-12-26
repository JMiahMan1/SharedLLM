import type { Page, Route } from '@playwright/test';
import { isServerCall, INTEGRATIONS_STATUS_PATH, integrationsStatus } from './serverCalls';

/**
 * A made-up calendar for the Calendar and Notes pages, answered in the browser.
 * Names and event titles are invented, and some are long on purpose (a long
 * display name, long event titles, a long unbroken word) so a small phone has
 * something to wrap. Nothing here touches the real household.
 */

const NOW = new Date();
const SEC = Math.floor(NOW / 1000);
const iso = (offsetMin = 0) => new Date(NOW.getTime() + offsetMin * 60_000).toISOString();

function day(offset = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function at(hour: number, minute = 0, days = 0, base?: Date): Date {
  const d = base ? new Date(base.getTime()) : new Date();
  d.setDate(d.getDate() + days);
  d.setHours(hour, minute, 0, 0);
  return d;
}

const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

/** A calendar event with a long display name and a long unbroken word. */
function makeEvent(summary: string, start: Date, end?: Date, location?: string, calendar?: string) {
  return {
    summary,
    start_time: iso(start.getHours() * 60 + start.getMinutes()),
    ...(end ? { end_time: iso(end.getHours() * 60 + end.getMinutes()) } : {}),
    ...(location ? { location } : {}),
    calendar,
  };
}

/** A long display name that forces wrapping on a small phone. */
const LONG_NAME = 'Sky With A Very Long Display Name For Small Phones';
const LONG_WORD = 'Supercalifragilisticexpialidocious-and-then-some-more-letters-without-a-break';

export const CALENDAR_INTEGRATIONS = [
  { type: 'nextcloud', enabled: true, provides_calendar: true, available: true, writable: true, soft: false },
];

export const CALENDAR_SETTINGS = {
  default: 'nextcloud',
  private_calendars: [],
  priority_wins: false,
  reminder_minutes: 30,
  ical_feed_visibility: {},
};

export const calendarEvents = (today: string) => {
  const d = new Date(today);
  return [
    makeEvent('Study group with ' + LONG_NAME, at(9, 0, 0, d)),
    makeEvent(LONG_WORD + ' meeting', at(14, 30, 0, d), at(15, 30, 0, d), 'Conference Room A', 'nextcloud'),
    makeEvent('Team standup', at(10, 0, 0, d), at(10, 15, 0, d)),
    makeEvent('Lunch with ' + LONG_NAME, at(12, 0, 0, d), at(13, 0, 0, d), 'Cafeteria'),
    makeEvent('All-day conference', at(0, 0, 0, d), undefined, undefined, 'nextcloud'),
  ];
};

const today = day(0);

export const CALENDAR_EVENTS = [
  makeEvent('Study group with ' + LONG_NAME, at(9, 0, 0)),
  makeEvent(LONG_WORD + ' meeting', at(14, 30, 0), at(15, 30, 0), 'Conference Room A'),
  makeEvent('Team standup', at(10, 0, 0), at(10, 15, 0)),
  makeEvent('Lunch with ' + LONG_NAME, at(12, 0, 0), at(13, 0, 0), 'Cafeteria'),
  makeEvent('All-day conference', at(0, 0, 0)),
];

/**
 * Answers API calls that aren't caught by the specific route handlers below.
 * Returns the data body; the route handler fulfills with it.
 */
function answer(p: string, url: URL, method: string, today?: Date, rawBody?: string): unknown {
  // Calendar events list.
  if (p === '/api/communication/calendar/events') {
    return { integrations: CALENDAR_INTEGRATIONS, default: 'nextcloud', events: calendarEvents(today) };
  }
  // Calendar settings.
  if (p === '/api/calendar/settings') return { settings: CALENDAR_SETTINGS };
  // Weather.
  if (p === '/api/weather') return { forecast: [] };
  // Star allowance rules (services/geo/allowances.py): none set up.
  if (p === '/api/geo/allowances') return { rules: [], today: day() };
  // The family hub's widgets: none.
  if (p === '/api/geo/stars') return { user_id: 'parent', stars: 0, grants: [] };
  // Bible daily.
  if (p === '/api/bible/daily') return {
    day: day(), verse_of_day: { reference: 'Psalm 23:1', text: 'The LORD is my shepherd; I shall not want.' },
    devotional: { entry: null }, sources: [],
  };
  // Meet in the middle: the answer depends on how many people were asked about.
  if (p === '/api/geo/meetup') {
    const peopleParam = url.searchParams.get('people') ?? '';
    const people = peopleParam.split(',').map((part) => part.trim()).filter(Boolean);
    if (people.length < 2) {
      return { detail: 'Fewer than two people can be located' };
    }
    return { mode: 'driving', people, skipped: [], places: [] };
  }
  // Everything else: fall through to serverCalls' catch-all.
  return undefined;
}

export async function mockCalendarPages(page: Page, opts: { today?: Date } = {}): Promise<void> {
  // Map tiles: a 1x1 picture, so nothing reaches the network.
  await page.route(/tile\.openstreetmap\.org|basemaps\.cartocdn\.com|arcgisonline\.com|tile\.thunderforest|stadiamaps/, (route) =>
    route.fulfill({ contentType: 'image/png', body: PNG }));
  await page.route(isServerCall, async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    if (p === INTEGRATIONS_STATUS_PATH) return route.fulfill({ json: integrationsStatus() });
    // Calendar events list.
    if (p === '/api/communication/calendar/events') {
      return route.fulfill({ json: { integrations: CALENDAR_INTEGRATIONS, default: 'nextcloud', events: calendarEvents(today) } });
    }
    // Calendar settings.
    if (p === '/api/calendar/settings') return route.fulfill({ json: CALENDAR_SETTINGS });
    // Weather.
    if (p === '/api/weather') return route.fulfill({ json: { forecast: [] } });
    // Star allowance rules.
    if (p === '/api/geo/allowances') return route.fulfill({ json: { rules: [], today: day() } });
    // Stars.
    if (p === '/api/geo/stars') return route.fulfill({ json: { user_id: 'parent', stars: 0, grants: [] } });
    // Bible daily.
    if (p === '/api/bible/daily') return route.fulfill({ json: { day: day(), verse_of_day: { reference: 'Psalm 23:1', text: 'The LORD is my shepherd; I shall not want.' }, devotional: { entry: null }, sources: [] } });
    // Meet in the middle.
    if (p === '/api/geo/meetup') {
      const peopleParam = url.searchParams.get('people') ?? '';
      const people = peopleParam.split(',').map((part) => part.trim()).filter(Boolean);
      if (people.length < 2) {
        return route.fulfill({ status: 400, json: { detail: 'Fewer than two people can be located' } });
      }
      return route.fulfill({ json: { mode: 'driving', people, skipped: [], places: [] } });
    }
    const body = answer(p, url, req.method(), opts.today, req.postData() ?? undefined);
    if (body === undefined) return route.fallback();
    return route.fulfill({ json: body });
  });
}
