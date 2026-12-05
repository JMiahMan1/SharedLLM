import { test, expect, type Page, type Route } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { seedAuth } from '../fixtures/mediaMocks';
import pack from '../../src/themes/packs/jarvis-default.pack.json' with { type: 'json' };

/**
 * Every site theme must keep text readable and controls visible on every page.
 *
 * The interface is written with raw Tailwind colors (text-white, bg-black/20,
 * text-amber-300...) and index.css remaps them per theme. A remap that is
 * missing only shows up as unreadable text on one theme, which no unit test
 * sees, so this measures it: for each visible text element, the contrast of
 * its color against the background actually painted behind it.
 */

const OUT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../.tmp/theme-audit');
fs.mkdirSync(OUT_DIR, { recursive: true });

const THEMES = pack.themes.filter((t) => t.scope !== 'android_widget').map((t) => t.id);
const PAGES = [
  '/', '/settings', '/notes', '/recipes', '/family', '/calendar', '/media',
  '/wander', '/fitness', '/cycle', '/fitness/cycle', '/bible', '/remote', '/knowledge', '/workspaces', '/docs', '/identity', '/admin',
  '/profile', '/profile/robin',
];
/** WCAG AA for large text; anything under it is hard to read for everyone. */
const MIN_TEXT = 3;

/**
 * A full profile, so the profile pages are measured as they are drawn rather
 * than as the state an empty answer would leave them in.
 */
const PROFILE_CARDS = [
  { area: 'bible', state: 'ok', data: { streak_current: 6, days_read: 44, chapters_read: 120, books_read: 3, points: 260,
    achievements: ['A week in the Word'], window: [{ day: '2026-05-09', count: 2 }, { day: '2026-05-10', count: 4 }], quiz_today: { correct: 7, total: 10 } } },
  { area: 'activity', state: 'ok', data: { steps_today: 8123, steps_average: 9000, workout_count: 3, drive_distance_miles: 112, points: 220, achievements_earned: 4 } },
  { area: 'health', state: 'ok', data: { habits: [{ key: 'water', title: 'Water goal', current: 3, best: 9, today_done: true }], week: { days_logged: 6, averages: { sleep_minutes: 436 } } } },
  { area: 'garden', state: 'ok', data: { streak_current: 5, streak_longest: 5, care_logs: 9, achievements: ['Green thumb'], points: 25 } },
  { area: 'recipes', state: 'ok', data: { times_cooked: 14, recipes_cooked: 5, ratings_given: 4, most_made: [{ id: 'cookbook/chili.md', title: 'Chili', made_by_me: 6, mine: 5, rating: 4.7 }], favourites: [{ id: 'cookbook/tacos.md', title: 'Tacos', made_by_me: 4, mine: 4, rating: 4.2 }] } },
  { area: 'games', state: 'ok', data: { best_score: 15200, crowns: 2, podiums: 5, total_games: 31, bible_quiz_today: { correct: 7, total: 10 }, games: [{ slug: 'family-checkers', title: 'Checkers', collection: 'family', best: 900, rank: 1, plays: 12 }] } },
  { area: 'jarvis_use', state: 'ok', data: { days: 30, total: 214, top: [{ label: 'Music, video and podcasts', count: 90 }, { label: 'Bible', count: 60 }] } },
];

function profile(username: string, own: boolean) {
  const cards = own ? PROFILE_CARDS : PROFILE_CARDS.map((c) => (['activity', 'health', 'garden', 'recipes', 'jarvis_use'].includes(c.area)
    ? { area: c.area, state: 'hidden', data: null }
    : c));
  return {
    username, own, person: { username, display_name: own ? 'Test Admin' : 'Robin' },
    cards,
    sharing: {
      areas: ['garden', 'recipes'], available: ['garden', 'recipes', 'jarvis_use'],
      activity_sharing: { enabled: true, audience: 'circle', share: ['totals', 'bible'] },
      health_shares: [{ viewer: 'robin', scope: 'sleep' }],
    },
  };
}

async function mockApi(page: Page, themeId: string) {
  await page.route((url: URL) => url.pathname.startsWith('/execute/'), (route: Route) => route.fulfill({ json: { status: 'SUCCESS' } }));
  await page.route((url: URL) => url.pathname.startsWith('/api/'), (route: Route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/users/me/theme') return route.fulfill({ json: { theme_id: themeId, packs: [] } });
    // The profile page's own answers, every area drawn.
    if (p === '/api/profile/stats/me') return route.fulfill({ json: profile('admin', true) });
    if (p === '/api/profile/stats/robin') return route.fulfill({ json: profile('robin', false) });
    if (p === '/api/users/family-directory') return route.fulfill({ json: [
      { username: 'admin', display_name: 'Test Admin', nextcloud_user: null, avatar: null },
      { username: 'robin', display_name: 'Robin', nextcloud_user: null, avatar: null },
    ] });
    // Endpoints whose real response is an object with a list inside.
    if (p === '/api/geo/stars') return route.fulfill({ json: { user_id: 'admin', stars: 0, grants: [] } });
    if (p === '/api/storage/learning') return route.fulfill({ json: { items: [] } });
    // Collections are mostly `.map`ed straight away; an array is the safe default.
    return route.fulfill({ json: [] });
  });
}

interface Finding { page: string; text: string; ratio: number; fg: string; bg: string; cls: string }

