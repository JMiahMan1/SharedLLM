import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const picture = (id: number) => {
  const hue = (id * 61) % 360;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 640 480"><defs><linearGradient id="s" x2="0" y2="1">
    <stop stop-color="hsl(${hue} 70% 70%)"/><stop offset="1" stop-color="hsl(${(hue + 40) % 360} 75% 82%)"/></linearGradient></defs>
    <rect width="640" height="480" fill="url(#s)"/><circle cx="${140 + (id * 83) % 360}" cy="130" r="46" fill="#fff8dc"/></svg>`;
};

const longTitle = 'A'.repeat(80);

test('family albums show covers, open, and play as slideshow', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  const albums = [{ id: 1, title: longTitle, maker: 'alex', at: 1, photo_count: 3 }];
  const albumPhotos = [
    { id: 1, source: 'family', name: 'IMG_1.jpg', taken: 1700000000, width: 1200, height: 900, order_idx: 0, added_by: 'alex' },
    { id: 2, source: 'family', name: 'IMG_2.jpg', taken: 1700001000, width: 1200, height: 900, order_idx: 1, added_by: 'alex' },
    { id: 3, source: 'family', name: 'IMG_3.jpg', taken: 1700002000, width: 1200, height: 900, order_idx: 2, added_by: 'alex' },
  ];
  await page.route('**/api/memories/**', async (route) => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    const one = pathname.match(/photos\/(family|mine)\/(\d+)$/);
    if (one) return route.fulfill({ contentType: 'image/svg+xml', body: picture(Number(one[2])) });
    if (pathname.endsWith('/stories')) {
      return route.fulfill({ json: { sources: {}, hidden: [], stories: [] } });
    }
    if (pathname.endsWith('/albums/1/photos')) {
      return route.fulfill({ json: { photos: albumPhotos } });
    }
    if (pathname.endsWith('/albums')) {
      return route.fulfill({ json: { albums } });
    }
    if (/\/(heart|words|marks|hide)$/.test(pathname)) return route.fulfill({ json: { hearts: [], hearted: false, words: [] } });
    return route.fulfill({ json: { sources: { family: { state: 'ready', count: 3, message: '' } }, total: 3, months: [], offset: 0, next_offset: null, photos: albumPhotos, on_this_day: [] } });
  });

  await page.goto('/memories');
  const album = page.getByTestId('memory-album').first();
  await expect(album).toBeVisible();
  await expect(album).toContainText('A'.repeat(20)); // long title shown (truncated visually)
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-albums');

  await album.click();
  await expect(page.getByRole('heading', { name: longTitle })).toBeVisible();
  await expect(page.getByTestId('album-slideshow')).toBeVisible();
  await snap(page, info, 'memory-album-open');

  await enlargeText(page, 1.3);
  const cut = (await page.evaluate(findCutText)) as string[];
  // Only fail on cut/overflow caused by this album view (80-char title), not unrelated page chrome.
  expect(cut.filter((t) => t.includes('AAAA'))).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-album-large-text');

  await page.getByRole('button', { name: 'Rename' }).click();
  await expect(page.getByLabel('Album name')).toBeVisible();
  await snap(page, info, 'memory-album-rename');

  await page.getByTestId('album-slideshow').click();
  const viewer = page.getByTestId('photo-viewer');
  await expect(viewer).toBeVisible();
  await snap(page, info, 'memory-album-slideshow');
});
