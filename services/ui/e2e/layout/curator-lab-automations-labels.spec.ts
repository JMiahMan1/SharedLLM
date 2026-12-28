import { test, expect as baseExpect, type Page, type TestInfo } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockCuratorWorkspace } from '../fixtures/curatorWorkspaceMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { expectNoHorizontalOverflow, expectTapTargets } from '../fixtures/layoutChecks';
import { settle, shot, quietHotReload } from '../fixtures/pageAudit';

/**
 * Curator, Jarvis Lab and Automations pages: every tab, panel and form,
 * with long made-up names. Text is 12 px or larger, nothing cut off,
 * nothing overlaps, at 100% and 130% text, on every screen size.
 */
const expect = baseExpect.configure({ timeout: 30_000 });

const LONG_NAME = 'Bartholomew-Maximilian Featherstonehaugh-Worthington-The-Third';
const LONG_SESSION = 'a-very-long-session-id-that-demonstrates-how-names-wrap-on-small-screens';

interface Run {
  errors: string[];
  found: string[];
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

async function look(
  page: Page,
  where: string,
  zoom: number,
  info: TestInfo
): Promise<string[]> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText), ...await page.evaluate(findCollisions)].map(
    (f) => `${where}: ${f}`
  );
  await expectNoHorizontalOverflow(page);
  // Coarse-pointer devices grow every control to 44px (the pointer-coarse:
  // variants), so the whole shell is checked there. A fine-pointer desktop
  // keeps the compact sidebar rows of the base design (fourteen pages must
  // fit a 720px laptop), so there the page content inside <main> is checked
  // instead, where every control is 44px tall.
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

// ===================== Curator Page =====================

const MOCK_CURATOR_OPERATOR_SESSION = {
  id: LONG_SESSION,
  title: 'Operator session for testing curator page labels',
};

const MOCK_CURATOR_SESSIONS = {
  chats: [MOCK_CURATOR_OPERATOR_SESSION],
};

const MOCK_CURATOR_MODELS = {
  resolved: 'qwen3:32b',
  selection_reason: 'Available on the operator session',
  eligible: [
    { name: 'qwen3:32b', provider: 'ollama', health: 'healthy', tool_calling: true, context_window: 32000 },
    { name: `deepseek-chat-with-a-${LONG_NAME}`, provider: 'deepseek', health: 'healthy', tool_calling: true, context_window: 64000 },
  ],
};

const MOCK_CONFIRMATIONS = {
  confirmations: [],
};

const MOCK_TOOLS = {
  tools: [{ name: `test-tool-${LONG_NAME}`, description: 'A test tool for the curator', args: { input: 'test input' }, required: [] }],
};

const MOCK_JOBS = {
  jobs: [
    {
      job_id: `job_curator_test_001_${LONG_NAME}`,
      state: 'running',
      lane: 'main',
      resolved_provider: 'local',
      resolved_model: 'test-model',
      worktree: `/home/test/workspace-${LONG_NAME}`,
      branch: `curator/${LONG_NAME}`,
      elapsed_seconds: 45,
      commits: 2,
      review_status: 'pending',
    },
  ],
};

async function mockCuratorOperator(page: Page): Promise<void> {
  await page.route('**/api/curator-operator/session*', async (route) => {
    await route.fulfill({ json: { session: MOCK_CURATOR_OPERATOR_SESSION } });
  });
  await page.route('**/api/curator-operator/chats*', async (route) => {
    await route.fulfill({ json: MOCK_CURATOR_SESSIONS });
  });
  await page.route('**/api/curator-operator/chats/*', async (route) => {
    await route.fulfill({ json: { messages: [] } });
  });
  await page.route('**/api/curator-operator/models*', async (route) => {
    await route.fulfill({ json: MOCK_CURATOR_MODELS, resolved: 'qwen3:32b', selection_reason: 'Available on the operator session' });
  });
  await page.route('**/api/curator-operator/tools', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/curator-operator/tools') await route.fulfill({ json: MOCK_TOOLS });
    else await route.fallback();
  });
  await page.route('**/api/curator-operator/tools/*', async (route) => {
    const url = new URL(route.request().url());
    const toolName = url.pathname.split('/').pop();
    if (toolName === 'curator.inspect_job') return route.fulfill({ json: { jobs: MOCK_JOBS.jobs } });
    if (toolName === 'curator.read_events') return route.fulfill({ json: { events: [] } });
    if (toolName === 'curator.read_progress') return route.fulfill({ json: { job: MOCK_JOBS.jobs[0] } });
    if (toolName === 'curator.list_jobs') return route.fulfill({ json: { jobs: MOCK_JOBS.jobs } });
    if (toolName === 'curator.send_session_message') return route.fulfill({ ok: true });
    if (toolName === 'curator.cancel_job') return route.fulfill({ ok: true });
    return route.fallback();
  });
  await page.route('**/api/curator-operator/confirmations*', async (route) => {
    await route.fulfill({ json: MOCK_CONFIRMATIONS });
  });
}

