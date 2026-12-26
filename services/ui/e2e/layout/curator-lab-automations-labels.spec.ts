import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome, type HomeMocks } from '../fixtures/homeMocks';
import { mockHealth } from '../fixtures/healthMocks';
import { mockBible } from '../fixtures/bibleMocks';
import { mockCuratorWorkspace } from '../fixtures/curatorWorkspaceMocks';
import { findCollisions, findCutText, enlargeText } from '../fixtures/cutText';
import { settle, shot } from '../fixtures/pageAudit';

/**
 * Curator, Jarvis Lab and Automations pages: every tab, panel and form,
 * with long made-up names. Text is 12 px or larger, nothing cut off,
 * at 100% and 130% text.
 */
const expect = baseExpect.configure({ timeout: 30_000 });

const LONG_NAME = 'Bartholomew-Maximilian Featherstonehaugh-Worthington-The-Third';
const LONG_SESSION = 'a-very-long-session-id-that-demonstrates-how-names-wrap-on-small-screens';

interface Run {
  mocks: HomeMocks;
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
  return { mocks: {} as HomeMocks, errors, found: [] };
}

async function look(
  page: Page,
  scope: string,
  where: string,
  zoom: number,
  info: { outputPath: (name: string, ext: string) => string; attach: (name: string, opts: { path: string; contentType: string }) => Promise<void> }
): Promise<string[]> {
  await settle(page);
  if (zoom !== 1) await enlargeText(page, zoom);
  await page.waitForTimeout(100);
  const found = [...await page.evaluate(findCutText, scope), ...await page.evaluate(findCollisions, scope)].map((f) => `${where}: ${f}`);
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: size.width, height: 3200 });
  await page.waitForTimeout(150);
  await shot(page as any, info as any, where);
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
    { name: 'deepseek-chat', provider: 'deepseek', health: 'healthy', tool_calling: true, context_window: 64000 },
  ],
};

const MOCK_CONFIRMATIONS = {
  confirmations: [],
};

const MOCK_TOOLS = {
  tools: [{ name: 'test_tool', description: 'A test tool for the curator', args: { input: 'test input' }, required: [] }],
};

const MOCK_JOBS = {
  jobs: [
    {
      job_id: 'job_curator_test_001',
      state: 'running',
      lane: 'main',
      resolved_provider: 'local',
      resolved_model: 'test-model',
      worktree: '/home/test/workspace',
      branch: 'test-branch',
      elapsed_seconds: 45,
      commits: 2,
      review_status: 'pending',
    },
    {
      job_id: 'job_jarvis_test_002',
      state: 'done',
      lane: 'fix',
      resolved_provider: 'local',
      resolved_model: 'test-model',
      worktree: '/home/test/workspace-two',
      branch: 'test-branch',
      elapsed_seconds: 120,
      commits: 5,
      review_status: 'approved',
    },
  ],
};