/** Runs in the page: contrast of every visible text element against its painted background. */
function measure(minText: number): Finding[] {
  type RGBA = [number, number, number, number];
  // Computed colors come back as rgb(), oklch() or color-mix() results; a
  // canvas turns any of them into rgba.
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
  const parse = (c: string): RGBA | null => {
    const m = c.match(/(rgba?|oklch|oklab|color|lab|lch|hsla?)\([^)]*\)/);
    if (!m) return null;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000';
    ctx.fillStyle = m[0];
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top: RGBA, under: RGBA): RGBA => {
    const a = top[3] + under[3] * (1 - top[3]);
    if (a === 0) return [0, 0, 0, 0];
    const mix = (i: number) => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / a;
    return [mix(0), mix(1), mix(2), a];
  };
  const lum = (c: RGBA) => {
    const f = (x: number) => { const s = x / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const layer = (el: Element): RGBA | null => {
    const cs = getComputedStyle(el);
    const bg = parse(cs.backgroundColor);
    if (bg && bg[3] > 0) return bg;
    // Glass surfaces paint a gradient; its first stop stands in for the fill.
    const img = cs.backgroundImage;
    if (img && img.includes('gradient') && !img.includes('radial')) {
      const first = parse(img.slice(img.indexOf('(') + 1));
      if (first) return first;
    }
    return null;
  };
  const backdrop = (el: Element): RGBA => {
    const layers: RGBA[] = [];
    for (let e: Element | null = el; e; e = e.parentElement) {
      const l = layer(e);
      if (l) { layers.push(l); if (l[3] >= 1) break; }
    }
    let base: RGBA = parse(getComputedStyle(document.body).backgroundColor) ?? [0, 0, 0, 1];
    if (base[3] < 1) base = over(base, [255, 255, 255, 1]);
    return layers.reverse().reduce((acc, l) => over(l, acc), base);
  };
  const out: Finding[] = [];
  const seen = new Set<string>();
  for (const el of Array.from(document.querySelectorAll('body *'))) {
    const hasText = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent!.trim().length > 1);
    if (!hasText) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || Number(cs.opacity) < 0.3) continue;
    let hidden = false;
    for (let e: Element | null = el; e; e = e.parentElement) {
      if (Number(getComputedStyle(e).opacity) < 0.3) { hidden = true; break; }
    }
    if (hidden) continue;
    // Gradient-clipped text (and transparent text inside it) paints the
    // clipping element's gradient; its first stop stands in for the color.
    let clipper: Element | null = null;
    for (let e: Element | null = el; e && !clipper; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.backgroundClip === 'text' || s.webkitBackgroundClip === 'text') clipper = e;
    }
    const fgRaw = clipper
      ? parse(getComputedStyle(clipper).backgroundImage.slice(getComputedStyle(clipper).backgroundImage.indexOf('(') + 1))
      : parse(cs.color);
    if (!fgRaw) continue;
    const bg = backdrop(clipper?.parentElement ?? el);
    const fg = over(fgRaw, bg);
    const a = lum(fg), b = lum(bg);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (ratio >= minText) continue;
    const text = (el.textContent || '').trim().slice(0, 40);
    const key = `${el.className}|${text}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      page: location.pathname, text, ratio: Math.round(ratio * 100) / 100,
      fg: cs.color, bg: `rgb(${bg.slice(0, 3).map(Math.round).join(',')})`,
      cls: String(el.className).slice(0, 160),
    });
  }
  return out;
}

/**
 * Measure one page, tolerating the app's own late navigation. A route that
 * redirects, or auth still resolving, can destroy the execution context
 * halfway through `page.evaluate`; wait it out and re-measure the page under
 * test rather than whichever screen it redirected to. A page that never
 * settles on the expected path is an error, not a silent measurement of the
 * wrong screen.
 */
async function measurePage(page: Page, minText: number, target: string, themeId: string): Promise<Finding[]> {
  for (let attempt = 0; attempt < 3; attempt++) {
    await page.waitForFunction((id) => document.documentElement.getAttribute('data-theme-id') === id, themeId);
    await page.waitForTimeout(1200);
    if (new URL(page.url()).pathname !== target) {
      await page.goto(target, { waitUntil: 'domcontentloaded' });
      continue;
    }
    try {
      return await page.evaluate(measure, minText);
    } catch (e) {
      if (!/Execution context was destroyed|Target closed|navigat/i.test(String(e))) throw e;
      await page.waitForLoadState('domcontentloaded').catch(() => {});
    }
  }
  throw new Error(`could not measure ${target} for theme ${themeId}`);
}

for (const themeId of THEMES) {
  test(`theme ${themeId} keeps text readable on every page`, async ({ page }, info) => {
    test.setTimeout(240_000);
    await seedAuth(page);
    await page.addInitScript((id) => localStorage.setItem('jarvis_site_theme_id', id), themeId);
    await mockApi(page, themeId);
    const findings: Finding[] = [];
    page.on('pageerror', (e) => console.log(`[pageerror ${themeId}] ${page.url()} ${e.message}`));
    for (const p of PAGES) {
      await page.goto(p, { waitUntil: 'domcontentloaded' });
      findings.push(...(await measurePage(page, MIN_TEXT, p, themeId)));
      await page.screenshot({ path: path.join(OUT_DIR, `${info.project.name}-${themeId}${p.replace(/\//g, '_') || '_home'}.png`), fullPage: false });
    }
    fs.writeFileSync(path.join(OUT_DIR, `${info.project.name}-${themeId}.json`), JSON.stringify(findings, null, 2));
    expect(findings, findings.map((f) => `${f.page} ${f.ratio} "${f.text}" ${f.fg} on ${f.bg} [${f.cls}]`).join('\n')).toEqual([]);
  });
}