async function curatorPage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const { errors } = await startMocks(page);
  const found: string[] = [];

  // Operator chat
  await mockHome(page, 'admin');
  await mockCuratorOperator(page);
  await mockHealth(page);
  await mockBible(page);
  await mockCuratorWorkspace(page);
  await page.goto('/curator');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/curator/);
  await expect(page.getByRole('heading', { name: /Curator Operator/i })).toBeVisible();
  found.push(...await look(page, 'curator-chat', zoom, info));

  // Live model selector panel
  await mockHome(page, 'admin');
  await mockCuratorOperator(page);
  await mockHealth(page);
  await mockBible(page);
  await mockCuratorWorkspace(page);
  await page.goto('/curator');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: /Live model selector/i })).toBeVisible();
  found.push(...await look(page, 'curator-models', zoom, info));

  // Confirmations panel
  await mockHome(page, 'admin');
  await mockCuratorOperator(page);
  await mockHealth(page);
  await mockBible(page);
  await mockCuratorWorkspace(page);
  await page.goto('/curator');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: /Confirmations/i })).toBeVisible();
  found.push(...await look(page, 'curator-confirmations', zoom, info));

  // Per-job view list
  await mockHome(page, 'admin');
  await mockCuratorOperator(page);
  await mockHealth(page);
  await mockBible(page);
  await mockCuratorWorkspace(page);
  await page.goto('/curator');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: /Per-job view/i })).toBeVisible();
  found.push(...await look(page, 'curator-jobs-list', zoom, info));

  return { errors, found };
}

// ===================== Jarvis Lab Page =====================

const MOCK_RAVEN_MISSIONS = [
  {
    id: 1,
    mission_type: 'improve',
    priority: 5,
    target_container: null,
    error_summary: null,
    proposed_mission: `Implement the ${LONG_NAME} feature across all screens in Jarvis Lab`,
    coding_model: 'qwen3:8b',
    provider: null,
    status: 'completed',
    progress: 100,
    scheduled_for: null,
    created_at: new Date(Date.now() - 3600000).toISOString(),
    queued_at: new Date(Date.now() - 3600000).toISOString(),
    started_at: new Date(Date.now() - 3600000).toISOString(),
    completed_at: new Date(Date.now() - 3500000).toISOString(),
    duration: 100,
    output_log: `Done.\n${LONG_NAME}\n`,
    result: 'merged',
    user_id: null,
    workspace_id: null,
    last_llm_reply: 'Done.',
  },
];

const MOCK_WORKSPACES = {
  workspaces: [{ id: 'ws-jl-test', display_name: 'Jarvis Lab Test Workspace', available: true, local_path: '/workspace/test' }],
};

