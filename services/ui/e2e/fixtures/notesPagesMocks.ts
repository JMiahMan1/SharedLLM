import type { Page, Route } from '@playwright/test';
import { isServerCall, INTEGRATIONS_STATUS_PATH, integrationsStatus } from './serverCalls';

/**
 * A made-up notes for the Calendar and Notes pages, answered in the browser.
 * Names and note titles are invented, and some are long on purpose (a long
 * display name, long note titles, a long unbroken word) so a small phone has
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

const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

/** A long note title that forces wrapping on a small phone. */
const LONG_NAME = 'Sky With A Very Long Display Name For Small Phones';
const LONG_WORD = 'Supercalifragilisticexpialidocious-and-then-some-more-letters-without-a-break';

export const notesFolders = ['Work', 'Personal', 'Travel', LONG_NAME];

export const notesTags = ['#work', '#personal', '#travel', '#important'];

export const notes = [
  {
    id: '1',
    folder: 'Work',
    title: 'Meeting notes from ' + LONG_NAME,
    body: 'Discussed the project timeline and deliverables. ' + LONG_WORD + ' was mentioned as a risk factor.',
    tags: ['#work', '#important'],
    created: day(-5),
    modified: day(-1),
    author: 'Parent',
    attachmentCount: 0,
  },
  {
    id: '2',
    folder: 'Personal',
    title: 'Groceries list',
    body: 'Milk, eggs, bread, ' + LONG_WORD + ', cheese, yogurt.',
    tags: ['#shopping'],
    created: day(-2),
    modified: day(-2),
    author: 'Kid',
    attachmentCount: 1,
  },
  {
    id: '3',
    folder: 'Travel',
    title: 'Trip itinerary for ' + LONG_NAME,
    body: 'Day 1: Arrival and check-in. Day 2: ' + LONG_WORD + ' tour. Day 3: Departure.',
    tags: ['#vacation'],
    created: day(-10),
    modified: day(-5),
    author: 'Parent',
    attachmentCount: 2,
  },
  {
    id: '4',
    folder: 'Trash',
    title: 'Old draft',
    body: 'This was a draft that was discarded.',
    tags: [],
    created: day(-30),
    modified: day(-30),
    author: 'Kid',
    attachmentCount: 0,
    trashed: true,
  },
];

export async function mockNotesPages(page: Page, opts: { today?: Date } = {}): Promise<void> {
  // Map tiles: a 1x1 picture, so nothing reaches the network.
  await page.route(/tile\.openstreetmap\.org|basemaps\.cartocdn\.com|arcgisonline\.com|tile\.thunderforest|stadiamaps/, (route) =>
    route.fulfill({ contentType: 'image/png', body: PNG }));
  await page.route(isServerCall, async (route: Route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    if (p === INTEGRATIONS_STATUS_PATH) return route.fulfill({ json: integrationsStatus() });
    // Notes listing.
    if (p === '/api/communication/notes') return route.fulfill({ status: 'SUCCESS', notes });
    // Note detail.
    const noteIdMatch = p.match(/\/api\/communication\/notes\/([^/]+)/);
    if (noteIdMatch) {
      const noteId = noteIdMatch[1];
      const note = notes.find((n) => n.id === noteId);
      if (note) return route.fulfill({ status: 'SUCCESS', note });
      return route.fulfill({ status: 404 });
    }
    // Note folders.
    if (p === '/api/communication/notes/folders') return route.fulfill({ status: 'SUCCESS', folders: notesFolders });
    // Note tags.
    if (p === '/api/communication/notes/tags') return route.fulfill({ status: 'SUCCESS', tags: notesTags });
    // Trash empty.
    if (p === '/api/communication/notes/trash/empty') return route.fulfill({ status: 'SUCCESS' });
    const body = (await import('./serverCalls')).answer(p, url, req.method(), opts.today, req.postData() ?? undefined);
    if (body === undefined) return route.fallback();
    return route.fulfill({ json: body });
  });
}
