import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockLibraryPages, LONG_RECIPE_TITLE, UNBROKEN } from '../fixtures/libraryPagesMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockGarden, defaultStarts } from '../fixtures/gardenMocks';
import { findCutText, findCollisions, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Garden, Recipes and Bible: every text is 12 px or larger, no name is cut,
 * nothing scrolls sideways, also with Android's 130% text. Every tab and panel
 * is opened and checked. All names are made up.
 */
const expect = baseExpect.configure({ timeout: 20_000 });

/** One unbroken word with nowhere to break: the name must wrap, never clip. */
const LONG_PLANT_NICKNAME = 'MontyTheMonsteraWithAVeryLongUnbrokenName1234567890';

interface Run { errors: string[] }

const GARDEN_ROUTES: Record<string, unknown> = {
  '/api/garden/today': {
    date: '2026-11-20',
    due_count: 1,
    overdue_count: 0,
    weather: {
      rain_skipped: [],
      frost_alerts: [{ plant_id: 'plant-monty', advice: 'Bring Monty inside tonight.' }],
      heat_advisory: null,
      wind_advisory: null,
      summary: 'Overnight low 31F: protect tender plants overnight.',
    },
    by_room: {
      'Living Room': [
        { plant_id: 'plant-monty', nickname: 'Monty', common_name: 'Monstera Deliciosa', action: 'water', care_cue: 'Top 2 in dry: water thoroughly', location_name: 'Living Room', toxicity_level: 'toxic_pets', assigned_to: 'mother', overdue: false, next_due_at: '2026-11-20' },
      ],
    },
    all: [],
  },
  '/api/garden/harvest/ready': {
    count: 1,
    ready: [
      { plant_id: 'plant-basil', nickname: 'Sir Basil', common_name: 'Sweet Basil', category: 'herb', species_ref: 'basil_sweet', culinary_aliases: ['basil'], in_cooldown: false, pinching_bolting_notes: 'Pinch flower buds early.', herb_preservation_tips: 'Freeze in olive oil cubes.' },
    ],
  },
  '/api/garden/plants': [
    { id: 'plant-monty', category: 'houseplant', species_ref: 'monstera_deliciosa', location_id: 'loc-living', nickname: 'Monty', status: 'active', assigned_to: 'mother', skylight_sync_enabled: true, live_moisture_pct: 22, pot_size_in: 10, pot_material: 'terracotta', has_drainage: true, window_direction: 'e', distance_from_window: 4, species: { key: 'monstera_deliciosa', category: 'houseplant', common_name: 'Monstera Deliciosa', scientific_name: 'Monstera deliciosa', watering_interval_days: 7, light_level: 'bright_indirect', toxicity_level: 'toxic_pets', description: 'Fenestrated tropical climber.' } },
    { id: 'plant-basil', category: 'herb', species_ref: 'basil_sweet', location_id: 'loc-living', nickname: 'Sir Basil', status: 'active', assigned_to: null, skylight_sync_enabled: false, pot_size_in: 6, pot_material: 'ceramic', has_drainage: true, window_direction: 's', distance_from_window: 1, species: { key: 'basil_sweet', category: 'herb', common_name: 'Sweet Basil', scientific_name: 'Ocimum basilicum', watering_interval_days: 3, light_level: 'full_sun', toxicity_level: 'non_toxic', description: 'Fragrant kitchen herb.' } },
    { id: 'plant-long', category: 'houseplant', species_ref: 'monstera_deliciosa', location_id: 'loc-living', nickname: LONG_PLANT_NICKNAME, status: 'active', assigned_to: 'mother', skylight_sync_enabled: true, live_moisture_pct: 40, pot_size_in: 12, pot_material: 'terracotta', has_drainage: true, window_direction: 'e', distance_from_window: 2, species: { key: 'monstera_deliciosa', category: 'houseplant', common_name: 'Monstera Deliciosa', scientific_name: 'Monstera deliciosa', watering_interval_days: 7, light_level: 'bright_indirect', toxicity_level: 'toxic_pets', description: 'Fenestrated tropical climber.' } },
  ],
  '/api/garden/profile': { user_id: 'household', family_size: 7, hardiness_zone: '5b', zone_source: 'auto', last_spring_frost_mmdd: '05-15', first_fall_frost_mmdd: '10-15', units: 'imperial', preservation_prefs: null, daily_digest_time: '08:00', yard_canvas_json: null, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
  '/api/garden/streaks': { user_id: 'admin', current_streak: 5, longest_streak: 12, total_logs: 24 },
  '/api/garden/locations': [
    { id: 'loc-living', name: 'Living Room', kind: 'indoor_room', indoor: true },
    { id: 'loc-bed-north', name: 'North Raised Bed', kind: 'raised_bed', indoor: false, width_ft: 4, length_ft: 8, map_x: 2, map_y: 2, rotation_deg: 0 },
  ],
  '/api/garden/species': { category: null, usda_zone: null, count: 1, results: [{ key: 'monstera_deliciosa', category: 'houseplant', common_name: 'Monstera Deliciosa', scientific_name: 'Monstera deliciosa', watering_interval_days: 7, light_level: 'bright_indirect', toxicity_level: 'toxic_pets', description: 'Fenestrated tropical climber.' }], seed_present: true },
  '/api/garden/plans': { plans: [{ id: 'plan-2027', name: 'Spring/Summer 2027 Family Garden', season: 'spring_summer', year: 2027, family_size: 7, mode: 'fresh_plus_preserving', status: 'active', created_at: '2026-11-20T00:00:00Z', updated_at: '2026-11-20T00:00:00Z' }] },
  '/api/garden/pantry-goals': { count: 1, goals: [{ id: 'goal-marinara', item: 'Marinara sauce', crop_refs_json: '["tomato_roma"]', target_qty: 40, unit: 'quarts', method: 'water_bath_canning', season_year: 2027, notes: null, created_at: '2026-11-20T00:00:00Z', updated_at: '2026-11-20T00:00:00Z' }] },
  '/api/garden/pantry-batches': { generated_on: '2026-11-20', include_empty: false, goal_id: null, count: 1, use_first_count: 1, batches: [{ id: 'batch-1', goal_id: 'goal-marinara', label: 'Marinara sauce', method: 'water_bath_canning', method_label: 'Water-bath canning', batch_date: '2026-09-15', qty_initial: 12, qty_remaining: 8, unit: 'quarts', storage_location: 'Basement shelf', use_by_date: '2027-12-15', logged_by: 'parent', notes: null, created_at: '2026-09-15T00:00:00Z', updated_at: '2026-09-15T00:00:00Z', days_until_use_by: 30, past_use_by: false, use_first: true, oldest_in_label: true }], goal_progress: [{ goal_id: 'goal-marinara', item: 'Marinara sauce', unit: 'quarts', target_qty: 40, qty_put_up: 28, qty_remaining: 8, percent_complete: 70, batch_count: 1, unit_mismatch: false, mismatched_units: [], season_year: 2026 }] },
  '/api/garden/preservation/advice': { generated_on: '2026-11-20', crop_count: 1, plant_count: 1, crops: [{ species_ref: 'basil_sweet', common_name: 'Bush Green Bean', category: 'vegetable', culinary_aliases: ['green bean'], usda_acidity_class: 'low_acid', safety: { level: 'pressure_canner_required', title: 'Low-acid: Pressure Canner Required', message: 'Pressure canning is required.', source: 'USDA Complete Guide to Home Canning' }, blanching_minutes: 3, herb_preservation_tips: null, preservation_conversion: null, plant_ids: ['plant-basil'], plant_count: 1, methods: [{ method: 'freezing', recorded_as: 'freezing', label: 'Freezing', storage: 'Chest freezer', use_by_months: 10, blanching_minutes: 3, requires_acidification: false, supplies: ['Freezer bags or containers'] }] }], combos: [{ key: 'marinara', label: 'Marinara sauce', method: 'water_bath_canning', method_label: 'Water-bath canning', note: 'Acidify with bottled lemon juice.', required: ['tomato'], optional: [], matched_crops: ['Roma (Plum) Tomato'], missing_crops: [], optional_matched: [], optional_missing: [], ready: true, matched_count: 1, required_count: 1, safety: { level: 'water_bath_safe', title: 'High-acid: Water-Bath Safe', message: 'Water-bath canning is safe.', source: 'USDA Complete Guide to Home Canning' }, supplies: ['Quart canning jars'] }], prep_checklist: { horizon_days: 21, crops: ['Bush Green Bean'], methods: [{ method: 'freezing', label: 'Freezing' }], combos: ['Marinara sauce'], count: 1, items: ['Quart canning jars'], categories: [{ key: 'jars_and_lids', label: 'Jars & lids', items: ['Quart canning jars'] }] }, safety_sources: ['USDA Complete Guide to Home Canning'] },
  '/api/garden/harvest/forecast': { generated_on: '2026-11-20', window_days: 28, weather_used: true, gdd_adjusted_count: 1, count: 1, items: [{ plant_id: 'plant-basil', nickname: 'Sir Basil', common_name: 'Sweet Basil', category: 'herb', species_ref: 'basil_sweet', planted_date: '2026-06-01', estimated_ready_date: '2026-11-24', harvest_window_end: '2026-12-24', days_until_ready: 4, ready_now: false, gdd_adjusted: false, gdd_base_f: 50, gdd_daily_rate: 0, gdd_shift_days: 0, days_to_maturity: 55, harvest_window_days: 30, culinary_aliases: ['basil'], preservation_methods: ['freezing'], usda_acidity_class: 'low_acid', blanching_minutes: null, location_id: 'loc-bed-north', assigned_to: null }] },
  '/api/garden/herbal-batches': [{ id: 'batch-h-1', label: 'Chamomile tea', method: 'tea', method_label: 'Tea', batch_date: '2026-09-15', qty_initial: 6, qty_remaining: 4, unit: 'cups', storage_location: 'Airtight jar', use_by_date: '2027-12-15', logged_by: 'parent', notes: null, created_at: '2026-09-15T00:00:00Z', updated_at: '2026-09-15T00:00:00Z', days_until_use_by: 30, past_use_by: false, use_first: true, oldest_in_label: true }],
  '/api/garden/herbal/catalog': { herbs: { chamomile: { key: 'chamomile', common_name: 'Chamomile', scientific_name: 'Matricaria chamomilla', plant_part: 'flowers', harvest_window: { part: 'flowers', peak_start_mmdd: '06-15', peak_end_mmdd: '08-15', description: 'Harvest fully open flowers' }, preparations: [{ method: 'tea', label: 'Chamomile tea', steps: ['Steep flowers'], traditional_uses: 'Calming', safety: { level: 'mild', notes: 'Safe', contraindications: 'Ragweed allergy', source: 'https://www.ema.europa.eu/en/medicines/herbal/matricariae-flos' }, shelf_life_days: 365, storage: 'Airtight jar' }] }, lavender: { key: 'lavender', common_name: 'Lavender', scientific_name: 'Lavandula angustifolia', plant_part: 'flowers', harvest_window: { part: 'flowers', peak_start_mmdd: '07-01', peak_end_mmdd: '08-15', description: 'Harvest when lower florets open' }, preparations: [{ method: 'tea', label: 'Lavender tea', steps: ['Steep flowers'], traditional_uses: 'Calming', safety: { level: 'mild', notes: 'Safe', contraindications: 'None', source: 'https://www.ema.europa.eu/en/medicines/herbal/lavandulae-flos' }, shelf_life_days: 365, storage: 'Airtight jar' }] } }, preparation_methods: {}, seed_suggestions: [] },
  '/api/garden/herbal/harvest-windows': [{ herb_key: 'chamomile', common_name: 'Chamomile', status: 'now', part: 'flowers', peak_start: '06-15', peak_end: '08-15', description: 'Harvest fully open flowers', days_to_peak: 0 }],
  '/api/garden/herbal/seed-suggestions': [{ key: 'chamomile', common_name: 'Chamomile', why: 'Easy from seed', difficulty: 'easy', sowing_notes: 'Surface sow', container_friendly: true, perennial: false }],
  '/api/garden/herbal/preparation-methods': { tea: { label: 'Tea', best_for: 'Leaves, flowers', notes: 'Steep in hot water', safety_note: 'Cover while steeping' } },
  '/api/garden/herbal/remedies/suggest': [{ herb_key: 'chamomile', common_name: 'Chamomile', preparation: 'tea', label: 'Chamomile tea', steps: ['Steep'], traditional_uses: 'Calming', safety: {}, shelf_life_days: 365, storage: 'Airtight', harvest_window: {}, source: 'growing' }],
  '/api/users/family-directory': [
    { username: 'mother', display_name: 'Pat', nextcloud_user: null, avatar: null, family_role: 'mother' },
    { username: 'father', display_name: 'Sam', nextcloud_user: null, avatar: null, family_role: 'father' },
  ],
};

async function openGarden(page: Page): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockGarden(page, { starts: defaultStarts() as never, promoteBodies: [], nextId: 1 });
  for (const [route, body] of Object.entries(GARDEN_ROUTES)) {
    await page.route(`**${route}**`, (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }));
  }
  await page.goto('/garden');
  return { errors };
}