async function mockJarvisLab(page: Page): Promise<void> {
  await page.route('**/api/raven/missions*', async (route) => {
    await route.fulfill({ json: MOCK_RAVEN_MISSIONS });
  });
  await page.route('**/api/curator-operator/models*', async (route) => {
    await route.fulfill({ json: { resolved: 'qwen3:8b', selection_reason: 'Available', eligible: [{ name: 'qwen3:8b', provider: 'ollama', health: 'healthy' }] } });
  });
  await page.route('**/api/workspaces*', async (route) => {
    await route.fulfill({ json: MOCK_WORKSPACES });
  });
  // Training tab (TrainerPane + SimMemoryCard + TeacherTracesCard) reads these.
  await page.route('**/api/trainer/catalog*', async (route) => {
    await route.fulfill({ json: {
      generated_at: new Date().toISOString(),
      fingerprint: 'test',
      counts: { total: 12, by_service: { gateway: 8, homehub: 4 }, by_kind: { route: 8, tool: 3, page: 1 }, by_tag: { home: 4, lab: 3 } },
      features: [],
    } });
  });
  await page.route('**/api/trainer/curriculum*', async (route) => {
    await route.fulfill({ json: { summary: { total: 4, by_bucket: { repair: 2, writing: 2 }, by_difficulty: { '1': 4 } }, buckets: ['repair', 'writing'], cases: [] } });
  });
  await page.route('**/api/trainer/backlog*', async (route) => {
    await route.fulfill({ json: { generated_at: null, eval_report_id: null, proposals: [], lessons: [] } });
  });
  await page.route('**/api/trainer/hardware*', async (route) => {
    await route.fulfill({ json: { reachable: true, ready: true, reasons: [], free_vram_mb: 8192, total_vram_mb: 16384, slots: { total: 1, available: 1 } } });
  });
  await page.route('**/api/trainer/models*', async (route) => {
    await route.fulfill({ json: { total: 1, chosen: 'qwen3:8b', trainer_model_setting: 'qwen3:8b', trainer_model_missing: false, models: [] } });
  });
  await page.route('**/api/trainer/benchmarks*', async (route) => {
    await route.fulfill({ json: { total: 0, chosen_model: 'qwen3:8b', directories: {}, weak_categories: [], results: [] } });
  });
  await page.route('**/api/trainer/reports*', async (route) => {
    await route.fulfill({ json: [] });
  });
  await page.route('**/api/trainer/sim/problems*', async (route) => {
    await route.fulfill({ json: { status: 'SUCCESS', count: 0, problems: [] } });
  });
  await page.route('**/api/trainer/teacher/traces*', async (route) => {
    await route.fulfill({ json: { traces: [] } });
  });
  await page.route('**/api/trainer/teacher*', async (route) => {
    await route.fulfill({ json: {
      traces: { total: 0, by_status: {}, by_outcome: {}, by_source: {}, by_location: {}, by_model: {}, masked_values: 0, dropped_steps: 0 },
      lessons: { written: 0, last_written_at: null, eligible: 0 },
      eval_cases: 0,
      scores: [],
      exports: [],
      scrub_version: '1',
    } });
  });
}

