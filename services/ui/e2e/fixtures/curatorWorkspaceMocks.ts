import type { Page, Route } from '@playwright/test';

const WS_ID = 'ws-test-dev';
const JOB_ID = 'job_test0000000001';

const mockLinks = [
  {
    job_id: JOB_ID,
    workspace_id: WS_ID,
    linked_by: 'testuser',
    linked_at: '2026-12-20T10:00:00+00:00',
    last_synced_at: '2026-12-20T10:05:00+00:00',
    last_sync_status: 'synced',
    last_sync_detail: 'OK',
  },
];

const longLine = "const veryLongLine = 'this is an intentionally very long line of code that should not make the page scroll sideways because the code block itself should handle horizontal overflow; " + 'x'.repeat(240) + "';";

function makeBigFileDiff() {
  const lines: Array<{ type: 'context' | 'add' | 'del'; old: number | null; new: number | null; text: string }> = [];
  lines.push({ type: 'context', old: 1, new: 1, text: 'export function bigChange() {' });
  lines.push({ type: 'context', old: 2, new: 2, text: longLine });
  // 600 changed lines (300 deletions + 300 additions) to satisfy "600 changed lines"
  for (let i = 0; i < 300; i++) {
    lines.push({ type: 'del', old: 3 + i, new: null, text: `  const oldValue${i} = ${i}; // old ${'long '.repeat(20)}` });
  }
  for (let i = 0; i < 300; i++) {
    lines.push({ type: 'add', old: null, new: 3 + i, text: `  const newValue${i} = ${i}; // new ${'long '.repeat(20)}` });
  }
  lines.push({ type: 'context', old: 303, new: 303, text: '  return true;' });
  lines.push({ type: 'context', old: 304, new: 304, text: '}' });
  return {
    path: 'src/big_change.ts',
    old_path: 'src/big_change.ts',
    status: 'modified',
    hunks: [
      {
        header: '@@ -1,304 +1,304 @@ export function bigChange()',
        old_start: 1,
        old_lines: 304,
        new_start: 1,
        new_lines: 304,
        lines,
      },
    ],
    too_large: false,
    binary: false,
  };
}

const mockFiles = [
  { path: 'src/big_change.ts', old_path: 'src/big_change.ts', status: 'modified', additions: 300, deletions: 300, generated: false, too_large: false },
  { path: 'src/main.py', old_path: 'src/main.py', status: 'modified', additions: 30, deletions: 5, generated: false, too_large: false },
  { path: 'src/utils/helpers.ts', old_path: 'src/utils/helpers.ts', status: 'modified', additions: 12, deletions: 4, generated: false, too_large: false },
  { path: 'src/components/Button.tsx', old_path: 'src/components/Button.tsx', status: 'added', additions: 40, deletions: 0, generated: false, too_large: false },
  { path: 'src/old.ts', old_path: 'src/old.ts', status: 'deleted', additions: 0, deletions: 18, generated: false, too_large: false },
  { path: 'tests/main.test.ts', old_path: 'tests/main.test.ts', status: 'modified', additions: 20, deletions: 5, generated: false, too_large: false },
  { path: 'src/generated/schema.ts', old_path: 'src/generated/schema.ts', status: 'modified', additions: 8, deletions: 2, generated: true, too_large: false },
];

const mockRun = {
  job_id: JOB_ID,
  workspace_id: WS_ID,
  state: 'running',
  kind: 'backend_agentic',
  priority: 3,
  lane: 'main',
  resolved_provider: 'local',
  resolved_model: 'test-model',
  worktree: '/app/data/curator/worktrees/SharedLLM-testws',
  branch: `curator/${JOB_ID}`,
  base_sha: '5282eeae8deadbeef',
  commit_sha: 'abc123def456',
  brief_sha: 'sha256:abc123',
  title: 'Fix the greeting shown to the person',
  commits: 1,
  last_commit: '2026-12-20T10:05:00+00:00',
  attempts: 1,
  fixups: [],
  created_at: '2026-12-20T10:00:00+00:00',
  updated_at: '2026-12-20T10:05:00+00:00',
  started_at: '2026-12-20T10:01:00+00:00',
  ended_at: null,
  review: null,
  review_verdict: null,
  review_status: null,
};

