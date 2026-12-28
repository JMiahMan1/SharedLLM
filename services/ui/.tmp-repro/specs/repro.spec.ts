import { test, expect, type Page } from '@playwright/test';
import { mockHome } from '../../e2e/fixtures/homeMocks';
import { mockHealth } from '../../e2e/fixtures/healthMocks';
import { enlargeText } from '../../e2e/fixtures/cutText';
import { quietHotReload } from '../../e2e/fixtures/pageAudit';

const LONG_NAME = 'Bartholomew-Maximilian Featherstonehaugh-Worthington-The-Third';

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

test('repro dropped word break at 320px 130%', async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 320, height: 740 });
  await quietHotReload(page);
  await mockHome(page, 'admin');
  await mockJarvisLab(page);
  await mockHealth(page);
  await page.goto('/lab');
  await page.waitForLoadState('networkidle');
  await page.getByRole('button', { name: 'Training' }).click();
  await expect(page.getByRole('heading', { name: /The local model's classroom/i })).toBeVisible();
  await page.waitForTimeout(300);
  await enlargeText(page, 1.3);
  await page.waitForTimeout(300);

  const report = await page.evaluate(() => {
    const out: unknown[] = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const el = node.parentElement;
      const text = (node.textContent ?? '').trim();
      if (!el || text !== 'Dropped') continue;
      if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rects = [...range.getClientRects()].filter((r) => r.width > 0);
      const cs = getComputedStyle(el);
      const parent = el.parentElement;
      out.push({
        tag: el.tagName,
        className: el.className,
        fontSize: cs.fontSize,
        letterSpacing: cs.letterSpacing,
        overflowWrap: cs.overflowWrap,
        wordBreak: cs.wordBreak,
        elWidth: el.getBoundingClientRect().width,
        elScrollWidth: el.scrollWidth,
        parentTag: parent?.tagName,
        parentClass: parent?.className,
        parentWidth: parent?.getBoundingClientRect().width,
        gridParentClass: parent?.parentElement?.className,
        gridParentWidth: parent?.parentElement?.getBoundingClientRect().width,
        rectTops: rects.map((r) => Math.round(r.top)),
        rectCount: rects.length,
        text,
      });
    }
    return out;
  });
  // eslint-disable-next-line no-console
  console.log('REPORT:' + JSON.stringify(report, null, 1));
});