async function jarvisLabPage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const { errors } = await startMocks(page);
  const found: string[] = [];

  // Missions tab
  await mockHome(page, 'admin');
  await mockJarvisLab(page);
  await mockHealth(page);
  await page.goto('/lab');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('heading', { name: /Jarvis Lab/i })).toBeVisible();
  found.push(...await look(page, 'jarvislab-missions', zoom, info));

  // Tests tab
  await mockHome(page, 'admin');
  await mockJarvisLab(page);
  await mockHealth(page);
  await page.goto('/lab');
  await page.waitForLoadState('networkidle');
  await page.getByRole('button', { name: 'Tests' }).click();
  await expect(page.getByRole('heading', { name: /Test Runner/i })).toBeVisible();
  found.push(...await look(page, 'jarvislab-tests', zoom, info));

  // Training tab
  await mockHome(page, 'admin');
  await mockJarvisLab(page);
  await mockHealth(page);
  await page.goto('/lab');
  await page.waitForLoadState('networkidle');
  await page.getByRole('button', { name: 'Training' }).click();
  await expect(page.getByRole('heading', { name: /The local model's classroom/i })).toBeVisible();
  found.push(...await look(page, 'jarvislab-training', zoom, info));

  return { errors, found };
}

// ===================== Automations Page =====================

const MOCK_AUTOMATIONS_ITEMS = {
  items: [
    {
      kind: 'automation',
      id: 'a_auto_test_001',
      alias: `Automation ${LONG_NAME} with a long alias`,
      description: `An automation that does something with a very long description ${LONG_NAME} that should wrap properly on small phones`,
      enabled: true,
      running: 0,
      last_triggered: new Date(Date.now() - 300000).toISOString().replace(/\.\d{3}Z$/, 'Z'),
      unsupported_reason: null,
      waiting_reason: null,
      last_error: null,
    },
    {
      kind: 'script',
      id: 's_script_test_001',
      alias: `Script with a really long name ${LONG_NAME} that demonstrates wrapping`,
      description: null,
      enabled: false,
      running: 0,
      last_triggered: null,
    },
  ],
  can_edit: true,
};

const MOCK_BLUEPRINTS = {
  blueprints: [
    {
      path: `examples/motion_light_${LONG_NAME}.yaml`,
      domain: 'automation',
      name: `Motion-activated light blueprint with a very long name for testing`,
      description: `A blueprint for motion-activated lighting ${LONG_NAME} that demonstrates how descriptions wrap on small screens.`,
    },
  ],
};

const MOCK_REMAP = {
  remap: {
    'input_boolean.test': { new_id: 'input_boolean.new', old_entity_id: 'input_boolean.test', old_name: 'test helper' },
  },
  report: [{ old_id: 'input_boolean.test', new_id: 'input_boolean.new', changed: 'true' }],
};

const MOCK_TRACES = {
  traces: [
    {
      run_id: 'r_test_001',
      kind: 'automation',
      id: 'a_auto_test_001',
      started: new Date(Date.now() - 300000).toISOString().replace(/\.\d{3}Z$/, 'Z'),
      result: 'finished',
      trigger: { description: 'Started by hand' },
      conditions: { passed: true, detail: '' },
      steps: [{ index: 0, at: new Date().toISOString(), kind: 'turn_on', summary: 'Turn on light' }],
    },
  ],
};

const MOCK_HELPERS = {
  helpers: [
    {
      domain: 'input_text',
      id: `helper-${LONG_NAME}`,
      entity_id: `input_text.long_helper_name_${LONG_NAME}`,
      name: `Long helper ${LONG_NAME}`,
      config: {},
      state: { entity_id: `input_text.long_helper_name_${LONG_NAME}`, state: 'on', attributes: {}, last_changed: new Date().toISOString() },
      disabled: false,
    },
  ],
  types: [
    { domain: 'input_boolean', label: 'Toggle', fields: [], services: ['turn_on', 'turn_off'] },
    { domain: 'input_text', label: 'Text', fields: [{ name: 'name', label: 'Name', kind: 'text', required: true }], services: ['set_value'] },
  ],
  problems: [],
};

async function mockAutomations(page: Page): Promise<void> {
  await page.route('**/api/homehub/automations', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/homehub/automations' && route.request().method() === 'GET') {
      await route.fulfill({ json: MOCK_AUTOMATIONS_ITEMS });
    } else {
      await route.fallback();
    }
  });
  await page.route('**/api/homehub/automations/catalog', async (route) => {
    await route.fulfill({
      json: {
        triggers: [
          { type: 'event', label: 'Event', fields: [{ name: 'event_type', label: 'Event type', kind: 'text' }] },
        ],
        conditions: [],
        actions: [
          { type: 'turn_on', label: 'Turn on', fields: [] },
        ],
        services: [{ domain: 'light', services: { turn_on: { name: 'turn_on', fields: [] } } }],
        entities: [{ entity_id: 'light.long_name_test', name: `Light ${LONG_NAME}`, domain: 'light' }],
      },
    });
  });
  await page.route('**/api/homehub/automations/blueprints', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/homehub/automations/blueprints' && route.request().method() === 'GET') {
      await route.fulfill({ json: MOCK_BLUEPRINTS });
    } else {
      await route.fallback();
    }
  });
  await page.route(`**/api/homehub/automations/blueprints/${MOCK_BLUEPRINTS.blueprints[0].path}`, async (route) => {
    await route.fulfill({ json: MOCK_BLUEPRINTS.blueprints[0] });
  });
  await page.route(`**/api/homehub/automations/automation/${MOCK_AUTOMATIONS_ITEMS.items[0].id}`, async (route) => {
    await route.fulfill({
      json: {
        item: MOCK_AUTOMATIONS_ITEMS.items[0],
        config: {
          alias: MOCK_AUTOMATIONS_ITEMS.items[0].alias,
          triggers: [{ trigger: 'event', event_type: `event_${LONG_NAME}`, alias: `Trigger ${LONG_NAME}` }],
          conditions: [],
          actions: [{ action: 'light.turn_on', target: { entity_id: 'light.long_name_test' }, alias: `Action ${LONG_NAME}` }],
        },
        yaml: `alias: ${MOCK_AUTOMATIONS_ITEMS.items[0].alias}\ntriggers: []\nactions: []\n`,
        can_edit: true,
      },
    });
  });
  await page.route('**/api/homehub/remap', async (route) => {
    await route.fulfill({ json: MOCK_REMAP });
  });
  await page.route(`**/api/homehub/automations/automation/${MOCK_AUTOMATIONS_ITEMS.items[0].id}/traces`, async (route) => {
    await route.fulfill({ json: MOCK_TRACES });
  });
  await page.route('**/api/homehub/helpers', async (route) => {
    await route.fulfill({ json: MOCK_HELPERS });
  });
}

