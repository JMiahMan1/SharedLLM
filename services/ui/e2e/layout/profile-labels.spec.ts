import { test, expect as baseExpect, type Page, type Route, type TestInfo } from '@playwright/test';
import { INTEGRATIONS_STATUS_PATH, integrationsStatus, isServerCall } from '../fixtures/serverCalls';
import { mockBible } from '../fixtures/bibleMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 30_000 });

/**
 * The profile page (/profile): your own streaks, scores, habits and the
 * sharing panel. Every label is 12 px or larger, nothing cut off or
 * overlapping, at 100% and 130% text. All people and stats are made up.
 */

interface Run { errors: string[]; found: string[] }

const ME = { id: 1, username: 'pat', display_name: 'Pat', full_name: 'Pat', role: 'user', is_admin: false, family_role: 'father', is_minor: false };

const DIRECTORY = [
  { username: 'pat', display_name: 'Pat', nextcloud_user: null, avatar: null, family_role: 'father' },
  { username: 'robin', display_name: 'Robin Longname-Example', nextcloud_user: null, avatar: null, family_role: 'teen' },
  { username: 'kit', display_name: 'Kit', nextcloud_user: null, avatar: null, family_role: 'child' },
];

const MINE = {
  username: 'pat', own: true, person: { username: 'pat', display_name: 'Pat' },
  cards: [
    { area: 'bible', state: 'ok', data: { streak_current: 12, streak_longest: 30, days_read: 140, chapters_read: 402, books_read: 9,
      reference: 'Psalm 23', window: Array.from({ length: 20 }, (_, i) => ({ day: `2026-11-${String(i + 1).padStart(2, '0')}`, count: (i % 4) + 1 })),
      achievements: ['First Chapter', 'A week in the Word'], points: 340, quiz_today: { correct: 7, total: 10 } } },
    { area: 'activity', state: 'ok', data: { window: 'week', steps_today: 8123, steps_average: 9450, steps_total: 66150, workout_count: 3,
      workout_distance_miles: 7.4, drive_distance_miles: 112, points: 220, achievements_earned: 6 } },
    { area: 'health', state: 'ok', data: { habits: [
      { key: 'sleep_log', title: 'Log sleep', current: 5, best: 14, today_done: true },
      { key: 'water_goal', title: 'Water goal', current: 2, best: 9, today_done: false },
    ], week: { days_logged: 6, averages: { sleep_minutes: 436 }, changes: [], best_sleep: null } } },
    { area: 'recipes', state: 'ok', data: { times_cooked: 14, recipes_cooked: 5, ratings_given: 4, most_made: [
      { id: 'cookbook/dinner/a-very-long-recipe-name-for-slow-cooker-chili.md', title: 'A Very Long Recipe Name For Slow Cooker Chili', made_by_me: 6, mine: 5, rating: 4.7 },
    ], favourites: [{ id: 'cookbook/dinner/a-very-long-recipe-name-for-slow-cooker-chili.md', title: 'A Very Long Recipe Name For Slow Cooker Chili', made_by_me: 6, mine: 5, rating: 4.7 }] } },
  ],
  sharing: {
    areas: ['recipes'], available: ['garden', 'recipes', 'jarvis_use'],
    activity_sharing: { enabled: true, audience: 'circle', share: ['totals', 'bible'] },
    health_shares: [{ viewer: 'robin', scope: 'sleep' }],
  },
};

async function mockApi(page: Page) {
  const unmocked: string[] = [];
  let sharing = structuredClone(MINE.sharing);
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, ME);
  await page.route(isServerCall, async (route: Route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body });
    if (p === '/api/users/me') return json(ME);
    if (p === '/api/users/me/theme') return json({ theme: 'dark' });
    if (p === '/api/telemetry/notifications') return json({ notifications: [] });
    if (p === '/api/communication/calls') return json({ calls: [] });
    if (p === '/api/media/token') return json({ token: 'test-media-token', expires_at: 4102444800, user: 'pat' });
    if (p === '/api/activity') return json({ status: 'SUCCESS' });
    if (p === INTEGRATIONS_STATUS_PATH) return json(integrationsStatus());
    if (p === '/api/deploy-status') return route.fulfill({ status: 404, body: '' });
    if (p === '/api/status/local-ai') return json({ local_ai: { state: 'up', offline: false, since: null, message: null, still_working: [] }, backends: {}, any_offline: false });
    if (p === '/api/users/family-directory') return json(DIRECTORY);
    if (p === '/api/profile/stats/me') return json({ ...MINE, sharing });
    if (p === '/api/profile/sharing' && route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as { areas: string[] };
      puts.push(body);
      sharing = { ...sharing, areas: body.areas };
      return json(sharing);
    }
    unmocked.push(`${route.request().method()} ${p}`);
    return json({});
  });
  // The quiz a sharing card can open (registered last so it never shadows the
  // profile's own routes); the profile page itself never calls it on mount.
  await mockBible(page);
  return { unmocked };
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

async function profilePage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) {
      errors.push(m.text().slice(0, 400));
    }
  });
  await quietHotReload(page);
  const { unmocked } = await mockApi(page);
  await page.goto('/profile');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: 'My profile' })).toBeVisible();
  await expect(page.getByTestId('profile-card-bible')).toBeVisible();
  expect(unmocked, `unmocked: ${unmocked.join(', ')}`).toEqual([]);
  const found = await look(page, 'profile-own', zoom, info);
  return { errors, found };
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

pageTests('Profile page readable labels', profilePage);
