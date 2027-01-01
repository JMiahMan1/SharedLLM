import { test, expect } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { expectNoHorizontalOverflow, snap } from '../fixtures/layoutChecks';
import { enlargeText, findCutText } from '../fixtures/cutText';

const frame = (id: string, name: string, last_result = '') => ({ id, name, paired: true, last_result, last_error: '', last_sent_at: null });
const PHOTO = '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900"><rect width="1200" height="900" fill="#7fb0d8"/><circle cx="600" cy="420" r="160" fill="#f4d35e"/></svg>';

test('a parent adds a picture frame, sends a photo to it, renames and removes it', async ({ page }, info) => {
  await mockHome(page, 'admin');
  await mockFamilyPages(page);
  let frames = [frame('f1', "Grandma and Grandpa's kitchen table frame", 'Waiting for the frame to come online.')];
  const sent: object[] = [];
  await page.route('**/api/memories/**', async (route) => {
    const { pathname } = new URL(route.request().url());
    if (/photos\/family\/\d+$/.test(pathname)) return route.fulfill({ contentType: 'image/svg+xml', body: PHOTO });
    if (pathname.endsWith('/stories')) return route.fulfill({ json: { sources: {}, stories: [], hidden: [] } });
    return route.fulfill({ json: { sources: { family: { state: 'ready', count: 2, message: '' } }, total: 2, months: [], offset: 0, next_offset: null, on_this_day: [],
      photos: [
        { id: 7, source: 'family', name: 'IMG_7.jpg', taken: 1_790_000_000 },
        { id: 8, source: 'family', name: 'IMG_8.jpg', taken: 1_789_000_000 },
      ] } });
  });
  await page.route('**/api/frames**', async (route) => {
    const request = route.request();
    const id = new URL(request.url()).pathname.split('/')[3];
    if (request.url().endsWith('/memories')) {
      sent.push({ id, ...request.postDataJSON() });
      return route.fulfill({ status: id === 'f1' ? 202 : 200, json: { status: id === 'f1' ? 'queued' : 'sent' } });
    }
    if (request.method() === 'POST') {
      const { name, code } = request.postDataJSON();
      if (code !== '12345678') return route.fulfill({ status: 400, json: { detail: 'That code was not accepted. Check the code on the frame and try again.' } });
      frames.push(frame('f2', name, 'Paired'));
      return route.fulfill({ json: { frame: frames[1] } });
    }
    if (request.method() === 'PATCH') {
      frames = frames.map((one) => (one.id === id ? { ...one, name: request.postDataJSON().name } : one));
      return route.fulfill({ json: { frame: frames.find((one) => one.id === id) } });
    }
    if (request.method() === 'DELETE') frames = frames.filter((one) => one.id !== id);
    return route.fulfill({ json: { frames } });
  });

  await page.goto('/memories');
  const box = page.getByTestId('picture-frames');
  await expect(box.getByTestId('picture-frame')).toHaveCount(1);
  await box.getByRole('button', { name: 'Add a frame' }).click();
  await box.getByLabel('Code on the frame').fill('1111 2222');
  await box.getByLabel('What to call it').fill('Living room');
  await box.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(box.getByRole('alert')).toContainText('not accepted');
  await expect(box.getByLabel('Code on the frame')).toHaveValue('');
  await box.scrollIntoViewIfNeeded();
  await snap(page, info, 'picture-frames-adding');
  await box.getByLabel('Code on the frame').fill('1234 5678');
  await box.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(box.getByTestId('picture-frame')).toHaveCount(2);

  await page.getByTestId('memory-photo').first().click();
  const viewer = page.getByTestId('photo-viewer');
  await viewer.getByRole('button', { name: 'More' }).click();
  await viewer.getByLabel('Caption (optional)').fill('From the lake');
  await viewer.getByRole('button', { name: /Send to Living room/ }).click();
  await expect(page.getByText('Living room has the photo')).toBeVisible();
  await viewer.getByRole('button', { name: /Send to Grandma/ }).click();
  await expect(page.getByText(/is off right now. It gets the photo/)).toBeVisible();
  expect(sent).toEqual([
    { id: 'f2', source: 'family', file_id: 7, caption: 'From the lake' },
    { id: 'f1', source: 'family', file_id: 7 },
  ]);
  await snap(page, info, 'picture-frames-send');
  await viewer.getByRole('button', { name: 'Close' }).click();

  await page.getByRole('button', { name: 'Send to a frame' }).click();
  const bar = page.getByTestId('frame-send-bar');
  await bar.getByLabel('Picture frame').selectOption('f2');
  await bar.getByLabel('Caption').fill('Holiday');
  await page.getByTestId('memory-photo').nth(0).click();
  await page.getByTestId('memory-photo').nth(1).click();
  await bar.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(page.getByText('2 photos sent to Living room.')).toBeVisible();
  expect(sent.slice(2)).toEqual([
    { id: 'f2', source: 'family', file_id: 7, caption: 'Holiday' },
    { id: 'f2', source: 'family', file_id: 8, caption: 'Holiday' },
  ]);

  await enlargeText(page, 1.3);
  await box.getByRole('button', { name: 'Rename Living room' }).click();
  await box.getByLabel('New name').fill('Hallway');
  await box.getByRole('button', { name: 'Save' }).click();
  await expect(box.getByText('Hallway')).toBeVisible();
  await box.getByRole('button', { name: 'Remove Hallway' }).click();
  for (const button of await box.getByRole('button').all()) expect((await button.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  // At the end of the page nothing may lie under the bar; in the middle, the page passes behind it.
  await page.getByTestId('memories-page').evaluate((end) => end.scrollIntoView({ block: 'end', behavior: 'instant' }));
  expect((await page.evaluate(findCutText)).filter((one) => !/covered by <(nav|a|header)>/.test(one))).toEqual([]);
  const remove = box.getByRole('button', { name: 'Remove it' });
  await remove.evaluate((button) => button.scrollIntoView({ block: 'center', behavior: 'instant' }));
  await remove.click({ trial: true });
  await expectNoHorizontalOverflow(page);
  await box.scrollIntoViewIfNeeded();
  await snap(page, info, 'picture-frames-remove-large-text');
  await box.getByRole('button', { name: 'Remove it' }).click();
  await expect(box.getByTestId('picture-frame')).toHaveCount(1);
});

test('without a frame, a family member sees nothing about frames', async ({ page }) => {
  await mockHome(page, 'member');
  await mockFamilyPages(page);
  await page.goto('/memories');
  await expect(page.getByTestId('family-awards')).toBeVisible();
  await expect(page.getByTestId('picture-frames')).toHaveCount(0);
});
