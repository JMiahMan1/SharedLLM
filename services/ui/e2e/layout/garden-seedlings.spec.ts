import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { settle, shot } from '../fixtures/pageAudit';

/**
 * Seedlings tab: add/advance/promote/delete flows across all hermetic projects.
 * Checks dialogs fit, no sideways scroll, and real state changes via mocked API.
 */

const expect = baseExpect.configure({ timeout: 15_000 });

type Start = {
  id: string;
  seed_packet_id: string | null;
  plant_id: string | null;
  location_id: string | null;
  sowed_date: string;
  method: string;
  seeds_sown: number;
  seeds_from_packet: number;
  medium: string | null;
  heat_mat: boolean;
  grow_light: boolean;
  humidity_dome: boolean;
  expected_germ_start: string | null;
  expected_germ_end: string | null;
  first_sprout_date: string | null;
  sprouted_count: number;
  potted_up_date: string | null;
  harden_off_start: string | null;
  transplanted_date: string | null;
  stage: string;
  notes: string | null;
  created_at: string;
  updated_at: string;
  germination_rate_pct: number | null;
  actual_germ_days: number | null;
  expected_germ_days_min: number | null;
  expected_germ_days_max: number | null;
  batch_title: string | null;
  cultivar_name: string | null;
  plant_name: string | null;
  packet_category: string | null;
  location_name: string | null;
};

function makeStart(overrides: Partial<Start>): Start {
  return {
    id: overrides.id || 's1',
    seed_packet_id: null,
    plant_id: null,
    location_id: 'loc1',
    sowed_date: '2026-03-01',
    method: 'indoor_tray',
    seeds_sown: 10,
    seeds_from_packet: 0,
    medium: 'soil blocks',
    heat_mat: false,
    grow_light: true,
    humidity_dome: false,
    expected_germ_start: '2026-03-08',
    expected_germ_end: '2026-03-15',
    first_sprout_date: null,
    sprouted_count: 0,
    potted_up_date: null,
    harden_off_start: null,
    transplanted_date: null,
    stage: 'sown',
    notes: null,
    created_at: '2026-03-01T00:00:00Z',
    updated_at: '2026-03-01T00:00:00Z',
    germination_rate_pct: null,
    actual_germ_days: null,
    expected_germ_days_min: 7,
    expected_germ_days_max: 14,
    batch_title: null,
    cultivar_name: null,
    plant_name: null,
    packet_category: null,
    location_name: 'Grow Shelf',
    ...overrides,
  };
}

async function assertNoSidewaysScroll(page: Page) {
  const scrollWidth = await page.evaluate(() => {
    const el = document.scrollingElement || document.documentElement;
    return { scrollWidth: el.scrollWidth, clientWidth: el.clientWidth };
  });
  expect(scrollWidth.scrollWidth).toBeLessThanOrEqual(scrollWidth.clientWidth + 2);
}

async function assertDialogFits(page: Page, label: string) {
  const dialog = page.getByRole('dialog', { name: label });
  await expect(dialog).toBeVisible();
  const box = await dialog.boundingBox();
  const vp = page.viewportSize();
  expect(box).not.toBeNull();
  expect(vp).not.toBeNull();
  if (box && vp) {
    expect(box.x).toBeGreaterThanOrEqual(-1);
    expect(box.y).toBeGreaterThanOrEqual(-1);
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width + 2);
    expect(box.y + box.height).toBeLessThanOrEqual(vp.height + 2);
  }
}

