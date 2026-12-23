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
  title: 'Test job',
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

const mockTodo = `# TODO

- [ ] curator-item:impl Implement feature X
- [x] curator-item:test Write tests
- [ ] curator-item:review Code review

## Notes

Operator should review the implementation.`;

const mockProgress = `# Progress

#1 JOB_STARTED
Job started with worktree /app/data/curator/worktrees/SharedLLM-testws

#2 COMMIT
Commit abc123def456: feat: implement X`;

const mockArtifacts = {
  run: mockRun,
  todo: mockTodo,
  progress: mockProgress,
  paths: {
    run_json: `curator/run-${JOB_ID}/run.json`,
    todo_md: `curator/run-${JOB_ID}/TODO.md`,
    progress_md: `curator/run-${JOB_ID}/progress.md`,
  },
};

const mockDiffResponse = {
  job_id: JOB_ID,
  title: 'Test job',
  brief: 'Implement feature X',
  base_sha: 'base123',
  head_sha: 'abc123def456',
  commits: [
    { sha: 'abc123def456', subject: 'feat: implement X', author: 'curator', at: '2026-12-20T10:05:00+00:00' },
  ],
  files: [
    { path: 'src/main.py', old_path: 'src/main.py', status: 'modified', additions: 30, deletions: 5, generated: false, too_large: false },
    { path: 'tests/test_main.py', old_path: 'tests/test_main.py', status: 'added', additions: 20, deletions: 5, generated: false, too_large: false },
  ],
  totals: { files: 2, additions: 50, deletions: 10 },
  uncommitted: false,
};

const mockFileDiffResponse = {
  path: 'src/main.py',
  old_path: 'src/main.py',
  status: 'modified',
  hunks: [
    {
      header: '@@ -10,7 +10,7 @@ def main():',
      old_start: 10,
      old_lines: 7,
      new_start: 10,
      new_lines: 7,
      lines: [
        { type: 'context', old: 10, new: 10, text: 'def main():' },
        { type: 'context', old: 11, new: 11, text: "    print('hello')" },
        { type: 'del', old: 12, new: null, text: "    print('old')" },
        { type: 'add', old: null, new: 12, text: "    print('new')" },
        { type: 'context', old: 13, new: 13, text: '    return 0' },
      ],
    },
  ],
  too_large: false,
  binary: false,
};