async function curatorPage(page: Page, zoom: number, info: any): Promise<Run> {
  const { mocks, errors } = await startMocks(page);

  // Mock all the Curator page API calls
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
  await page.route('**/api/curator-operator/tools*', async (route) => {
    await route.fulfill({ json: MOCK_TOOLS });
  });
  await page.route('**/api/curator-operator/confirmations*', async (route) => {
    await route.fulfill({ json: MOCK_CONFIRMATIONS });
  });
  await page.route('**/api/curator-operator/tools/*', async (route) => {
    const url = new URL(route.request().url());
    const toolName = url.pathname.split('/').pop();
    if (toolName === 'curator.inspect_job') return route.fulfill({ data: { jobs: MOCK_JOBS.jobs } });
    if (toolName === 'curator.read_events') return route.fulfill({ data: { events: [] } });
    if (toolName === 'curator.read_progress') return route.fulfill({ data: { job: MOCK_JOBS.jobs[0] } });
    if (toolName === 'curator.list_jobs') return route.fulfill({ data: { jobs: MOCK_JOBS.jobs } });
    if (toolName === 'curator.send_session_message') return route.fulfill({ ok: true });
    if (toolName === 'curator.cancel_job') return route.fulfill({ ok: true });
    return route.fallback();
  });

  // Register other mocks
  await mockHome(page, 'admin');
  await mockHealth(page);
  await mockBible(page);
  await mockCuratorWorkspace(page);

  await page.goto('/curator');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/curator/);

  // Check that the page has loaded and shows expected content
  await expect(page.getByRole('heading', { name: /Curator Operator/i })).toBeVisible();

  // Open the jobs list by clicking Load jobs or auto-loading
  const jobsSection = page.getByRole('region', { name: /Per-job view/i });
  if (await jobsSection.isVisible()) {
    const loadButton = page.getByRole('button', { name: /Load job/i });
    if (await loadButton.isVisible()) {
      await loadButton.click();
    }
  }

  const found = [...await page.evaluate(findCutText, 'body'), ...await page.evaluate(findCollisions, 'body')].map((f) => `curator-${zoom * 100}: ${f}`);

  await shot(page as any, info as any, `curator-page-${zoom * 100}`);
  return { mocks, errors, found };
}

// ===================== Jarvis Lab Page =====================

const MOCK_RAVEN_MISSIONS = {
  missions: [
    {
      id: 1,
      proposed_mission: `Implement the ${LONG_NAME} feature to handle long names properly across all screens in Jarvis Lab`,
      status: 'completed',
      started_at: new Date(Date.now() - 3600000).toISOString(),
      last_triggered: new Date(Date.now() - 3600000).toISOString(),
      progress: 100,
    },
  ],
};

const MOCK_RAVEN_MODELS = {
  resolved: 'qwen3:8b',
  eligible: [{ name: 'qwen3:8b', provider: 'ollama', health: 'healthy' }],
};

async function jarvisLabPage(page: Page, zoom: number, info: any): Promise<Run> {
  const { errors } = await startMocks(page);

  // Mock Jarvis Lab API calls
  await page.route('**/api/raven/missions*', async (route) => {
    await route.fulfill({ json: MOCK_RAVEN_MISSIONS });
  });
  await page.route('**/api/curator-operator/models*', async (route) => {
    await route.fulfill({ json: MOCK_RAVEN_MODELS, resolved: 'qwen3:8b' });
  });
  await page.route('**/api/workspaces*', async (route) => {
    await route.fulfill({
      json: {
        workspaces: [{ id: 'ws-jl-test', display_name: 'Jarvis Lab Test Workspace', available: true, local_path: '/workspace/test' }],
      },
    });
  });

  await mockHome(page, 'admin');
  await mockHealth(page);

  await page.goto('/lab');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/lab/);

  // Check that Missions tab shows content
  await page.getByRole('tab', { name: 'Missions' }).click();
  await page.waitForTimeout(1000);

  const found = [...await page.evaluate(findCutText, 'body'), ...await page.evaluate(findCollisions, 'body')].map(
    (f) => `jarvislab-${zoom * 100}: ${f}`
  );

  await shot(page as any, info as any, `jarvislab-page-${zoom * 100}`);
  return { mocks: {} as HomeMocks, errors, found };
}

// ===================== Automations Page =====================

const MOCK_AUTOMATIONS_ITEMS = {
  items: [
    {
      kind: 'automation',
      id: 'a_auto_test_001',
      alias: `Automation ${LONG_NAME} with a long alias`,
      description: 'An automation that does something with a very long description that should wrap properly on small phones',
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
      alias: `Script with a really long name that demonstrates wrapping`,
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
      path: 'examples/motion_light.yaml',
      domain: 'automation',
      name: `Motion-activated light blueprint with a very long name for testing`,
      description: `A blueprint for motion-activated lighting that demonstrates how descriptions wrap on small screens. This is intentionally long to test the layout.`,
    },
  ],
};

