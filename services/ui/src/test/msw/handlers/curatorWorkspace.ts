import { http, HttpResponse } from 'msw';

const WS_ID = 'ws-test-dev';
const JOB_ID = 'job_test0000000001';

// Mock data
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

export const curatorWorkspaceHandlers = [
  // List links
  http.get('/api/curator-workspace/links', ({ request }) => {
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'workspace_not_found' }, { status: 404 });
    }
    return HttpResponse.json({ workspace_id: WS_ID, links: mockLinks });
  }),

  // Create link
  http.post('/api/curator-workspace/links', async ({ request }) => {
    const body = await request.json() as { workspace_id: string; job_id: string };
    if (body.workspace_id !== WS_ID || body.job_id !== JOB_ID) {
      return HttpResponse.json({ error: 'curator_job_not_found' }, { status: 400 });
    }
    return HttpResponse.json({ link: mockLinks[0], created: true, sync: { status: 'synced', detail: 'OK' } });
  }),

  // Delete link
  http.delete('/api/curator-workspace/links', async ({ request }) => {
    const body = await request.json() as { workspace_id: string; job_id: string };
    if (body.workspace_id !== WS_ID || body.job_id !== JOB_ID) {
      return HttpResponse.json({ error: 'link_not_found' }, { status: 404 });
    }
    return HttpResponse.json({ removed: true, workspace_id: WS_ID, job_id: JOB_ID });
  }),

  // Get artifacts
  http.get('/api/curator-workspace/artifacts', ({ request }) => {
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    const jobId = new URL(request.url).searchParams.get('job_id');
    if (workspaceId !== WS_ID || jobId !== JOB_ID) {
      return HttpResponse.json({ error: 'artifacts_not_synced' }, { status: 404 });
    }
    return HttpResponse.json({ workspace_id: WS_ID, job_id: JOB_ID, artifacts: mockArtifacts });
  }),

  // Get TODO
  http.get('/api/curator-workspace/todo', ({ request }) => {
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    const jobId = new URL(request.url).searchParams.get('job_id');
    if (workspaceId !== WS_ID || jobId !== JOB_ID) {
      return HttpResponse.json({ error: 'artifacts_not_synced' }, { status: 404 });
    }
    return HttpResponse.json({ workspace_id: WS_ID, job_id: JOB_ID, content: mockTodo });
  }),

  // Get progress
  http.get('/api/curator-workspace/progress', ({ request }) => {
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    const jobId = new URL(request.url).searchParams.get('job_id');
    if (workspaceId !== WS_ID || jobId !== JOB_ID) {
      return HttpResponse.json({ error: 'artifacts_not_synced' }, { status: 404 });
    }
    return HttpResponse.json({ workspace_id: WS_ID, job_id: JOB_ID, content: mockProgress });
  }),

  // Sync
  http.post('/api/curator-workspace/sync', async ({ request }) => {
    const body = await request.json() as { workspace_id: string; job_id?: string };
    if (body.workspace_id !== WS_ID) {
      return HttpResponse.json({ error: 'workspace_not_found' }, { status: 404 });
    }
    if (body.job_id && body.job_id !== JOB_ID) {
      return HttpResponse.json({ results: [{ job_id: body.job_id, status: 'link_not_found' }] });
    }
    return HttpResponse.json({ results: [{ job_id: JOB_ID, status: 'unchanged', last_event_sequence: 2 }] });
  }),

  // Reviews list
  http.get('/api/curator-workspace/reviews', ({ request }) => {
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (workspaceId !== WS_ID) {
      return HttpResponse.json({ reviews: [], total: 0 });
    }
    return HttpResponse.json(mockReviewsResponse);
  }),

  // Job diff
  http.get('/api/curator-workspace/jobs/:jobId/diff', ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'diff_not_found' }, { status: 404 });
    }
    return HttpResponse.json(mockDiffResponse);
  }),

  // Job file diff
  http.get('/api/curator-workspace/jobs/:jobId/diff/file', ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    const path = new URL(request.url).searchParams.get('path');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'file_not_found' }, { status: 404 });
    }
    if (path !== 'src/main.py' && path !== 'tests/test_main.py') {
      return HttpResponse.json({ error: 'file_not_found' }, { status: 404 });
    }
    return HttpResponse.json(mockFileDiffResponse);
  }),

  // Job diff lines
  http.get('/api/curator-workspace/jobs/:jobId/diff/lines', ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'lines_not_found' }, { status: 404 });
    }
    return HttpResponse.json({
      lines: [
        { n: 1, text: "def main():" },
        { n: 2, text: "    print('hello')" },
        { n: 3, text: "    print('new')" },
        { n: 4, text: '    return 0' },
      ],
    });
  }),

  // Job comments
  http.get('/api/curator-workspace/jobs/:jobId/comments', ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'comments_not_found' }, { status: 404 });
    }
    return HttpResponse.json(mockCommentsResponse);
  }),

  // Post comment
  http.post('/api/curator-workspace/jobs/:jobId/comments', async ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'job_not_found' }, { status: 404 });
    }
    const body = await request.json() as Record<string, unknown>;
    return HttpResponse.json({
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
    }, { status: 201 });
  }),

  // Patch comment
  http.patch('/api/curator-workspace/comments/:commentId', async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    return HttpResponse.json({
      id: params.commentId,
      path: 'src/main.py',
      side: 'new',
      line: 12,
      start_line: 12,
      body: body.body || 'updated',
      author: 'reviewer',
      author_kind: 'person',
      severity: 'medium',
      head_sha: 'abc123def456',
      outdated: false,
      resolved: body.resolved ?? false,
      created_at: '2026-12-20T10:10:00+00:00',
    });
  }),

  // Delete comment
  http.delete('/api/curator-workspace/comments/:commentId', ({ params }) => {
    return HttpResponse.json({ deleted: true });
  }),

  // Post verdict
  http.post('/api/curator-workspace/jobs/:jobId/verdict', async ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'job_not_found' }, { status: 404 });
    }
    const body = await request.json() as Record<string, unknown>;
    const verdict = body.verdict as string;
    const headSha = body.head_sha as string;

    if (headSha !== 'abc123def456') {
      return HttpResponse.json({ error: 'stale', head_sha: 'abc123def456' }, { status: 409 });
    }

    const decisionMap: Record<string, string> = {
      approve: 'accepted',
      send_back: 'fixup_queued',
      disapprove: 'rejected',
      comment: 'commented',
    };

    return HttpResponse.json({
      decision: decisionMap[verdict] || 'unknown',
      job_id: JOB_ID,
      head_sha: headSha,
    });
  }),

  // Get job file
  http.get('/api/curator-workspace/jobs/:jobId/file', ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    const path = new URL(request.url).searchParams.get('path');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'file_not_found' }, { status: 404 });
    }
    if (path !== 'src/main.py') {
      return HttpResponse.json({ error: 'file_not_found' }, { status: 404 });
    }
    return HttpResponse.json(mockFileContentResponse);
  }),

  // Post edits
  http.post('/api/curator-workspace/jobs/:jobId/edits', async ({ params, request }) => {
    const jobId = params.jobId as string;
    const workspaceId = new URL(request.url).searchParams.get('workspace_id');
    if (jobId !== JOB_ID || workspaceId !== WS_ID) {
      return HttpResponse.json({ error: 'job_not_found' }, { status: 404 });
    }
    const body = await request.json() as Record<string, unknown>;
    const headSha = body.head_sha as string;

    if (headSha !== 'abc123def456') {
      return HttpResponse.json({ error: 'stale', head_sha: 'abc123def456' }, { status: 409 });
    }

    const files = body.files as Array<Record<string, unknown>>;
    for (const f of files) {
      if (f.blob_sha !== 'blob123' && f.blob_sha !== null) {
        return HttpResponse.json({ error: 'stale', head_sha: 'abc123def456', blob_sha: 'blob123' }, { status: 409 });
      }
    }

    return HttpResponse.json(mockEditsResponse, { status: 201 });
  }),
];