async function openRecipes(page: Page): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockLibraryPages(page);
  await page.goto('/recipes');
  return { errors };
}

async function openBible(page: Page): Promise<Run> {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockBible(page);
  await page.goto('/bible?ref=Genesis+1');
  return { errors };
}

async function look(page: Page, scope: string, where: string, zoom: number, info: TestInfo): Promise<void> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(150);
  // Both shared audits: cutText (tiny / cut / off-screen / small fields) and
  // collisions (words broken mid-word, text on text, overlapping buttons).
  const found = [
    ...(await page.evaluate(findCutText, scope)),
    ...(await page.evaluate(findCollisions, scope)),
  ];
  if (found.length) {
    const diag = await page.evaluate(() => {
      const out: string[] = [];
      document.querySelectorAll('main *').forEach((el) => {
        const fs = parseFloat(getComputedStyle(el).fontSize);
        if (fs < 12 && el.children.length === 0 && el.textContent?.trim()) {
          out.push(`${Math.round(fs)}px <${el.tagName.toLowerCase()} class="${(el.getAttribute('class') || '').slice(0, 100)}"> "${el.textContent.trim().slice(0, 30)}"`);
        }
      });
      return out.slice(0, 25);
    });
    console.log('TINY-ELEMENTS:\n' + diag.join('\n'));
  }
  await expectNoHorizontalOverflow(page);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3600 });
  await page.waitForTimeout(200);
  await shot(page, info, where);
  await page.setViewportSize(size);
  expect(found, found.join('\n')).toEqual([]);
}