const mockTodo = `# TODO\n\n- [ ] curator-item:impl Implement feature X\n- [x] curator-item:test Write tests\n- [ ] curator-item:review Code review\n`;
const mockProgress = `# Progress\n\n#1 JOB_STARTED\nJob started\n\n#2 COMMIT\nCommit abc123def456\n`;

const mockArtifacts = {
  run: mockRun,
  todo: mockTodo,
  progress: mockProgress,
  paths: { run_json: `curator/run-${JOB_ID}/run.json`, todo_md: `curator/run-${JOB_ID}/TODO.md`, progress_md: `curator/run-${JOB_ID}/progress.md` },
};

const mockDiffResponse = {
  job_id: JOB_ID,
  title: 'Fix the greeting shown to the person',
  brief: 'Make the welcome message clear and correct.',
  base_sha: 'base123',
  head_sha: 'abc123def456',
  commits: [{ sha: 'abc123def456', subject: 'feat: fix greeting', author: 'curator', at: '2026-12-20T10:05:00+00:00' }],
  files: mockFiles,
  totals: { files: mockFiles.length, additions: 410, deletions: 329 },
  uncommitted: false,
};

function fileDiffFor(path: string) {
  if (path === 'src/big_change.ts') return makeBigFileDiff();
  const f = mockFiles.find((x) => x.path === path) || mockFiles[0];
  const status = f.status;
  const baseName = path.split('/').pop() || path;
  return {
    path,
    old_path: path,
    status,
    hunks: [
      {
        header: '@@ -1,4 +1,4 @@',
        old_start: 1,
        old_lines: 4,
        new_start: 1,
        new_lines: 4,
        lines: [
          { type: 'context', old: 1, new: 1, text: `// ${baseName}` },
          ...(status !== 'added' ? [{ type: 'del' as const, old: 2, new: null, text: "print('old greeting')" }] : []),
          ...(status !== 'deleted' ? [{ type: 'add' as const, old: null, new: 2, text: "print('new greeting')" }] : []),
          { type: 'context', old: status === 'added' ? null : 3, new: status === 'deleted' ? null : 3, text: 'return 0' },
        ],
      },
    ],
    too_large: false,
    binary: false,
  };
}

const mockCommentsResponse = {
  comments: [
    {
      id: 'cmt_123',
      path: 'src/main.py',
      side: 'new',
      line: 2,
      start_line: 2,
      body: 'This should be clearer.',
      author: 'reviewer',
      author_kind: 'person',
      severity: 'medium',
      head_sha: 'abc123def456',
      outdated: false,
      resolved: false,
      created_at: '2026-12-20T10:10:00+00:00',
    },
  ],
};

const mockReviewsResponse = {
  reviews: [
    {
      job_id: JOB_ID,
      title: 'Fix the greeting shown to the person',
      state: 'waiting',
      kind: 'backend_agentic',
      branch: `curator/${JOB_ID}`,
      repo: 'SharedLLM',
      why: 'A person needs to confirm the greeting is right before it goes out.',
      question: 'Should this greeting go in as it is?',
      files_changed: mockFiles.length,
      additions: 410,
      deletions: 329,
      head_sha: 'abc123def456',
      updated_at: '2026-12-20T10:05:00+00:00',
      rounds: 1,
      ai_verdict: 'approve',
    },
  ],
  total: 1,
};