test('seedlings: flows, dialogs fit, no sideways scroll @layout', async ({ page }, testInfo) => {
  const consoleErrors: string[] = [];
  page.on('pageerror', (err) => consoleErrors.push(String(err)));

  const packets = [
    { id: 'pkt1', cultivar_name: 'Brandywine', species_ref: 'tomato-brandywine', category: 'vegetable', seeds_remaining: 12 },
    { id: 'pkt2', cultivar_name: 'Genovese', species_ref: 'basil-genovese', category: 'herb', seeds_remaining: 30 },
  ];
  const locations = [{ id: 'loc1', name: 'Grow Shelf', kind: 'shelf', indoor: true }];
  let starts: Start[] = [
    makeStart({ id: 's-sown', stage: 'sown', seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', plant_name: 'Tomato', packet_category: 'vegetable', batch_title: 'Brandywine Tomato', seeds_sown: 6, seeds_from_packet: 6 }),
    makeStart({ id: 's-sprouted', stage: 'sprouted', seed_packet_id: 'pkt2', cultivar_name: 'Genovese', plant_name: 'Basil', packet_category: 'herb', batch_title: 'Genovese Basil', sprouted_count: 4, seeds_sown: 5, seeds_from_packet: 5, first_sprout_date: '2026-03-10', germination_rate_pct: 80 }),
    makeStart({ id: 's-transplant', stage: 'transplanted', seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', plant_name: 'Tomato', packet_category: 'vegetable', batch_title: 'Brandywine Tomato', sprouted_count: 3, seeds_sown: 4, seeds_from_packet: 4, transplanted_date: '2026-04-01' }),
    makeStart({ id: 's-nopacket', stage: 'transplanted', seed_packet_id: null, cultivar_name: null, plant_name: null, packet_category: null, batch_title: null, sprouted_count: 2, seeds_sown: 3, seeds_from_packet: 0 }),
  ];
  let nextId = 100;
  const promoteBodies: Array<Record<string, unknown>> = [];

  // mockHome's catch-all answers anything it has not seen; Playwright checks the
  // most recently registered route first, so the test-specific routes below are
  // registered after it and take precedence for the garden paths they cover.
  await mockHome(page, 'admin');
  // The service answers GET /locations and GET /plants with a bare array; the
  // list endpoints (seed-packets, seed-starts) answer an object with count.
  await page.route('**/api/garden/locations**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(locations) }));
  await page.route('**/api/garden/seed-packets**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seed_packets: packets, count: packets.length }) }));
  await page.route('**/api/garden/seed-advisor/summary**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ household_zone: '7b', last_spring_frost_mmdd: '04-15', first_fall_frost_mmdd: '10-15', sow_now: [{ seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', recommended_method: 'indoor_tray', sow_window_end_mmdd: '04-01' }], sow_next: [], new_cultivar_recommendations: [], active_starts_by_stage: { sown: 1, sprouted: 1, transplanted: 2 }, total_active_starts: 4, zone_configured: true, frost_dates_configured: true }) }));
  await page.route('**/api/garden/species/search**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ results: [{ key: 'tomato-brandywine', species_ref: 'tomato-brandywine', common_name: 'Tomato', scientific_name: 'Solanum lycopersicum', category: 'vegetable' }] }) }));
  await page.route('**/api/garden/plants**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }));

  await page.route('**/api/garden/seed-starts/*/advance-stage**', async (route) => {
    const url = new URL(route.request().url());
    const stage = url.searchParams.get('stage') || 'sprouted';
    const id = url.pathname.split('/').slice(-2)[0];
    starts = starts.map((s) => s.id === id ? { ...s, stage, first_sprout_date: stage === 'sprouted' ? '2026-03-20' : s.first_sprout_date, updated_at: '2026-03-20T00:00:00Z' } : s);
    const row = starts.find((s) => s.id === id);
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(row) });
  });
  await page.route('**/api/garden/seed-starts/*/promote', async (route) => {
    const id = route.request().url().split('/').slice(-2)[0];
    const body = route.request().postDataJSON();
    promoteBodies.push(body);
    starts = starts.map((s) => s.id === id ? { ...s, plant_id: 'plant-new', stage: 'transplanted' } : s);
    const row = starts.find((s) => s.id === id);
    await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ plant: { id: 'plant-new', category: body.category, species_ref: body.species_ref }, seed_start: row }) });
  });
  await page.route('**/api/garden/seed-starts/*', async (route) => {
    const id = route.request().url().split('/').pop()!;
    if (route.request().method() === 'DELETE') {
      starts = starts.filter((s) => s.id !== id);
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    if (route.request().method() === 'PATCH') {
      const body = route.request().postDataJSON();
      starts = starts.map((s) => s.id === id ? { ...s, ...body, updated_at: '2026-03-21T00:00:00Z' } : s);
      const row = starts.find((s) => s.id === id);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(row) });
      return;
    }
    await route.fallback();
  });
  // The list endpoint, with or without a ?stage= query, but no sub-path: the
  // regex must not swallow /{id}, /{id}/advance-stage or /{id}/promote.
  await page.route(/\/api\/garden\/seed-starts(\?.*)?$/, async (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      const packet = packets.find((p) => p.id === body.seed_packet_id);
      const created = makeStart({
        id: `s-new-${nextId++}`,
        seed_packet_id: body.seed_packet_id || null,
        cultivar_name: packet?.cultivar_name || null,
        plant_name: packet ? 'Tomato' : null,
        packet_category: packet?.category || null,
        batch_title: packet ? `${packet.cultivar_name} Tomato` : null,
        location_id: body.location_id || null,
        sowed_date: body.sowed_date,
        method: body.method,
        seeds_sown: body.seeds_sown,
      });
      starts = [created, ...starts];
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) });
      return;
    }
    // GET list
    const url = new URL(route.request().url());
    const stage = url.searchParams.get('stage');
    const filtered = stage ? starts.filter((s) => s.stage === stage) : starts;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seed_starts: filtered, count: filtered.length }) });
  });

  await page.goto('/garden');
  await settle(page);
  await page.getByRole('button', { name: 'Seedlings' }).click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await assertNoSidewaysScroll(page);
  await shot(page, testInfo, 'seedlings-list');

  // Add a batch
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await assertDialogFits(page, 'Add Seed Batch');
  await page.locator('#seed-start-seeds').fill('8');
  await page.getByRole('button', { name: 'Add Batch' }).last().click();
  await expect(page.getByText('Brandywine Tomato').first()).toBeVisible();
  await settle(page);

  // Next stage on a sown card
  const sownCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Brandywine Tomato' }) }).first();
  await sownCard.getByRole('button', { name: 'Next Stage' }).first().click();
  await settle(page);

  // Promote with a packet (transplanted batch with packet)
  const transplantCard = page.getByRole('button', { name: 'Promote' }).first();
  await transplantCard.click();
  await settle(page);
  expect(promoteBodies.length).toBeGreaterThan(0);
  const withPacket = promoteBodies[0];
  expect(withPacket.species_ref).toBe('tomato-brandywine');
  expect(withPacket.category).toBe('vegetable');

  // Promote without a packet -> opens form
  // find the no-packet transplanted card: titled "Home-saved"
  const homeSavedCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Home-saved' }) }).first();
  await homeSavedCard.getByRole('button', { name: 'Promote' }).click();
  await assertDialogFits(page, 'Promote to Plant');
  await page.locator('#promote-species-search').fill('tom');
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByText('Tomato').first().click();
  await page.getByRole('button', { name: 'Promote' }).last().click();
  await settle(page);
  expect(promoteBodies.length).toBeGreaterThan(1);
  const withoutPacket = promoteBodies[promoteBodies.length - 1];
  expect(withoutPacket.species_ref).toBeTruthy();
  expect(withoutPacket.category).toBe('vegetable');

  // Delete with cancel then confirm
  const deleteButtons = page.getByRole('button', { name: 'Delete' });
  await deleteButtons.first().click();
  const alert = page.getByRole('alertdialog', { name: 'Delete Seed Batch?' });
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Cancel' }).click();
  await expect(alert).not.toBeVisible();

  const countBefore = starts.length;
  await deleteButtons.first().click();
  await expect(page.getByRole('alertdialog', { name: 'Delete Seed Batch?' })).toBeVisible();
  await page.getByRole('alertdialog', { name: 'Delete Seed Batch?' }).getByRole('button', { name: 'Delete' }).click();
  await settle(page);
  expect(starts.length).toBeLessThan(countBefore);

  // Empty filter
  await page.getByRole('button', { name: /Hardening Off/i }).click();
  await expect(page.getByText('No batches in this stage')).toBeVisible();
  await assertNoSidewaysScroll(page);
  await shot(page, testInfo, 'seedlings-empty-filter');

  // Dialog fits on small screens (open add dialog again)
  await page.getByRole('button', { name: /Add Batch/i }).first().click();
  await assertDialogFits(page, 'Add Seed Batch');
  const saveBox = await page.getByRole('button', { name: 'Add Batch' }).last().boundingBox();
  const vp = page.viewportSize();
  if (saveBox && vp) {
    expect(saveBox.y + saveBox.height).toBeLessThanOrEqual(vp.height + 2);
  }
  await shot(page, testInfo, 'seedlings-add-dialog');

  // no console errors that are real page crashes (allow some noise)
  const severe = consoleErrors.filter((e) => !/ResizeObserver|favicon/i.test(e));
  expect(severe, `console errors: ${severe.join('\n')}`).toEqual([]);
});
