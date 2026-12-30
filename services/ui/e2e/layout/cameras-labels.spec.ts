import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Cameras page: grid, sleeping/battery camera, and the feed modal. Every label
 * is 12 px or larger, nothing cut off or overlapping, at 100% and 130% text.
 * All names and places are made up.
 */
const expect = baseExpect.configure({ timeout: 30_000 });

interface Run { errors: string[]; found: string[] }

const CAMERAS = [
  {
    entity_id: 'camera.front_porch',
    name: 'Front porch camera',
    area: 'Front porch',
    platform: 'reolink',
    state: 'idle',
    recordings: true,
    live: ['h264'],
    stream: 'camera',
    snapshot_interval: 10,
    battery: false,
    sleeping: false,
    model: 'RLC-810A',
    realtime: null,
    rotation: 0,
  },
  {
    entity_id: 'camera.garden_gate',
    name: 'Garden gate battery camera with a very long name',
    area: 'Garden gate by the back fence',
    platform: 'reolink',
    state: 'idle',
    recordings: true,
    live: ['h264'],
    stream: 'snapshots',
    snapshot_interval: 30,
    battery: true,
    sleeping: true,
    model: 'Argus 3 Pro',
    realtime: null,
    rotation: 0,
  },
];

async function mockCameras(page: Page): Promise<void> {
  await page.route('**/api/cameras/*/recordings*', (route) =>
    route.fulfill({ json: { entity_id: 'camera.front_porch', start: '', end: '', recordings: [] } }),
  );
  await page.route('**/api/cameras', (route) =>
    route.fulfill({ json: { cameras: CAMERAS } }),
  );
}

async function startMocks(page: Page): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error' && /React UI error|Uncaught|is not a function|Cannot read prop/.test(m.text())) {
      errors.push(m.text().slice(0, 400));
    }
  });
  await quietHotReload(page);
  return { errors, found: [] };
}

async function look(page: Page, where: string, zoom: number, info: TestInfo): Promise<string[]> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText), ...await page.evaluate(findCollisions)].map(
    (f) => `${where}: ${f}`,
  );
  await expectNoHorizontalOverflow(page);
  if (info.project.use.hasTouch) {
    await expectTapTargets(page.locator('body'));
  } else {
    await expectTapTargets(page.locator('main'));
  }
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3200 });
  await page.waitForTimeout(150);
  await shot(page, info, where);
  await page.setViewportSize(size);
  return found;
}

async function camerasPage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const run = await startMocks(page);

  // Grid view with a normal camera and a sleeping battery camera.
  await mockHome(page, 'admin');
  await mockCameras(page);
  await page.goto('/cameras');
  await page.waitForLoadState('networkidle');
  await expect(page.getByText('Front porch camera')).toBeVisible();
  run.found.push(...await look(page, 'cameras-grid', zoom, info));

  // Open the feed modal for the normal camera.
  await mockHome(page, 'admin');
  await mockCameras(page);
  await page.goto('/cameras');
  await page.waitForLoadState('networkidle');
  await page.getByRole('button', { name: 'Open Front porch camera' }).click();
  await expect(page.getByRole('dialog', { name: 'Front porch camera' })).toBeVisible();
  run.found.push(...await look(page, 'cameras-feed', zoom, info));

  return run;
}

function pageTests(desc: string, visit: (page: Page, zoom: number, info: TestInfo) => Promise<Run>): void {
  test.describe(desc, () => {
    test.describe.configure({ timeout: 180_000 });

    for (const zoom of [1, 1.3]) {
      test(`${desc} at 360px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(!['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name), 'sets its own phone size');
        await page.setViewportSize({ width: 360, height: 740 });
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} at 320px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(!['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name), 'sets its own phone size');
        await page.setViewportSize({ width: 320, height: 740 });
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`${desc} on hermetic-desktop with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-desktop', 'desktop only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} on hermetic-tablet-portrait with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-tablet-portrait', 'tablet only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} on hermetic-tablet-landscape with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-tablet-landscape', 'tablet landscape only');
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
    }
  });
}

pageTests('Cameras page readable labels', camerasPage);