const mockCommentsResponse = {
  comments: [
    {
      id: 'cmt_123',
      path: 'src/main.py',
      side: 'new',
      line: 12,
      start_line: 12,
      body: 'This should be reviewed',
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

const mockFileContentResponse = {
  path: 'src/main.py',
  content: "def main():\n    print('hello')\n    print('new')\n    return 0\n",
  blob_sha: 'blob123',
  head_sha: 'abc123def456',
  eol: 'lf',
  final_newline: true,
  size: 56,
};

const mockEditsResponse = {
  head_sha: 'newhead456',
  commit: 'newcommit789',
  files_changed: 1,
  warnings: [],
};

const mockReviewsResponse = {
  reviews: [
    {
      job_id: JOB_ID,
      title: 'Test job',
      state: 'waiting',
      kind: 'backend_agentic',
      branch: `curator/${JOB_ID}`,
      repo: 'SharedLLM',
      why: 'AI review flagged potential issues',
      question: 'Should the AI\'s approach be approved?',
      files_changed: 2,
      additions: 50,
      deletions: 10,
      head_sha: 'abc123def456',
      updated_at: '2026-12-20T10:05:00+00:00',
      rounds: 1,
      ai_verdict: 'approve',
    },
  ],
  total: 1,
};

export async function mockCuratorWorkspace(page: Page): Promise<void> {
  // Curator workspace links
  await page.route('**/api/curator-workspace/links*', async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: { workspace_id: WS_ID, links: mockLinks } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'workspace_not_found' } });
    }
  });

  // Curator workspace artifacts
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

  // Curator workspace reviews
  await page.route('**/api/curator-workspace/reviews*', async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: mockReviewsResponse });
    } else {
      await route.fulfill({ json: { reviews: [], total: 0 } });
    }
  });

  // Curator job diff
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/diff*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({ json: mockDiffResponse });
    } else {
      await route.fulfill({ status: 404, json: { error: 'diff_not_found' } });
    }
  });

  // Curator job file diff
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/diff/file*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    const path = url.searchParams.get('path');
    if (workspaceId === WS_ID && (path === 'src/main.py' || path === 'tests/test_main.py')) {
      await route.fulfill({ json: mockFileDiffResponse });
    } else {
      await route.fulfill({ status: 404, json: { error: 'file_not_found' } });
    }
  });

  // Curator job diff lines
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/diff/lines*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      await route.fulfill({
        json: {
          lines: [
            { n: 1, text: "def main():" },
            { n: 2, text: "    print('hello')" },
            { n: 3, text: "    print('new')" },
            { n: 4, text: '    return 0' },
          ],
        },
      });
    } else {
      await route.fulfill({ status: 404, json: { error: 'lines_not_found' } });
    }
  });

  // Curator job comments
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/comments*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      if (route.request().method() === 'GET') {
        await route.fulfill({ json: mockCommentsResponse });
      } else if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON();
        await route.fulfill({
          status: 201,
          json: {
            id: `cmt_${Date.now()}`,
            path: body.path || '',
            side: body.side || 'new',
            line: body.line || null,
            start_line: body.start_line || null,
            body: body.body || '',
            author: 'testuser',
            author_kind: 'person',
            severity: null,
            head_sha: body.head_sha || '',
            outdated: false,
            resolved: false,
            created_at: new Date().toISOString(),
            draft: body.draft || false,
          },
        });
      }
    } else {
      await route.fulfill({ status: 404, json: { error: 'comments_not_found' } });
    }
  });

  // Curator job verdict
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/verdict*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      const body = route.request().postDataJSON();
      const verdict = body.verdict as string;
      const headSha = body.head_sha as string;

      if (headSha !== 'abc123def456') {
        await route.fulfill({ status: 409, json: { error: 'stale', head_sha: 'abc123def456' } });
        return;
      }

      const decisionMap: Record<string, string> = {
        approve: 'accepted',
        send_back: 'fixup_queued',
        disapprove: 'rejected',
        comment: 'commented',
      };

      await route.fulfill({
        json: {
          decision: decisionMap[verdict] || 'unknown',
          job_id: JOB_ID,
          head_sha: headSha,
        },
      });
    } else {
      await route.fulfill({ status: 404, json: { error: 'job_not_found' } });
    }
  });

  // Curator job file
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/file*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    const path = url.searchParams.get('path');
    if (workspaceId === WS_ID && path === 'src/main.py') {
      await route.fulfill({ json: mockFileContentResponse });
    } else {
      await route.fulfill({ status: 404, json: { error: 'file_not_found' } });
    }
  });

  // Curator job edits
  await page.route(`**/api/curator-workspace/jobs/${JOB_ID}/edits*`, async (route: Route) => {
    const url = new URL(route.request().url());
    const workspaceId = url.searchParams.get('workspace_id');
    if (workspaceId === WS_ID) {
      const body = route.request().postDataJSON();
      const headSha = body.head_sha as string;

      if (headSha !== 'abc123def456') {
        await route.fulfill({ status: 409, json: { error: 'stale', head_sha: 'abc123def456' } });
        return;
      }

      const files = body.files as Array<Record<string, unknown>>;
      for (const f of files) {
        if (f.blob_sha !== 'blob123' && f.blob_sha !== null) {
          await route.fulfill({ status: 409, json: { error: 'stale', head_sha: 'abc123def456', blob_sha: 'blob123' } });
          return;
        }
      }

      await route.fulfill({ status: 201, json: mockEditsResponse });
    } else {
      await route.fulfill({ status: 404, json: { error: 'job_not_found' } });
    }
  });

  // Curator workspace run/artifacts (panel needs these)
  await page.route(`**/api/curator-workspace/run*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) {
      await route.fulfill({ json: { run: mockRun } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'not_found' } });
    }
  });
  await page.route(`**/api/curator-workspace/artifacts*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) {
      await route.fulfill({ json: mockArtifacts });
    } else {
      await route.fulfill({ status: 404, json: { error: 'not_found' } });
    }
  });
  await page.route(`**/api/curator-workspace/todo*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) {
      await route.fulfill({ json: { workspace_id: WS_ID, job_id: JOB_ID, path: mockArtifacts.paths.todo_md, content: mockTodo } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'not_found' } });
    }
  });
  await page.route(`**/api/curator-workspace/progress*`, async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('workspace_id') === WS_ID) {
      await route.fulfill({ json: { workspace_id: WS_ID, job_id: JOB_ID, path: mockArtifacts.paths.progress_md, content: mockProgress } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'not_found' } });
    }
  });

  // Workspace listing. Only the exact /api/workspaces path is answered here;
  // every other /api/workspaces/... path falls back to the earlier (homeMocks)
  // handlers, which know about storage summaries and the like.
  await page.route('**/api/workspaces*', async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== '/api/workspaces') {
      await route.fallback();
      return;
    }
    if (url.searchParams.has('rag_user')) {
      await route.fulfill({
        json: {
          status: 'SUCCESS',
          workspaces: [
            { id: WS_ID, display_name: WS_ID, privacy: 'dev', sync_mode: 'local', nextcloud_synced: false, owner_user: 'testuser' },
          ],
        },
      });
    } else {
      await route.fulfill({
        json: {
          status: 'SUCCESS',
          workspaces: [
            { id: WS_ID, display_name: WS_ID, local_path: 'SharedLLM', resolved_path: '/workspace/SharedLLM', available: true, scope: 'system', capabilities: [], sync_mode: 'local_git_authoritative', auto_pull_enabled: false, privacy: 'dev', nextcloud_synced: false },
          ],
        },
      });
    }
  });
}