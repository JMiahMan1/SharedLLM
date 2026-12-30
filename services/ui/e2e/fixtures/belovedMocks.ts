import type { Page } from '@playwright/test';

/**
 * What the couple's page (/beloved) asks for around its Chat tab, for specs about
 * the private chat itself: an empty Beloved, nothing shared, no study. Register it
 * before the spec's own private-chat routes, which answer everything else.
 */
export async function mockBelovedShell(page: Page, token: string): Promise<void> {
  await page.route(new RegExp(`/api/private-chat/chats/${token}/beloved(/|\\?|$)`), (route) => {
    const rest = new URL(route.request().url()).pathname.split('/beloved')[1];
    const what = rest.startsWith('/') ? rest.slice(1) : rest;
    const answers: Record<string, unknown> = {
      '': { me: 'parent', records: [], children: [], couple: [
        { username: 'parent', display_name: 'Parent', avatar: null, family_role: 'father', me: true },
        { username: 'robin', display_name: 'Robin', avatar: null, family_role: 'mother', me: false },
      ] },
      seen: { shared: false, notified: false },
      activity: { me: 'parent', activity: [] },
      prefs: { share_activity: false, encouragements: false, encourage_hour: 19 },
      'ui-state': { tab: null, gallery_open: false, studio_open: false, active_job: null },
      'cycle-support': { available: false },
      'media-events': { me: 'parent', events: {} },
      'study-sources': { enabled: false, books: [], chapter_index: 0, updated_at: 0 },
      'calibre-books': { available: false, books: [] },
      'study/today': { study: null, enabled: false, books_count: 0 },
      'gallery-stats': { me: 'parent', items: {} },
    };
    return what in answers ? route.fulfill({ json: answers[what] }) : route.fallback();
  });
}