export async function mockCuratorWorkspace(page: Page): Promise<void> {
  await page.route('**/api/curator-workspace/links*', async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: { workspace_id: WS_ID, links: mockLinks } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'workspace_not_found' } });
    }
  });

  await page.route('**/api/curator-workspace/artifacts*', async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    const jobId = url.searchParams.get('job_id');
    if (workspaceId === WS_ID && jobId === JOB_ID) {
      await route.fulfill({ json: { workspace_id: WS_ID, job_id: JOB_ID, artifacts: mockArtifacts } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'artifacts_not_synced' } });
    }
  });

  await page.route('**/api/curator-workspace/reviews*', async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: mockReviewsResponse });
    } else {
      await route.fulfill({ json: { reviews: [], total: 0 } });
    }
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/diff\/file.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    const path = url.searchParams.get('path') || mockFiles[0].path;
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: fileDiffFor(path) });
    } else {
      await route.fulfill({ status: 404, json: { error: 'file_not_found' } });
    }
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/diff.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: mockDiffResponse });
    } else {
      await route.fulfill({ status: 404, json: { error: 'diff_not_found' } });
    }
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/comments.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      if (route.request().method() === 'GET') {
        await route.fulfill({ json: mockCommentsResponse });
      } else {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        await route.fulfill({
          status: 201,
          json: {
            id: `cmt_${Date.now()}`,
            path: body.path || '',
            side: body.side || 'new',
            line: body.line ?? null,
            start_line: body.start_line ?? null,
            body: body.body || '',
            author: 'testuser',
            author_kind: 'person',
            severity: null,
            head_sha: body.head_sha || '',
            outdated: false,
            resolved: false,
            created_at: new Date().toISOString(),
            draft: true,
          },
        });
      }
    } else {
      await route.fulfill({ status: 404, json: { error: 'comments_not_found' } });
    }
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/verdict.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId !== WS_ID) {
      await route.fulfill({ status: 404, json: { error: 'job_not_found' } });
      return;
    }
    const body = route.request().postDataJSON() as Record<string, unknown>;
    const verdict = body.verdict as string;
    const headSha = body.head_sha as string;
    if (headSha !== 'abc123def456') {
      await route.fulfill({ status: 409, json: { error: 'stale', head_sha: 'abc123def456' } });
      return;
    }
    const decisionMap: Record<string, string> = { approve: 'accepted', send_back: 'fixup_queued', disapprove: 'rejected', comment: 'commented' };
    await route.fulfill({ json: { decision: decisionMap[verdict] || 'unknown', job_id: JOB_ID, head_sha: headSha } });
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/file.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    const path = url.searchParams.get('path') || 'src/main.py';
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: { path, content: "print('new greeting')\nreturn 0\n", blob_sha: 'blob123', head_sha: 'abc123def456', eol: 'lf', final_newline: true, size: 30 } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'file_not_found' } });
    }
  });

  await page.route(/\/api\/curator-workspace\/jobs\/.*\/edits.*/, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId !== WS_ID) {
      await route.fulfill({ status: 404, json: { error: 'job_not_found' } });
      return;
    }
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.head_sha !== 'abc123def456') {
      await route.fulfill({ status: 409, json: { error: 'stale', head_sha: 'abc123def456' } });
      return;
    }
    await route.fulfill({ status: 201, json: { head_sha: 'newhead456', commit: 'newcommit789', files_changed: 1, warnings: [] } });
  });

  await page.route(`**/api/curator-workspace/run*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) await route.fulfill({ json: { run: mockRun } });
    else await route.fulfill({ status: 404, json: { error: 'not_found' } });
  });
  await page.route(`**/api/curator-workspace/todo*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) await route.fulfill({ json: { workspace_id: WS_ID, job_id: JOB_ID, path: mockArtifacts.paths.todo_md, content: mockTodo } });
    else await route.fulfill({ status: 404, json: { error: 'not_found' } });
  });
  await page.route(`**/api/curator-workspace/progress*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) await route.fulfill({ json: { workspace_id: WS_ID, job_id: JOB_ID, path: mockArtifacts.paths.progress_md, content: mockProgress } });
    else await route.fulfill({ status: 404, json: { error: 'not_found' } });
  });

  await page.route('**/api/workspaces*', async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== '/api/workspaces') { await route.fallback(); return; }
    await route.fulfill({
      json: {
        status: 'SUCCESS',
        workspaces: [{ id: WS_ID, display_name: WS_ID, local_path: 'SharedLLM', resolved_path: '/workspace/SharedLLM', available: true, scope: 'system', capabilities: [], sync_mode: 'local_git_authoritative', auto_pull_enabled: false, privacy: 'dev', nextcloud_synced: false }],
      },
    });
  });
}
