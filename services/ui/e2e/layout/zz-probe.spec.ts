import { test } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockFamilyPages } from '../fixtures/familyPagesMocks';
import { quietHotReload, settle } from '../fixtures/pageAudit';

// TEMPORARY probe: which boxes are wider than the viewport on the chat tab?
test('probe widths', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockFamilyPages(page, {});
  await page.goto('/family?tab=chat');
  await page.getByTestId('family-page').waitFor();
  await settle(page);
  const info = await page.evaluate(() => {
    const pick = (sel: string) => {
      const el = document.querySelector<HTMLElement>(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return { sel, left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width), scrollW: el.scrollWidth, clientW: el.clientWidth, ox: s.overflowX, oy: s.overflowY };
    };
    const rows = [...document.querySelectorAll('ul[aria-label="Conversations"] > li > button')].slice(0, 2).map((b) => {
      const r = b.getBoundingClientRect();
      const spans = [...b.querySelectorAll('span')].filter((sp) => (sp.textContent ?? '').length > 10).slice(0, 4).map((sp) => ({ t: (sp.textContent ?? '').slice(0, 30), right: Math.round(sp.getBoundingClientRect().right), sw: sp.scrollWidth, cw: sp.clientWidth }));
      return { row: Math.round(r.width), right: Math.round(r.right), spans };
    });
    return {
      vw: document.documentElement.clientWidth,
      boxes: ['.family-page', '[data-testid="family-page"]', 'main', '[data-testid="chat-panel"]', 'aside', 'ul[aria-label="Conversations"]', '[data-testid="family-dashboard-widgets"]'].map(pick),
      rows,
      widest: [...document.querySelectorAll('[data-testid="family-page"] *')].filter((el) => el.getBoundingClientRect().right > document.documentElement.clientWidth + 1).slice(0, 8).map((el) => `${el.tagName}.${String(el.className).slice(0, 60)} right=${Math.round(el.getBoundingClientRect().right)}`),
    };
  });
  console.log(JSON.stringify(info, null, 1));
});
