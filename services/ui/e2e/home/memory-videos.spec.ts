import { readFileSync } from 'node:fs';
import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';

const CLIP = readFileSync(new URL('../fixtures/clip.webm', import.meta.url));
const STILL = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#7aa5c9"/></svg>';

test('a video plays between the photos, and the show goes on when it is over', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  const photos = [
    { id: 1, source: 'family', name: 'beach.webm', taken: 1_720_000_300, video: true },
    { id: 2, source: 'family', name: 'b.jpg', taken: 1_720_000_200 },
    { id: 3, source: 'family', name: 'broken.mp4', taken: 1_720_000_100, video: true },
  ];
  await page.route('**/api/memories/**', async (route) => {
    const { pathname, searchParams } = new URL(route.request().url());
    if (pathname.endsWith('/address')) return route.fulfill({ json: { path: `${pathname.replace('/address', '')}?user=alex&mt=signed` } });
    if (pathname.endsWith('/videos/family/1')) {
      expect(searchParams.get('mt')).toBe('signed');
      return route.fulfill({ contentType: 'video/webm', body: CLIP });
    }
    if (pathname.includes('/videos/')) return route.fulfill({ status: 404, json: {} });
    // Nextcloud has no still of the third one.
    if (/photos\/family\/\d+$/.test(pathname)) return pathname.endsWith('/3') ? route.fulfill({ status: 404, json: {} }) : route.fulfill({ contentType: 'image/svg+xml', body: STILL });
    if (pathname.endsWith('/stories')) return route.fulfill({ json: { sources: {}, hidden: [], stories: [] } });
    if (pathname.endsWith('/albums')) return route.fulfill({ json: { albums: [] } });
    return route.fulfill({ json: { sources: { family: { state: 'ready', count: 3, message: '' } }, total: 3, months: [], offset: 0, next_offset: null, photos, on_this_day: [] } });
  });
  await page.goto('/memories');
  const tiles = page.getByTestId('family-photos').getByTestId('memory-photo');
  await expect(tiles.getByTestId('video-sign')).toHaveCount(2);
  await tiles.first().scrollIntoViewIfNeeded();
  await snap(page, info, 'video-tiles');
  await tiles.first().click();
  const video = page.getByTestId('memory-video');
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeGreaterThan(0.1);
  await snap(page, info, 'video-playing');
  await expectNoHorizontalOverflow(page);
  await page.getByRole('button', { name: 'More', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Save this video' })).toBeVisible();
  await page.getByRole('button', { name: 'More', exact: true }).click();

  await page.getByRole('button', { name: 'Play as a slideshow' }).click();
  await video.evaluate((v: HTMLVideoElement) => { v.currentTime = 0; void v.play(); });
  await expect(page.getByTestId('photo-viewer').locator('img')).toBeVisible({ timeout: 10_000 });
  await page.getByRole('button', { name: 'Next photo' }).click();
  await expect(page.getByText('This video could not be played here.')).toBeVisible({ timeout: 10_000 });
  await snap(page, info, 'video-broken');
});