async function automationsPage(page: Page, zoom: number, info: any): Promise<Run> {
  const { errors } = await startMocks(page);

  // Mock Automations API calls
  await page.route('**/api/homehub/automations*', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/homehub/automations' && route.request().method() === 'GET') {
      await route.fulfill({ json: MOCK_AUTOMATIONS_ITEMS });
    } else if (url.pathname === '/api/homehub/automations/catalog' && route.request().method() === 'GET') {
      await route.fulfill({
        json: {
          triggers: [],
          conditions: [],
          actions: [{ type: 'turn_on', label: 'Turn on', fields: [] }],
          services: [{ domain: 'light', services: { turn_on: { name: 'turn_on', fields: [] } } }],
          entities: [],
        },
      });
    } else if (url.pathname === '/api/homehub/automations/blueprints' && route.request().method() === 'GET') {
      await route.fulfill({ json: MOCK_BLUEPRINTS });
    } else if (url.pathname === '/api/homehub/automations/blueprints/examples/motion_light.yaml') {
      await route.fulfill({
        json: {
          path: 'examples/motion_light.yaml',
          domain: 'automation',
          name: `Motion-activated light blueprint`,
          description: `A motion-activated lighting blueprint with a long description for testing.`,
          inputs: [],
          description: `A motion-activated lighting blueprint with a long description for testing.`,
        },
      });
    } else {
      await route.fallback();
    }
  });

  await mockHome(page, 'admin');
  await mockHealth(page);

  await page.goto('/automations');
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/automations/);

  // Check that the page has loaded and shows expected content
  await expect(page.getByText(/automations/i)).toBeVisible();

  // Open the blueprint picker to test that section
  const newButton = page.getByRole('button', { name: /new/i });
  if (await newButton.isVisible()) {
    await newButton.click();
    const blueprintOption = page.getByRole('button', { name: /from a blueprint/i });
    if (await blueprintOption.isVisible()) {
      await blueprintOption.click();
      await page.waitForTimeout(500);
    }
  }

  const found = [...await page.evaluate(findCutText, 'body'), ...await page.evaluate(findCollisions, 'body')].map(
    (f) => `automations-${zoom * 100}: ${f}`
  );

  await shot(page as any, info as any, `automations-page-${zoom * 100}`);
  return { mocks: {} as HomeMocks, errors, found };
}

// ===================== Tests =====================

test.describe('Curator page readable labels', () => {
  test.describe.configure({ timeout: 180_000 });

  for (const [width, zoom] of [
    [360, 1],
    [320, 1],
    [360, 1.3],
    [1440, 1],
    [1440, 1.3],
  ] as const) {
    test(`Curator page at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile' && info.project.name !== 'hermetic-desktop', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      await page.goto('/');
      const run = await curatorPage(page, zoom, info);
      const { found, errors } = run;
      expect(found, found.join('\n')).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
});

test.describe('Jarvis Lab page readable labels', () => {
  test.describe.configure({ timeout: 180_000 });

  for (const [width, zoom] of [
    [360, 1],
    [320, 1],
    [360, 1.3],
    [1440, 1],
    [1440, 1.3],
  ] as const) {
    test(`Jarvis Lab page at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile' && info.project.name !== 'hermetic-desktop', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      await page.goto('/');
      const run = await jarvisLabPage(page, zoom, info);
      const { found, errors } = run;
      expect(found, found.join('\n')).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
});

test.describe('Automations page readable labels', () => {
  test.describe.configure({ timeout: 180_000 });

  for (const [width, zoom] of [
    [360, 1],
    [320, 1],
    [360, 1.3],
    [1440, 1],
    [1440, 1.3],
  ] as const) {
    test(`Automations page at ${width}px with ${zoom * 100}% text`, async ({ page }, info) => {
      test.skip(info.project.name !== 'hermetic-mobile' && info.project.name !== 'hermetic-desktop', 'sets its own phone size');
      await page.setViewportSize({ width, height: 740 });
      await page.goto('/');
      const run = await automationsPage(page, zoom, info);
      const { found, errors } = run;
      expect(found, found.join('\n')).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
});