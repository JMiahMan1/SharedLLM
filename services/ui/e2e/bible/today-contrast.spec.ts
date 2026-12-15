import { test, expect as baseExpect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockBible } from '../fixtures/bibleMocks';

/**
 * The verse boxes on the Bible Today tab (Verse of the Day, Welcome back,
 * and streak milestone) must keep readable contrast on both dark and light
 * themes. The boxes follow the reader's page tone, so the verse text and
 * reference must meet WCAG AA against the box background.
 */

const expect = baseExpect.configure({ timeout: 15_000 });

async function contrastRatio(
  page: import('@playwright/test').Page,
  selector: string,
): Promise<number> {
  return page.evaluate((sel) => {
    // Any CSS color (rgb(), color(srgb ...), oklch(), color-mix results) to
    // 0-255 RGBA: paint it on a 1px canvas and read the pixel back, so the
    // browser does the conversion instead of a hand-written parser.
    const probe = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    if (!probe) throw new Error('no 2d canvas');
    function parseColor(value: string): [number, number, number, number] {
      probe!.clearRect(0, 0, 1, 1);
      probe!.fillStyle = '#000';
      probe!.fillStyle = value;
      probe!.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = probe!.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    }

    function srgbToLinear(c: number): number {
      const s = c / 255;
      return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    }

    function luminance([r, g, b]: [number, number, number, number]): number {
      return 0.2126 * srgbToLinear(r) + 0.7152 * srgbToLinear(g) + 0.0722 * srgbToLinear(b);
    }

    function composite(
      fg: [number, number, number, number],
      bg: [number, number, number, number],
    ): [number, number, number, number] {
      const a = fg[3] + bg[3] * (1 - fg[3]);
      if (a === 0) return [0, 0, 0, 0];
      return [
        (fg[0] * fg[3] + bg[0] * bg[3] * (1 - fg[3])) / a,
        (fg[1] * fg[3] + bg[1] * bg[3] * (1 - fg[3])) / a,
        (fg[2] * fg[3] + bg[2] * bg[3] * (1 - fg[3])) / a,
        a,
      ];
    }

    function effectiveBackground(el: Element): [number, number, number, number] {
      let bg: [number, number, number, number] = [255, 255, 255, 1];
      const chain: Element[] = [];
      let cur: Element | null = el;
      while (cur) {
        chain.unshift(cur);
        cur = cur.parentElement;
      }
      for (const node of chain) {
        const c = parseColor(getComputedStyle(node).backgroundColor);
        if (c[3] > 0) {
          bg = composite(c, bg);
        }
      }
      return bg;
    }

    const box = document.querySelector(sel);
    if (!box) throw new Error(`missing box: ${sel}`);
    const verseP = box.querySelector('p.font-serif') || box.querySelectorAll('p')[1];
    if (!verseP) throw new Error(`missing verse text in ${sel}`);
    const fg = parseColor(getComputedStyle(verseP).color);
    const bg = effectiveBackground(box);
    const fgEffective = fg[3] < 1 ? composite(fg, bg) : fg;
    const l1 = luminance(fgEffective);
    const l2 = luminance(bg);
    const lighter = Math.max(l1, l2);
    const darker = Math.min(l1, l2);
    return (lighter + 0.05) / (darker + 0.05);
  }, selector);
}

for (const theme of ['aurora', 'earth'] as const) {
  test(`verse boxes meet WCAG AA on ${theme}`, async ({ page }) => {
    test.setTimeout(90_000);
    await mockHome(page, 'admin');
    await mockBible(page);

    await page.addInitScript((t) => {
      localStorage.setItem('jarvis_site_theme_id', t);
    }, theme);

    // Default mock returns a 3-day streak, so VOTD and the milestone box show.
    await page.goto('/bible?ref=Genesis+1');
    await expect(page.getByTestId('bible-tab-today')).toBeVisible();
    await page.getByTestId('bible-tab-today').click();
    await expect(page.getByTestId('bible-votd')).toBeVisible();
    await expect(page.getByTestId('bible-streak-milestone-verse')).toBeVisible();

    for (const selector of [
      '[data-testid="bible-votd"]',
      '[data-testid="bible-streak-milestone-verse"]',
    ]) {
      const ratio = await contrastRatio(page, selector);
      expect(ratio, `${selector} verse contrast on ${theme}`).toBeGreaterThanOrEqual(4.5);
    }

    // The Welcome back box shows when the streak is 0 but days_read > 0.
    await page.route('**/api/bible/daily**', (route) => {
      if (route.request().method() !== 'GET') return route.fulfill({ json: { status: 'ok' } });
      return route.fulfill({
        json: {
          day: '2026-10-13',
          verse_of_day: {
            day: '2026-10-13',
            day_of_year: 1,
            version: 'tst',
            scope: 'all',
            osis: 'Gen',
            book: 'Gen',
            book_name: 'Genesis',
            chapter: 1,
            verse: 3,
            reference: 'Genesis 1:3',
            text: 'Made-up verse 3: a long line of placeholder words so the chapter is taller than any screen it is read on, and the reader has to scroll to reach the end of it.',
            context: null,
          },
          devotional: { day: '2026-10-13', day_of_year: 1, source: 'test', skipped: [], stored: false, entry: null },
          sources: [],
          streaks: { read_streak_current: 0, read_streak_longest: 9, open_streak_current: 4, days_read: 20, chapters_read: 41 },
          position: { book: 'Gen', chapter: 1, verse: 1, version: 'tst', reference: 'Genesis 1' },
          plans: [],
          memory_due: 2,
        },
      });
    });

    await page.goto('/bible?ref=Genesis+1');
    await page.getByTestId('bible-tab-today').click();
    await expect(page.getByTestId('bible-votd')).toBeVisible();
    await expect(page.getByTestId('bible-welcome-back-verse')).toBeVisible();

    for (const selector of [
      '[data-testid="bible-votd"]',
      '[data-testid="bible-welcome-back-verse"]',
    ]) {
      const ratio = await contrastRatio(page, selector);
      expect(ratio, `${selector} verse contrast on ${theme}`).toBeGreaterThanOrEqual(4.5);
    }
  });
}
