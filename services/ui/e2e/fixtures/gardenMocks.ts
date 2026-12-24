import type { Page } from '@playwright/test';
import { mockHome } from './homeMocks';

/**
 * Garden mocks shared by the Seedlings e2e tests.
 *
 * Re-exports the general Home mocks (browser/API) and then layers the garden-
 * specific routes on top: locations, seed packets, seed starts, the advisor
 * summary, species search and plants. Playwright checks the most recently
 * registered route first, so the garden-specific routes below take precedence
 * for the garden paths they cover.
 */

export type Start = {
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

export function makeStart(overrides: Partial<Start>): Start {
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

export const PACKETS = [
  { id: 'pkt1', cultivar_name: 'Brandywine', species_ref: 'tomato-brandywine', category: 'vegetable', seeds_remaining: 12 },
  { id: 'pkt2', cultivar_name: 'Genovese', species_ref: 'basil-genovese', category: 'herb', seeds_remaining: 30 },
];

export const LOCATIONS = [{ id: 'loc1', name: 'Grow Shelf', kind: 'shelf', indoor: true }];

export function defaultStarts(): Start[] {
  return [
    makeStart({ id: 's-sown', stage: 'sown', seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', plant_name: 'Tomato', packet_category: 'vegetable', batch_title: 'Brandywine Tomato', seeds_sown: 6, seeds_from_packet: 6 }),
    makeStart({ id: 's-sprouted', stage: 'sprouted', seed_packet_id: 'pkt2', cultivar_name: 'Genovese', plant_name: 'Basil', packet_category: 'herb', batch_title: 'Genovese Basil', sprouted_count: 4, seeds_sown: 5, seeds_from_packet: 5, first_sprout_date: '2026-03-10', germination_rate_pct: 80 }),
    makeStart({ id: 's-transplant', stage: 'transplanted', seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', plant_name: 'Tomato', packet_category: 'vegetable', batch_title: 'Brandywine Tomato', sprouted_count: 3, seeds_sown: 4, seeds_from_packet: 4, transplanted_date: '2026-04-01' }),
    makeStart({ id: 's-nopacket', stage: 'transplanted', seed_packet_id: null, cultivar_name: null, plant_name: null, packet_category: null, batch_title: null, sprouted_count: 2, seeds_sown: 3, seeds_from_packet: 0 }),
    makeStart({ id: 's-hardening', stage: 'hardening_off', seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', plant_name: 'Tomato', packet_category: 'vegetable', batch_title: 'Brandywine Tomato', seeds_sown: 1, seeds_from_packet: 1 }),
  ];
}

/**
 * Mock the general Home + Garden APIs. Returns an object with mutable state:
 * starts, promoteBodies. The returned object is safe to read after the page has
 * loaded and any mutations have completed.
 */
export async function mockGarden(
  page: Page,
  state: { starts: Start[]; promoteBodies: Array<Record<string, unknown>>; nextId: number }
): Promise<void> {
  

  await mockHome(page, 'admin');

  // The service answers GET /locations and GET /plants with a bare array; the
  // list endpoints (seed-packets, seed-starts) answer an object with count.
  // Trailing ** so query strings (?wishlisted=false, ?q=tom&limit=10) still match.
  await page.route('**/api/garden/locations**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(LOCATIONS) }));
  await page.route('**/api/garden/seed-packets**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seed_packets: PACKETS, count: PACKETS.length }) }));
  await page.route('**/api/garden/seed-advisor/summary**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ household_zone: '7b', last_spring_frost_mmdd: '04-15', first_fall_frost_mmdd: '10-15', sow_now: [{ seed_packet_id: 'pkt1', cultivar_name: 'Brandywine', recommended_method: 'indoor_tray', sow_window_end_mmdd: '04-01' }], sow_next: [], new_cultivar_recommendations: [], active_starts_by_stage: { sown: 1, sprouted: 1, transplanted: 2, hardening_off: 1 }, total_active_starts: 5, zone_configured: true, frost_dates_configured: true }) }));
  await page.route('**/api/garden/species/search**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ results: [{ key: 'tomato-brandywine', species_ref: 'tomato-brandywine', common_name: 'Tomato', scientific_name: 'Solanum lycopersicum', category: 'vegetable' }] }) }));
  await page.route('**/api/garden/plants**', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }));

  // Advance stage. Trailing ** so the ?stage= query still matches; without it
  // the request falls through to the generic catch-all and the mock never moves.
  await page.route('**/api/garden/seed-starts/*/advance-stage**', async (route) => {
    const url = new URL(route.request().url());
    const stage = url.searchParams.get('stage') || 'sprouted';
    const id = url.pathname.split('/').slice(-2)[0];
    state.starts = state.starts.map((s) => s.id === id ? { ...s, stage, first_sprout_date: stage === 'sprouted' ? '2026-03-20' : s.first_sprout_date, updated_at: '2026-03-20T00:00:00Z' } : s);
    const row = state.starts.find((s) => s.id === id);
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(row) });
  });

  // Promote
  await page.route('**/api/garden/seed-starts/*/promote**', async (route) => {
    const id = route.request().url().split('/').slice(-2)[0];
    const body = route.request().postDataJSON();
    state.promoteBodies.push(body);
    state.starts = state.starts.map((s) => s.id === id ? { ...s, plant_id: 'plant-new', stage: 'transplanted' } : s);
    const row = state.starts.find((s) => s.id === id);
    await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ plant: { id: 'plant-new', category: body.category, species_ref: body.species_ref }, seed_start: row }) });
  });

  // Delete / patch
  await page.route('**/api/garden/seed-starts/*', async (route) => {
    const id = route.request().url().split('/').pop()!;
    if (route.request().method() === 'DELETE') {
      state.starts = state.starts.filter((s) => s.id !== id);
      await route.fulfill({ status: 204, body: '' });
      return;
    }
    if (route.request().method() === 'PATCH') {
      const body = route.request().postDataJSON();
      state.starts = state.starts.map((s) => s.id === id ? { ...s, ...body, updated_at: '2026-03-21T00:00:00Z' } : s);
      const row = state.starts.find((s) => s.id === id);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(row) });
      return;
    }
    await route.fallback();
  });

  // List endpoint (with or without ?stage=)
  await page.route(/\/api\/garden\/seed-starts(\?.*)?$/, async (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      const packet = PACKETS.find((p) => p.id === body.seed_packet_id);
      const created = makeStart({
        id: `s-new-${state.nextId++}`,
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
      state.starts = [created, ...state.starts];
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) });
      return;
    }
    const url = new URL(route.request().url());
    const stage = url.searchParams.get('stage');
    const filtered = stage ? state.starts.filter((s) => s.stage === stage) : state.starts;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seed_starts: filtered, count: filtered.length }) });
  });
}
