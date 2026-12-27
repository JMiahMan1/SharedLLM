import { test, expect } from '@playwright/test';
import { findCutText } from '../fixtures/cutText';

/**
 * The measuring code itself: a row that slides sideways is no fault, so nobody has to take one
 * out to please a test. Words that really are covered inside such a row are still found.
 */
const row = (cover: string) => `<body style="margin:0;font:16px sans-serif">
  <div style="display:flex">
    <div style="position:relative;width:200px;flex:none">
      <ol class="overflow-x-auto" style="display:flex;overflow-x:auto;margin:0;padding:0;list-style:none">
        ${['1 PM', '2 PM', '3 PM', '4 PM', '5 PM'].map((h) => `<li style="flex:none;width:60px">${h}</li>`).join('')}
      </ol>${cover}
    </div>
    <div style="width:160px;height:40px;background:#ddd">Chores</div>
  </div></body>`;

test('an hour that has slid past the edge of its row is not covered', async ({ page }) => {
  await page.setContent(row(''));
  expect(await page.evaluate(findCutText, 'body')).toEqual([]);
});

test('an hour under something else in the same row is still found', async ({ page }) => {
  await page.setContent(row('<div style="position:absolute;inset:0 auto 0 0;width:55px;background:#ddd">Now</div>'));
  expect((await page.evaluate(findCutText, 'body')).join('\n')).toMatch(/covered by .*"1 PM"/);
});
