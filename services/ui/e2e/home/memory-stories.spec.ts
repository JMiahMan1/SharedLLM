import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

/** A made-up landscape in colours of its own. */
const picture = (id: number) => {
  const hue = (id * 61) % 360;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 640 480"><defs><linearGradient id="s" x2="0" y2="1">
    <stop stop-color="hsl(${hue} 70% 70%)"/><stop offset="1" stop-color="hsl(${(hue + 40) % 360} 75% 82%)"/></linearGradient></defs>
    <rect width="640" height="480" fill="url(#s)"/><circle cx="${140 + (id * 83) % 360}" cy="130" r="46" fill="#fff8dc"/>
    <path d="M0 330 L160 200 L300 320 L430 180 L640 340 V480 H0Z" fill="hsl(${(hue + 200) % 360} 30% 42%)"/><path d="M0 390 Q200 330 640 400 V480 H0Z" fill="hsl(${(hue + 120) % 360} 35% 30%)"/></svg>`;
};
const at = (day: string) => Date.parse(`${day}T14:30:00Z`) / 1000;
const some = (first: number, count: number, day: string, more = {}) => Array.from({ length: count }, (_, i) => ({
  id: first + i, source: i % 4 === 3 ? 'mine' : 'family', name: `IMG_${first + i}.jpg`, taken: at(day) + i * 600, ...more }));

test('stories play by themselves, and take hearts and words', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  let hidden: object[] = [];
  const words = [{ id: 1, name: 'Grandma', text: 'The year the tree fell over, twice. Nobody was hurt, and we laughed until midnight!', at: at('2025-01-02'), may_erase: false }];
  let hearts = ['Molly', 'Sam'];
  await page.route('**/api/memories/**', async (route) => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith('/albums')) return route.fulfill({ json: { albums: [] } });
    const one = pathname.match(/photos\/(family|mine)\/(\d+)$/);
    if (one) return route.fulfill({ contentType: 'image/svg+xml', body: picture(Number(one[2])) });
    if (pathname.endsWith('/stories')) {
      return route.fulfill({ json: { sources: {}, hidden, stories: [
        { id: 'day', title: 'On this day', subtitle: '2023, 2021', pictures: some(1, 6, '2023-12-25', { hearts: 2, words: 1 }) },
        { id: 'holiday-christmas', title: 'Christmas through the years', subtitle: '7 years, 2014 to 2024', pictures: some(20, 30, '2019-12-24') },
        { id: 'week-2022', title: 'This week', subtitle: '3 years ago', pictures: some(60, 5, '2022-12-23') },
        { id: 'month-2026-11', title: 'November', subtitle: '2026', pictures: some(70, 9, '2026-11-04') },
        { id: 'year-2026', title: 'Our 2026', subtitle: 'The year in pictures', pictures: some(90, 40, '2026-07-04') },
      ] } });
    }
    if (pathname.endsWith('/heart')) hearts = request.method() === 'PUT' ? [...hearts, 'Alex'] : hearts.filter((n) => n !== 'Alex');
    if (pathname.endsWith('/words')) words.push({ id: 2, name: 'Alex', text: request.postDataJSON().text, at: at('2026-12-25'), may_erase: true });
    if (pathname.endsWith('/hide')) hidden = [{ kind: 'day', what: '2023-12-25', everyone: true }];
    if (pathname.endsWith('/bring-back')) { hidden = []; return route.fulfill({ json: { status: 'ok' } }); }
    if (/\/(heart|words|marks|hide)$/.test(pathname)) return route.fulfill({ json: { hearts, hearted: hearts.includes('Alex'), words } });
    return route.fulfill({ json: { sources: { family: { state: 'ready', count: 9, message: '' }, mine: { state: 'ready', count: 3, message: '' } }, total: 12, months: [], offset: 0, next_offset: null, photos: some(1, 12, '2026-12-20', { hearts: 1 }), on_this_day: [] } });
  });
  await page.goto('/memories');
  const cards = page.getByTestId('memory-story');
  await expect(cards).toHaveCount(5);
  await expect(cards.first().locator('img')).toBeVisible();
  await page.getByTestId('memory-photo').first().scrollIntoViewIfNeeded();
  await expect(page.getByTestId('memory-photo').first().locator('img')).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-stories');

  await cards.first().click();
  const viewer = page.getByTestId('photo-viewer');
  await expect(viewer.getByTestId('story-title')).toHaveText('On this day');
  await expect(viewer.getByRole('img')).toBeVisible();
  await page.waitForTimeout(1200);
  await snap(page, info, 'memory-story-playing');
  const reached = viewer.getByTestId('story-progress').locator('.bg-white');
  await expect(reached).toHaveCount(2, { timeout: 9000 });
  // A tap on the right goes on, on the left back, in the middle stops.
  const { width, height } = page.viewportSize()!;
  await page.mouse.click(width / 2, height * 0.45);
  await expect(viewer.getByRole('button', { name: 'Play as a slideshow' })).toBeVisible();
  await page.mouse.click(width * 0.9, height * 0.45);
  await expect(reached).toHaveCount(3);
  await page.mouse.click(width * 0.1, height * 0.45);
  await expect(reached).toHaveCount(2);

  await viewer.getByRole('button', { name: 'Give a heart' }).click();
  await expect(viewer.getByRole('button', { name: 'Take the heart back' })).toContainText('3');
  await viewer.getByRole('button', { name: /What was written/ }).click();
  await viewer.getByRole('textbox', { name: 'Write something about this photo' }).fill('And the cat sat in the box all day.');
  await viewer.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(viewer.getByText('And the cat sat in the box all day.')).toBeVisible();
  await expect(viewer.getByText('Loved by Molly, Sam and Alex')).toBeVisible();
  await snap(page, info, 'memory-words');
  await page.keyboard.press('Escape');
  await expect(viewer.getByTestId('photo-viewer-panel')).toHaveCount(0);

  await enlargeText(page, 1.3);
  await viewer.getByRole('button', { name: 'More' }).click();
  for (const button of await viewer.getByRole('button').all()) {
    const box = await button.boundingBox();
    expect(Math.min(box?.width ?? 0, box?.height ?? 0), await button.innerText()).toBeGreaterThanOrEqual(44);
  }
  expect(await page.evaluate(findCutText)).toEqual([]);
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-more-large-text');
  await viewer.getByRole('button', { name: 'Do not show this day as a memory' }).click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await expect(viewer).toHaveCount(0);
  await page.getByRole('button', { name: 'Hidden from stories (1)' }).click();
  await expect(page.getByText('Monday, December 25, 2023')).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-hidden-large-text');
  await page.getByRole('button', { name: /^Bring back/ }).click();
  await expect(page.getByRole('button', { name: /Hidden from stories/ })).toHaveCount(0);

  await page.getByTestId('choose-to-share').click();
  await page.getByTestId('memory-photo').first().click();
  await expect(page.getByTestId('share-bar')).toContainText('1 chosen');
  await expectNoHorizontalOverflow(page);
  await snap(page, info, 'memory-choose-large-text');
});

test("the morning's notice opens its story, and the phone's back button closes it", async ({ page }) => {
  await mockHome(page, 'member');
  await mockFamilyPages(page);
  await page.route('**/api/memories/**', async (route) => {
    const { pathname } = new URL(route.request().url());
    if (/photos\/(family|mine)\/\d+$/.test(pathname)) return route.fulfill({ contentType: 'image/svg+xml', body: picture(3) });
    if (pathname.endsWith('/stories')) return route.fulfill({ json: { sources: {}, hidden: [], stories: [{ id: 'day', title: 'On this day', subtitle: '2023', pictures: some(1, 6, '2023-12-25') }] } });
    return route.fulfill({ json: { sources: {}, total: 0, months: [], offset: 0, next_offset: null, photos: [], on_this_day: [] } });
  });
  await page.goto('/memories?story=day');
  await expect(page.getByTestId('photo-viewer').getByTestId('story-title')).toHaveText('On this day');
  await page.goBack();
  await expect(page.getByTestId('photo-viewer')).toHaveCount(0);
  await expect(page.getByTestId('memory-story')).toHaveCount(1);
  await expect(page).toHaveURL(/\/memories$/);
});
