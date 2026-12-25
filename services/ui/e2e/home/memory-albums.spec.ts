import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const picture = (id: number) => {
  const hue = (id * 61) % 360;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 640 480"><defs><linearGradient id="s" x2="0" y2="1">
    <stop stop-color="hsl(${hue} 70% 65%)"/><stop offset="1" stop-color="hsl(${(hue + 40) % 360} 75% 82%)"/></linearGradient></defs>
    <rect width="640" height="480" fill="url(#s)"/><circle cx="${140 + (id * 83) % 360}" cy="130" r="46" fill="#fff8dc"/>
    <path d="M0 380 L160 220 L300 360 L430 250 L640 400 V480 H0Z" fill="hsl(${(hue + 150) % 360} 35% 35%)"/></svg>`;
};
/** Numbers below 60 are days in 2024; 61, 62, 63 are 2021, 2022, 2023. */
const photo = (id: number, source = id > 100 ? 'mine' : 'family') => ({ id, source, name: `IMG_${id}.jpg`, taken: id > 60 && id < 70 ? Date.UTC(1960 + id, 5, 1) / 1000 : 1_720_000_000 + id * 90_000, width: 1200, height: 900 });
const LONG = 'The long weekend with Grandma and Grandpa at the lake house, everybody, 2024';

/** A small server that remembers: the albums, and what is in them. */
async function family(page: Page) {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  const albums = [
    { id: 2, title: LONG, photos: Array.from({ length: 34 }, (_, i) => i + 1) },
    { id: 1, title: 'Birthdays', photos: [7] },
  ];
  const all = [101, 102, ...Array.from({ length: 34 }, (_, i) => i + 1)].map((id) => photo(id));
  await page.route('**/api/memories/**', async (route) => {
    const request = route.request();
    const method = request.method();
    const { pathname } = new URL(request.url());
    const one = pathname.match(/photos\/(family|mine)\/(\d+)$/);
    if (one) return route.fulfill({ contentType: 'image/svg+xml', body: picture(Number(one[2])) });
    if (pathname.endsWith('/stories')) return route.fulfill({ json: { sources: {}, hidden: [], stories: [{ id: 'year', title: 'Your 2024', subtitle: 'The best of the year', pictures: [photo(1), photo(2), photo(3)] }] } });
    const of = pathname.match(/albums(?:\/(\d+))?(?:\/photos(?:\/(\d+))?)?$/);
    if (!of) return route.fulfill({ json: { sources: { family: { state: 'ready', count: 34, message: '' }, mine: { state: 'ready', count: 2, message: '' } }, total: 36, months: [], offset: 0, next_offset: null, photos: all, on_this_day: [] } });
    const album = albums.find((a) => a.id === Number(of[1]));
    if (!of[1] && method === 'POST') {
      albums.unshift({ id: 3, title: request.postDataJSON().title, photos: [] });
      return route.fulfill({ json: { id: 3 } });
    }
    if (!of[1]) return route.fulfill({ json: { albums: albums.map((a) => ({ id: a.id, title: a.title, made_by: 'Alex', count: a.photos.length, cover: a.photos[0] ?? null, may_change: true })) } });
    if (!album) return route.fulfill({ status: 404, json: { detail: 'This album is not there any more.' } });
    if (pathname.includes('/photos')) {
      // One's own photo goes in as the family's copy, which has another number.
      if (method === 'POST') { const { id } = request.postDataJSON(); album.photos.push(id > 100 ? id - 50 : id); }
      else album.photos = album.photos.filter((id) => id !== Number(of[2]));
      return route.fulfill({ json: { ok: true, new: true } });
    }
    if (method === 'PUT') album.title = request.postDataJSON().title;
    if (method === 'DELETE') albums.splice(albums.indexOf(album), 1);
    return route.fulfill({ json: method === 'GET' ? { id: album.id, title: album.title, made_by: 'Alex', may_change: true, photos: album.photos.map((id) => ({ ...photo(id, 'family'), may_remove: id !== 7 })) } : { ok: true } });
  });
  return albums;
}

/** Closed, and the step the open screen had in the history is given back. */
async function closeViewer(page: Page) {
  await page.getByRole('button', { name: 'Close', exact: true }).click();
  await expect.poll(() => page.evaluate(() => Boolean(history.state?.backCloses))).toBe(false);
}

test('make an album, fill it with own and family photos, and take one out again', async ({ page }, info) => {
  const albums = await family(page);
  await page.goto('/memories');
  await expect(page.getByTestId('memory-album')).toHaveCount(2);
  await page.getByTestId('memory-albums').scrollIntoViewIfNeeded();
  await snap(page, info, 'albums-row');

  await page.getByRole('button', { name: 'New album' }).click();
  await page.getByLabel('Name of the album').fill('Snow days');
  await page.getByRole('button', { name: 'Make the album' }).click();
  await expect(page.getByRole('heading', { name: 'Snow days' })).toBeVisible();
  await expect(page.getByText('Nothing in this album yet')).toBeVisible();
  await snap(page, info, 'album-empty');

  await page.getByRole('button', { name: 'Add photos' }).click();
  await expect(page.getByTestId('album-bar')).toContainText('Tap the photos for "Snow days"');
  await page.getByTestId('family-photos').getByTestId('memory-photo').nth(0).click();
  await page.getByTestId('family-photos').getByTestId('memory-photo').nth(3).click();
  await expect(page.getByTestId('album-bar')).toContainText('2 chosen. The family gets a copy of your own.');
  await snap(page, info, 'album-choosing');
  await page.getByTestId('album-bar').getByRole('button', { name: 'Add', exact: true }).click();
  await expect(page.getByTestId('album-page').getByTestId('memory-photo')).toHaveCount(2);
  expect(albums[0].photos).toEqual([51, 2]);

  await page.getByTestId('memory-photo').first().click();
  await page.getByRole('button', { name: 'More', exact: true }).click();
  await page.getByRole('button', { name: 'Take out of this album' }).click();
  await expect.poll(() => albums[0].photos.length).toBe(1);
  await closeViewer(page);
  await expect(page.getByTestId('memory-photo')).toHaveCount(1);

  // The phone's back button leads to all memories, not out of the app.
  await page.goBack();
  await expect(page.getByTestId('memory-albums')).toBeVisible();
});

test('a photo goes into an album from its own screen, which says what is shared', async ({ page }, info) => {
  const albums = await family(page);
  await page.goto('/memories');
  await page.getByTestId('family-photos').getByTestId('memory-photo').first().click();
  await page.getByRole('button', { name: 'More', exact: true }).click();
  await page.getByTestId('photo-viewer-panel').getByRole('button', { name: 'Add to an album' }).click();
  await expect(page.getByTestId('album-picker')).toContainText('so the family gets a copy');
  await snap(page, info, 'album-picker');
  await page.getByTestId('album-picker').getByRole('button', { name: /Birthdays/ }).click();
  await expect(page.getByText('The photo is in "Birthdays"')).toBeVisible();
  expect(albums[1].photos).toEqual([7, 51]);
  await closeViewer(page);

  // The same for several at once.
  await page.getByTestId('choose-for-album').click();
  await page.getByTestId('family-photos').getByTestId('memory-photo').nth(4).click();
  await page.getByTestId('album-bar').getByRole('button', { name: 'Add', exact: true }).click();
  await page.getByTestId('album-picker').getByRole('button', { name: /Birthdays/ }).click();
  await expect(page.getByTestId('album-bar')).toHaveCount(0);
  expect(albums[1].photos).toEqual([7, 51, 3]);
});

test('a long album reads well, plays, is renamed and deleted', async ({ page }, info) => {
  const albums = await family(page);
  await page.goto('/memories?album=2');
  await expect(page.getByRole('heading', { name: LONG })).toBeVisible();
  await expect(page.getByTestId('album-page')).toContainText('34 photos, album by Alex');
  await snap(page, info, 'album-open');
  await expectNoHorizontalOverflow(page);
  await page.getByRole('button', { name: 'Play', exact: true }).click();
  await expect(page.getByTestId('story-title')).toHaveText(LONG);
  await expect(page.getByTestId('photo-viewer').getByRole('img')).toBeVisible();
  await snap(page, info, 'album-playing');
  await closeViewer(page);

  await page.getByRole('button', { name: 'Rename' }).click();
  await page.getByLabel('Name of the album').fill('Lake house');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('heading', { name: 'Lake house' })).toBeVisible();
  await enlargeText(page, 1.3);
  expect(await page.evaluate(findCutText)).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByRole('button', { name: 'Delete the album' }).click();
  await expect(page.getByTestId('memory-album')).toHaveCount(1);
  expect(albums.map((a) => a.title)).toEqual(['Birthdays']);
  await page.goto('/memories?album=2');
  await expect(page.getByText('This album is not there any more.')).toBeVisible();
});

test('an album can be seen year by year, and a story kept as an album', async ({ page }, info) => {
  const albums = await family(page);
  albums[1].photos = [61, 62, 63, 7];
  await page.goto('/memories?album=1');
  await page.getByRole('button', { name: 'Year by year' }).click();
  await expect(page.getByTestId('photo-viewer-day')).toContainText('2021');
  await expect(page.getByTestId('story-progress').locator('span')).toHaveCount(4);
  await closeViewer(page);

  await page.goto('/memories');
  await page.getByTestId('memory-story').click();
  await page.getByRole('button', { name: 'More', exact: true }).click();
  await page.getByRole('button', { name: /Keep all 3 photos/ }).click();
  await page.getByRole('button', { name: 'New album' }).last().click();
  await page.getByLabel('Name of the album').fill('Our 2024');
  await snap(page, info, 'story-to-album');
  await page.getByRole('button', { name: 'Make the album' }).click();
  await expect(page.getByText('3 photos are in "Our 2024"')).toBeVisible();
  expect(albums[0]).toMatchObject({ title: 'Our 2024', photos: [1, 2, 3] });
});