/**
 * Load the page again before the next tab: enlargeText multiplies the font
 * sizes that are already on the page, so measuring a second tab on the same
 * load would compound the zoom. The route mocks stay registered across the
 * reload, so the page answers from them again with fresh, un-zoomed styles.
 */
async function freshTab(page: Page): Promise<void> {
  await page.reload();
  await settle(page);
}

async function garden(page: Page, zoom: number, where: string, info: TestInfo): Promise<void> {
  const { errors } = await openGarden(page);
  const main = page.locator('main');
  // Today (the tab the page opens on)
  await expect(main.getByText(/Overnight low 31/)).toBeVisible();
  await look(page, 'main', `${where}-today`, zoom, info);
  // Plants
  await freshTab(page);
  await main.getByRole('tab', { name: 'Plants' }).click();
  await expect(main.getByText('Sir Basil', { exact: true }).first()).toBeVisible();
  await expect(main.getByText(LONG_PLANT_NICKNAME, { exact: true }).first()).toBeVisible();
  await look(page, 'main', `${where}-plants`, zoom, info);
  // Plan
  await freshTab(page);
  await main.getByRole('tab', { name: 'Plan', exact: true }).click();
  await expect(main.getByText(/Spring\/Summer 2027/)).toBeVisible();
  await look(page, 'main', `${where}-plan`, zoom, info);
  // Seeds
  await freshTab(page);
  await main.getByRole('tab', { name: 'Seeds' }).click();
  await expect(main.getByText(/Brandywine Tomato/).first()).toBeVisible();
  await look(page, 'main', `${where}-seeds`, zoom, info);
  // Pantry
  await freshTab(page);
  await main.getByRole('tab', { name: 'Pantry', exact: true }).click();
  await expect(main.getByText(/Marinara sauce/).first()).toBeVisible();
  await look(page, 'main', `${where}-pantry`, zoom, info);
  // Preserve (opens the preservation tools menu)
  await freshTab(page);
  await main.getByRole('tab', { name: 'Preserve', exact: true }).click();
  await expect(main.getByRole('button', { name: /^Can/ }).first()).toBeVisible();
  await look(page, 'main', `${where}-preserve`, zoom, info);
  // Herbal
  await freshTab(page);
  await main.getByRole('tab', { name: 'Herbal' }).click();
  await expect(main.getByText(/Chamomile/).first()).toBeVisible();
  await look(page, 'main', `${where}-herbal`, zoom, info);
  expect(errors).toEqual([]);
}