async function automationsPage(page: Page, zoom: number, info: TestInfo): Promise<Run> {
  const { errors } = await startMocks(page);
  const found: string[] = [];

  // Automations list
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/automations/);
  await expect(page.getByRole('heading', { name: /Automations/i })).toBeVisible();
  found.push(...await look(page, 'automations-list', zoom, info));

  // Automation editor
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const itemRow = page.getByTestId('automation-row').first();
  await expect(itemRow).toBeVisible();
  const openButton = itemRow.getByRole('button', { name: new RegExp(`Open Automation ${LONG_NAME}`, 'i') });
  await expect(openButton).toBeVisible();
  await openButton.click();
  const editorSection = page.getByTestId('automation-editor');
  await expect(editorSection).toBeVisible();
  found.push(...await look(page, 'automations-editor', zoom, info));

  // Blueprint picker
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const newButton = page.getByRole('button', { name: /New/i });
  await expect(newButton).toBeVisible();
  await newButton.click();
  const blueprintOption = page.getByRole('button', { name: /From a blueprint/i });
  await expect(blueprintOption).toBeVisible();
  await blueprintOption.click();
  const blueprintList = page.getByTestId('blueprint-list');
  await expect(blueprintList).toBeVisible();
  const blueprintItem = blueprintList.getByRole('button', {
    name: new RegExp(`Motion-activated light blueprint with a very long name for testing`, 'i'),
  });
  await expect(blueprintItem).toBeVisible();
  found.push(...await look(page, 'automations-blueprints', zoom, info));

  // Helpers panel
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const helpersButton = page.getByRole('button', { name: /Helpers/i });
  await expect(helpersButton).toBeVisible();
  await helpersButton.click();
  const helpersPanel = page.getByTestId('helpers-panel');
  await expect(helpersPanel).toBeVisible();
  const helperRow = helpersPanel.getByTestId('helper-row').first();
  await expect(helperRow).toBeVisible();
  const helperValue = helperRow.getByTestId('helper-value');
  await expect(helperValue).toBeVisible();
  found.push(...await look(page, 'helpers-panel', zoom, info));

  // Repairs panel
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const repairsButton = page.getByRole('button', { name: /Repairs/i });
  await expect(repairsButton).toBeVisible();
  await repairsButton.click();
  const repairsPanel = page.getByTestId('repairs');
  await expect(repairsPanel).toBeVisible();
  found.push(...await look(page, 'repairs-panel', zoom, info));

  // Step card (expanded by default) inside the editor
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const itemRowStep = page.getByTestId('automation-row').first();
  await expect(itemRowStep).toBeVisible();
  const openButtonStep = itemRowStep.getByRole('button', { name: new RegExp(`Open Automation ${LONG_NAME}`, 'i') });
  await expect(openButtonStep).toBeVisible();
  await openButtonStep.click();
  const editorSectionStep = page.getByTestId('automation-editor');
  await expect(editorSectionStep).toBeVisible();
  const stepCard = editorSectionStep.getByTestId('step-trigger').first();
  await expect(stepCard).toBeVisible();
  found.push(...await look(page, 'automations-step-card', zoom, info));

  // Runs/TraceViewer
  await mockHome(page, 'admin');
  await mockAutomations(page);
  await mockHealth(page);
  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  const itemRow2 = page.getByTestId('automation-row').first();
  await expect(itemRow2).toBeVisible();
  const tracesButton = itemRow2.getByRole('button', { name: /Runs/i });
  await expect(tracesButton).toBeVisible();
  await tracesButton.click();
  const traceList = page.getByTestId('trace-list');
  await expect(traceList).toBeVisible();
  await traceList.getByRole('button').first().click();
  const traceDetail = page.getByTestId('trace-detail');
  await expect(traceDetail).toBeVisible();
  await expect(traceDetail.getByRole('heading', { name: 'Trigger' })).toBeVisible();
  await expect(traceDetail.getByRole('heading', { name: 'Steps' })).toBeVisible();
  await expect(traceDetail.getByRole('heading', { name: 'Conditions' })).toBeVisible();
  found.push(...await look(page, 'automations-trace-list', zoom, info));

  return { errors, found };
}

// ===================== Tests =====================

function pageTests(desc: string, visit: (page: Page, zoom: number, info: TestInfo) => Promise<Run>): void {
  test.describe(desc, () => {
    test.describe.configure({ timeout: 180_000 });

    for (const zoom of [1, 1.3]) {
      test(`${desc} at 360px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(
          !['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name),
          'sets its own phone size',
        );
        await page.setViewportSize({ width: 360, height: 740 });
        await page.goto('/');
        const run = await visit(page, zoom, info);
        expect(run.found, run.found.join('\n')).toEqual([]);
        expect(run.errors).toEqual([]);
      });
      test(`${desc} at 320px with ${zoom * 100}% text`, async ({ page }, info) => {
        test.skip(
          !['hermetic-mobile', 'hermetic-small-phone'].includes(info.project.name),
          'sets its own phone size',
        );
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

pageTests('Curator page readable labels', curatorPage);
pageTests('Jarvis Lab page readable labels', jarvisLabPage);
pageTests('Automations page readable labels', automationsPage);
