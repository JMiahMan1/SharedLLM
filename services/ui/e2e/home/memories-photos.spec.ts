import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectClearOfBottomBar, expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

/** A made-up picture in a colour of its own, so the grid can be judged by eye. */
const picture = (id: number) => {
  const hue = (id * 47) % 360;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop stop-color="hsl(${hue} 60% 62%)"/><stop offset="1" stop-color="hsl(${(hue + 50) % 360} 55% 32%)"/></linearGradient></defs>
    <rect width="640" height="480" fill="url(#g)"/><circle cx="${120 + (id * 37) % 400}" cy="150" r="60" fill="#fff" opacity=".55"/>
    <path d="M0 480 L220 230 L380 400 L470 300 L640 480Z" fill="#000" opacity=".35"/></svg>`;
};
const at = (day: string) => Date.parse(`${day}T14:30:00Z`) / 1000;

test('family photos and my own by month, on this day, and one over the whole screen', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  const all = Array.from({ length: 34 }, (_, i) => ({
    id: i + 1, name: `IMG_${i + 1}.jpg`, source: i % 5 === 0 ? 'mine' : 'family', width: 640, height: 480,
    taken: at(i < 7 ? `2024-08-${20 - i}` : i < 21 ? `2023-12-${String(28 - i).padStart(2, '0')}` : `2014-07-${32 - (i - 20)}`),
  }));
  const months = [{ month: '2024-08', count: 7 }, { month: '2023-12', count: 14 }, { month: '2014-07', count: 13 }];
  const asked: string[] = [];
  await page.route('**/api/memories/photos**', (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/albums')) return route.fulfill({ json: { albums: [] } });
    const one = url.pathname.match(/photos\/(family|mine)\/(\d+)$/);
    if (one) return route.fulfill({ contentType: 'image/svg+xml', body: picture(Number(one[2])) });
    asked.push(url.search);
    const source = url.searchParams.get('source');
    const from = url.searchParams.get('month');
    const list = all.filter((p) => !source || p.source === source);
    const first = from ? list.findIndex((p) => new Date(p.taken * 1000).toISOString().slice(0, 7) <= from) : Number(url.searchParams.get('offset') ?? 0);
    return route.fulfill({ json: {
      sources: { family: { state: 'ready', count: 27, message: '' }, mine: { state: 'ready', count: 7, message: '' } },
      total: list.length, months, offset: first, next_offset: null, photos: list.slice(first), on_this_day: from ? [] : all.slice(24, 27),
    } });
  });
  await page.goto('/memories');
  const section = page.getByTestId('family-photos');
  await expect(section.getByRole('heading', { name: 'August 2024' })).toBeVisible();
  await section.getByTestId('memory-photo').first().scrollIntoViewIfNeeded();
  await expect(section.getByTestId('memory-photo').first().locator('img')).toBeVisible();
  await expect(section.getByTestId('gallery-on-this-day')).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memories-photos');

  await section.getByRole('button', { name: 'Mine', exact: true }).click();
  await expect(section.getByTestId('memory-photo')).toHaveCount(7);
  await section.getByRole('button', { name: 'All', exact: true }).click();
  await section.getByTestId('family-photos-month').selectOption({ label: 'July 2014' });
  await expect(section.getByTestId('memory-photo')).toHaveCount(13);
  expect(asked.some((search) => search.includes('month=2014-07'))).toBe(true);

  await section.getByTestId('memory-photo').first().click();
  const viewer = page.getByTestId('photo-viewer');
  await expect(viewer.locator('img')).toBeVisible();
  const day = viewer.getByTestId('photo-viewer-day');
  const before = await day.textContent();
  await page.keyboard.press('ArrowRight');
  await expect(day).not.toHaveText(before ?? '');
  await expect(viewer.locator('img')).toBeVisible();
  const screen = page.viewportSize();
  expect(await viewer.boundingBox()).toEqual({ x: 0, y: 0, width: screen?.width, height: screen?.height });
  await viewer.getByRole('button', { name: 'Previous photo' }).click();
  await expect(day).toHaveText(before ?? '');
  await expect(viewer.locator('img')).toBeVisible();
  await snap(page, info, 'memories-viewer');
  for (const name of ['More', 'Close', 'Previous photo', 'Next photo', 'Play as a slideshow']) {
    const box = await viewer.getByRole('button', { name }).boundingBox();
    expect(Math.min(box?.width ?? 0, box?.height ?? 0), name).toBeGreaterThanOrEqual(44);
  }
  // The phone's back button closes the photo, not the page.
  await page.goBack();
  await expect(viewer).toHaveCount(0);
  await expect(section).toBeVisible();

  await enlargeText(page, 1.3);
  await section.scrollIntoViewIfNeeded();
  expect((await page.evaluate(findCutText)).filter((line) => !line.startsWith('covered by <a>'))).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await expectClearOfBottomBar(page);
  await snap(page, info, 'memories-large-text');
});
