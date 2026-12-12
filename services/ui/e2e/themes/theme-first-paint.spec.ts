import { test, expect, type Page, type Route } from '@playwright/test';
import { seedAuth } from '../fixtures/mediaMocks';

/**
 * The user's theme must be on the root from the very first frame: on a phone
 * the old flow painted the aurora defaults and the indigo splash for seconds
 * while Capacitor Preferences and the server answered. The boot cache
 * (jarvis_site_theme_boot, written by siteTheme.ts on every apply) is replayed
 * by the inline script in index.html before anything paints, so these specs
 * seed it and hold the server's theme answer back to prove the cache alone
 * carries the user's colours into the first 500 ms.
 */

/** A non-default light theme (jarvis-default pack tokens). */
const THEME_ID = 'porcelain';
const CACHED = {
  id: THEME_ID,
  scheme: 'light',
  // The vars the boot script replays. bg / accent / glow are porcelain's real
  // values, so --color-bg-base is the same before and after main.tsx
  // re-applies the canonical set and the assertions cannot pass by luck.
  vars: {
    '--color-bg-base': '#F7F4EF',
    '--site-accent': '#1D4ED8',
    // withAlpha(accent, 0.18), the value siteThemeCssVars computes.
    '--site-bg-glow-a': 'rgba(29, 78, 216, 0.18)',
    '--site-text': '#1C1917',
  },
};

/** The delayed theme answer plus the generic mocks the dashboard needs. */
async function mockApiWithDelayedTheme(page: Page, themeId: string, delayMs: number): Promise<void> {
  await page.route(
    (url: URL) => url.pathname.startsWith('/execute/'),
    (route: Route) => route.fulfill({ json: { status: 'SUCCESS' } }),
  );
  await page.route((url: URL) => url.pathname.startsWith('/api/'), async (route: Route) => {
    const p = new URL(route.request().url()).pathname;
    // seedAuth (registered first) owns the profile answer.
    if (p === '/api/users/me') return route.fallback();
    if (p === '/api/users/me/theme') {
      // Held back on purpose: every frame before it fires must come from the
      // boot cache, which is exactly the window where the flash used to live.
      await new Promise((resolve) => setTimeout(resolve, delayMs));
      return route.fulfill({ json: { theme_id: themeId, packs: [] } });
    }
    // Collections are mostly .map'ed straight away; an array is the safe default.
    return route.fulfill({ json: [] });
  });
}

/** Seed the boot cache exactly as applySiteTheme writes it, plus a boot timestamp. */
async function seedBootCache(page: Page): Promise<void> {
  await page.addInitScript((cache) => {
    (window as unknown as { __bootT0: number }).__bootT0 = Date.now();
    localStorage.setItem('jarvis_site_theme_boot', JSON.stringify(cache));
    localStorage.setItem('jarvis_site_theme_id', cache.id);
  }, CACHED);
}

interface EarlyFrame {
  themeId: string | null;
  active: string | null;
  scheme: string | null;
  colorScheme: string;
  darkClass: boolean;
  bodyClasses: string;
  bgBase: string;
  accentVar: string;
  splashBg: string | null;
  splashTitleColor: string | null;
  elapsedMs: number;
}

test('paints the cached theme from the first frame, before the server answers', async ({ page }) => {
  await seedAuth(page);
  await seedBootCache(page);
  await mockApiWithDelayedTheme(page, THEME_ID, 3000);

  // commit: the document exists but the module graph has not run, so this is
  // the earliest state a frame could be painted from.
  await page.goto('/', { waitUntil: 'commit' });
  // The inline boot script runs while <head> parses; wait (max 500 ms) for it
  // and the splash to be observable rather than racing the parser.
  await page.waitForFunction(
    (id) =>
      document.documentElement.getAttribute('data-theme-id') === id &&
      document.getElementById('splash') !== null,
    THEME_ID,
    { timeout: 500 },
  );

  const early = await page.evaluate((): EarlyFrame => {
    const root = document.documentElement;
    const splash = document.getElementById('splash');
    const title = splash?.querySelector('.title');
    return {
      themeId: root.getAttribute('data-theme-id'),
      active: root.getAttribute('data-site-theme-active'),
      scheme: root.getAttribute('data-theme-scheme'),
      colorScheme: root.style.colorScheme,
      darkClass: root.classList.contains('dark'),
      bodyClasses: document.body?.className ?? '',
      bgBase: root.style.getPropertyValue('--color-bg-base'),
      accentVar: root.style.getPropertyValue('--site-accent'),
      splashBg: splash ? getComputedStyle(splash).backgroundImage : null,
      splashTitleColor: title ? getComputedStyle(title).color : null,
      elapsedMs: Date.now() - (window as unknown as { __bootT0?: number }).__bootT0!,
    };
  });

  // The whole point: the user's theme within the first 500 ms.
  expect(early.elapsedMs).toBeLessThan(500);
  expect(early.themeId).toBe(THEME_ID);
  expect(early.active).toBe('1');
  expect(early.scheme).toBe('light');
  expect(early.colorScheme).toBe('light');
  expect(early.darkClass).toBe(false);
  expect(early.bodyClasses).toContain('day-mode');
  expect(early.bodyClasses).not.toContain('night-mode');
  expect(early.bgBase).toBe(CACHED.vars['--color-bg-base']);
  expect(early.accentVar).toBe(CACHED.vars['--site-accent']);

  // The splash is already in the user's colours, not the indigo defaults
  // (#0f172a base, #1e1b4b glow, #6366f1 accent).
  expect(early.splashBg).toBeTruthy();
  expect(early.splashBg!).toContain('247, 244, 239');
  expect(early.splashBg!).not.toMatch(/15, 23, 42|30, 27, 75/);
  expect(early.splashTitleColor).toBe('rgb(29, 78, 216)');

  // The server agrees with the cache: nothing may flash when it answers.
  await page.waitForTimeout(3400);
  await expect(page.locator('html')).toHaveAttribute('data-theme-id', THEME_ID);
  await expect(page.locator('html')).toHaveAttribute('data-site-theme-active', '1');
});

test('switches to the server theme when its answer differs from the cache', async ({ page }) => {
  await seedAuth(page);
  await seedBootCache(page);
  await mockApiWithDelayedTheme(page, 'iron', 3000);

  await page.goto('/', { waitUntil: 'commit' });
  // The cache holds the paint while the answer is in flight, then the server
  // wins: iron is a built-in theme the registry resolves immediately.
  await expect(page.locator('html')).toHaveAttribute('data-theme-id', 'iron', { timeout: 20_000 });
  // The next launch must boot into the server's choice too.
  const cached = await page.evaluate(() =>
    JSON.parse(localStorage.getItem('jarvis_site_theme_boot') || 'null') as { id: string } | null,
  );
  expect(cached?.id).toBe('iron');
});