async function recipes(page: Page, zoom: number, where: string, info: TestInfo): Promise<void> {
  const { errors } = await openRecipes(page);
  const main = page.locator('main');
  // Recipes (the tab the page opens on)
  await expect(main.getByText(LONG_RECIPE_TITLE, { exact: true }).first()).toBeVisible();
  await expect(main.getByText(UNBROKEN, { exact: true }).first()).toBeVisible();
  await look(page, 'main', `${where}-recipes`, zoom, info);
  // This week (the cookbook's tabs are plain buttons with aria-current, not role=tab)
  await freshTab(page);
  await main.getByRole('button', { name: 'This week' }).click();
  await expect(main.getByText(/Pick a dinner| dinners? planned/i).first()).toBeVisible();
  await look(page, 'main', `${where}-this-week`, zoom, info);
  // Shopping list (the tab button lives in the page's nav)
  await freshTab(page);
  await main.locator('nav').getByRole('button', { name: 'Shopping list' }).click();
  await expect(main.getByText(/Shopping list|Add something/i).first()).toBeVisible();
  await look(page, 'main', `${where}-shopping-list`, zoom, info);
  expect(errors).toEqual([]);
}

async function bible(page: Page, zoom: number, where: string, info: TestInfo): Promise<void> {
  const { errors } = await openBible(page);
  const main = page.locator('main');
  // A click can land before hydration on a cold dev server; click again if the tab did not take.
  const goTab = async (id: string): Promise<void> => {
    const button = main.getByTestId(`bible-tab-${id}`);
    await button.click();
    try {
      await expect(button).toHaveAttribute('aria-pressed', 'true', { timeout: 5_000 });
    } catch {
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');
    }
  };
  // Read (the tab the page opens on): the chapter's verses are its own content.
  await goTab('read');
  await expect(main.getByText(/Made-up verse 1/).first()).toBeVisible();
  await look(page, 'main', `${where}-read`, zoom, info);
  // Today: the day's devotional title is its own content.
  await freshTab(page);
  await goTab('today');
  await expect(main.getByText(/Verse of the Day/).first()).toBeVisible();
  await look(page, 'main', `${where}-today`, zoom, info);
  // Play: the game modes are its own content.
  await freshTab(page);
  await goTab('play');
  await expect(main.getByText(/Verse Race/).first()).toBeVisible();
  await expect(main.getByTestId('bible-leaderboard-a-family-member-with-a-very-long-username')).toBeVisible();
  await look(page, 'main', `${where}-play`, zoom, info);
  // Memorize: its own heading is its own content.
  await freshTab(page);
  await goTab('memorize');
  await expect(main.getByText(/Hide it in your heart/)).toBeVisible();
  await look(page, 'main', `${where}-memorize`, zoom, info);
  // Studies: the study book's title is its own content.
  await freshTab(page);
  await goTab('studies');
  await expect(main.getByText(/A Made-up Study/).first()).toBeVisible();
  await look(page, 'main', `${where}-studies`, zoom, info);
  // Progress: the reading calendar is its own content.
  await freshTab(page);
  await goTab('progress');
  await expect(main.getByText(/Reading calendar/)).toBeVisible();
  await look(page, 'main', `${where}-progress`, zoom, info);
  expect(errors).toEqual([]);
}

test.describe('Garden, Recipes and Bible readable labels', () => {
  test.describe.configure({ timeout: 300_000 });
  for (const [name, visit] of [['Garden', garden], ['Recipes', recipes], ['Bible', bible]] as const) {
    for (const [width, zoom] of [[360, 1], [320, 1], [360, 1.3]]) {
      test(`${name} at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name !== 'hermetic-mobile', 'sets its own phone size');
        await page.setViewportSize({ width, height: 740 });
        await visit(page, zoom, `${name}-${width}-${zoom * 100}`.toLowerCase(), info);
      });
    }
    for (const zoom of [1, 1.3]) {
      test(`${name} on this screen with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(info.project.name === 'hermetic-mobile', 'covered above with its own sizes');
        await visit(page, zoom, `${name}-${zoom * 100}`.toLowerCase(), info);
      });
    }
  }
});
