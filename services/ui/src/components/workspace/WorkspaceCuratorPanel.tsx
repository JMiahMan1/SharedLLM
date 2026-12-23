import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import {
  Bot,
  CheckCheck,
  Code,
  ExternalLink,
  FileText,
  GitCompare,
  Link2,
  Loader2,
  MessageSquare,
  Minimize2,
  Pencil,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  Unlink,
  X,
  XCircle,
} from 'lucide-react';
import { api, type Workspace } from '../../services/api';
import Modal from '../ui/Modal';
import { CodeEditor } from '../editor/CodeEditor';
import { detectLanguage } from '../../lib/editorLanguages';
import type {
  CuratorWorkspaceArtifacts,
  CuratorWorkspaceLink,
  CuratorDiffResponse,
  CuratorFileDiff,
  CuratorComment,
  CuratorFileContentResponse,
  CuratorPostCommentResponse,
  CuratorPostEditsRequest,
  CuratorPostEditsResponse,
  CuratorPostVerdictRequest,
  CuratorPostVerdictResponse,
  CuratorReviewsResponse,
  CuratorVerdictRequest,
  CuratorEditsRequest,
} from '../../types/curator';
import { errorText } from '../../lib/errorText';

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function statusTone(status: string): string {
  const s = status.toLowerCase();
  if (s.includes('done') || s.includes('complete') || s.includes('pass') || s.includes('ok') || s.includes('synced')) return 'text-emerald-300 bg-emerald-500/10 border-emerald-500/20';
  if (s.includes('fail') || s.includes('error') || s.includes('reject') || s.includes('cancel')) return 'text-red-300 bg-red-500/10 border-red-500/20';
  if (s.includes('run') || s.includes('progress') || s.includes('pending') || s.includes('wait')) return 'text-amber-300 bg-amber-500/10 border-amber-500/20';
  return 'text-slate-300 bg-white/5 border-white/10';
}

function toggleCheckboxAtLine(markdown: string, lineIndex: number): string {
  const lines = markdown.split('\n');
  const line = lines[lineIndex] ?? '';
  if (line.match(/^(\s*[-*]\s*)\[ \](\s*)/)) {
    lines[lineIndex] = line.replace(/^(\s*[-*]\s*)\[ \](\s*)/, '$1[x]$2');
  } else if (line.match(/^(\s*[-*]\s*)\[[xX]\](\s*)/)) {
    lines[lineIndex] = line.replace(/^(\s*[-*]\s*)\[[xX]\](\s*)/, '$1[ ]$2');
  }
  return lines.join('\n');
}

function isCheckboxLine(line: string): boolean {
  return /^(\s*[-*]\s*)\[[ xX]\](\s*)/.test(line);
}

export interface DiffRow {
  type: 'context' | 'add' | 'del';
  /** 1-based line number in the original file, null for added rows. */
  old: number | null;
  /** 1-based line number in the new file, null for deleted rows. */
  new: number | null;
  text: string;
}

/**
 * Line diff used to show the reviewer their own changes before saving
 * ("the page shows the person's own diff before saving"). Trimms the common
 * prefix/suffix, then runs an LCS on the middle. Very large middles fall back
 * to marking the whole middle as changed so the preview stays responsive.
 */
export function computeLineDiff(oldText: string, newText: string): DiffRow[] {
  const oldLines = oldText.split('\n');
  const newLines = newText.split('\n');
  const rows: DiffRow[] = [];

  let prefix = 0;
  while (prefix < oldLines.length && prefix < newLines.length && oldLines[prefix] === newLines[prefix]) {
    rows.push({ type: 'context', old: prefix + 1, new: prefix + 1, text: oldLines[prefix] });
    prefix += 1;
  }

  let oldSuffix = oldLines.length;
  let newSuffix = newLines.length;
  while (oldSuffix > prefix && newSuffix > prefix && oldLines[oldSuffix - 1] === newLines[newSuffix - 1]) {
    oldSuffix -= 1;
    newSuffix -= 1;
  }

  const oldMid = oldLines.slice(prefix, oldSuffix);
  const newMid = newLines.slice(prefix, newSuffix);

  if (oldMid.length === 0 && newMid.length === 0) {
    // nothing between the prefix and suffix
  } else if (oldMid.length * newMid.length > 4_000_000) {
    // Too large for the LCS table: show the middle as one delete + one add.
    for (let i = 0; i < oldMid.length; i += 1) {
      rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
    }
    for (let j = 0; j < newMid.length; j += 1) {
      rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
    }
  } else {
    // Classic LCS dynamic programming over the changed middle.
    const m = oldMid.length;
    const n = newMid.length;
    const table: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0));
    for (let i = m - 1; i >= 0; i -= 1) {
      for (let j = n - 1; j >= 0; j -= 1) {
        table[i][j] = oldMid[i] === newMid[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (oldMid[i] === newMid[j]) {
        rows.push({ type: 'context', old: prefix + i + 1, new: prefix + j + 1, text: oldMid[i] });
        i += 1;
        j += 1;
      } else if (table[i + 1][j] >= table[i][j + 1]) {
        rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
        i += 1;
      } else {
        rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
        j += 1;
      }
    }
    while (i < m) {
      rows.push({ type: 'del', old: prefix + i + 1, new: null, text: oldMid[i] });
      i += 1;
    }
    while (j < n) {
      rows.push({ type: 'add', old: null, new: prefix + j + 1, text: newMid[j] });
      j += 1;
    }
  }

  // Common suffix: aligned at the end of both files, so the offset between
  // the two line numbers is constant.
  const suffixOffset = newLines.length - oldLines.length;
  for (let k = oldSuffix; k < oldLines.length; k += 1) {
    rows.push({ type: 'context', old: k + 1, new: k + suffixOffset + 1, text: oldLines[k] });
  }
  return rows;
}

const STORAGE_KEY_PREFIX = 'curator-review-draft-';

function getDraftStorageKey(workspaceId: string, jobId: string): string {
  return `${STORAGE_KEY_PREFIX}${workspaceId}-${jobId}`;
}

function loadDraft(workspaceId: string, jobId: string): {
  comments: Record<string, CuratorComment>;
  verdict?: CuratorVerdictRequest;
  fileEdits: Record<string, string>;
  /** Per-file blob shas captured when each file was opened (needed for edits). */
  blobShas?: Record<string, string>;
} | null {
  try {
    const key = getDraftStorageKey(workspaceId, jobId);
    const stored = localStorage.getItem(key);
    if (stored) return JSON.parse(stored);
  } catch {
    // ignore
  }
  return null;
}

function saveDraft(workspaceId: string, jobId: string, draft: {
  comments: Record<string, CuratorComment>;
  verdict?: CuratorVerdictRequest;
  fileEdits: Record<string, string>;
  blobShas?: Record<string, string>;
}): void {
  try {
    const key = getDraftStorageKey(workspaceId, jobId);
    localStorage.setItem(key, JSON.stringify(draft));
  } catch {
    // ignore quota exceeded
  }
}

function clearDraft(workspaceId: string, jobId: string): void {
  try {
    const key = getDraftStorageKey(workspaceId, jobId);
    localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

export default function WorkspaceCuratorPanel({
  workspace,
  isAdmin,
  initialTab,
}: {
  workspace: Workspace;
  isAdmin: boolean;
  /** Full-screen review route opens straight on the review view. */
  initialTab?: 'runs' | 'review';
}) {
  const queryClient = useQueryClient();
  const { jobId: urlJobId } = useParams<{ jobId?: string }>();
  const [jobIdInput, setJobIdInput] = useState('');
  const [selectedJobId, setSelectedJobId] = useState(urlJobId || '');
  const [todoDraft, setTodoDraft] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [busyAction, setBusyAction] = useState('');
  // The panel keeps its original single-page layout (linked runs + run
  // details together); the review view is an additional tab for admins.
  const [activeTab, setActiveTab] = useState<'runs' | 'review'>(initialTab ?? 'runs');

  const devWorkspace = workspace.privacy === 'dev';
  const nextcloudSynced =
    workspace.nextcloud_synced === true || String(workspace.sync_mode || '').toLowerCase() === 'nextcloud';
  const canLink = devWorkspace && !nextcloudSynced;
  const canManage = isAdmin && canLink;

  const linksQuery = useQuery({
    queryKey: ['curator-workspace-links', workspace.id],
    queryFn: () => api.listCuratorWorkspaceLinks(workspace.id),
    enabled: canLink,
  });

  const links = linksQuery.data?.links || [];
  const selectedLink: CuratorWorkspaceLink | undefined = links.find((l) => l.job_id === selectedJobId) || links[0];

  const effectiveJobId = selectedJobId || selectedLink?.job_id || '';

  // React 19 render-time prop tracking
  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspace.id);
  if (prevWorkspaceId !== workspace.id) {
    setPrevWorkspaceId(workspace.id);
    setSelectedJobId('');
    setJobIdInput('');
    setTodoDraft(null);
    setNoteDraft('');
    setActiveTab(initialTab ?? 'runs');
  }

  const [prevJobId, setPrevJobId] = useState(effectiveJobId);
  if (prevJobId !== effectiveJobId) {
    setPrevJobId(effectiveJobId);
    setTodoDraft(null);
    setNoteDraft('');
    // Note: we keep review drafts per job via localStorage
  }

  const artifactsQuery = useQuery({
    queryKey: ['curator-workspace-artifacts', workspace.id, effectiveJobId],
    queryFn: () => api.getCuratorWorkspaceArtifacts(workspace.id, effectiveJobId),
    enabled: canLink && Boolean(effectiveJobId),
  });

  const artifacts: CuratorWorkspaceArtifacts | null = artifactsQuery.data?.artifacts ?? null;
  const run = asRecord(artifacts?.run);
  const todoContent = artifacts?.todo ?? '';
  const progressContent = artifacts?.progress ?? '';
  const todoPath = asRecord(artifacts?.paths).todo_md ? String(asRecord(artifacts?.paths).todo_md) : `curator/run-${effectiveJobId}/TODO.md`;

  const displayedTodo = todoDraft ?? todoContent;

  // Review-specific state
  const [selectedFilePath, setSelectedFilePath] = useState<string>('');
  const [diffViewMode, setDiffViewMode] = useState<'unified' | 'side-by-side'>('unified');
  const [verdictDraft, setVerdictDraft] = useState<CuratorVerdictRequest | null>(() => {
    if (effectiveJobId) {
      const draft = loadDraft(workspace.id, effectiveJobId);
      return draft?.verdict || null;
    }
    return null;
  });
  const [fileEdits, setFileEdits] = useState<Record<string, string>>(() => {
    if (effectiveJobId) {
      const draft = loadDraft(workspace.id, effectiveJobId);
      return draft?.fileEdits || {};
    }
    return {};
  });
  const [showDisapproveModal, setShowDisapproveModal] = useState(false);
  const [disapproveReason, setDisapproveReason] = useState('');
  const [showEditor, setShowEditor] = useState(false);
  const [editingFilePath, setEditingFilePath] = useState<string>('');
  const [editingFileContent, setEditingFileContent] = useState('');
  const [editingFileBlobSha, setEditingFileBlobSha] = useState<string>('');
  /** Content the file had when it was opened — the base of "your changes". */
  const [editingFileOriginal, setEditingFileOriginal] = useState('');
  /** Per-file blob shas captured on open; edits commit all pending files. */
  const [fileBlobShas, setFileBlobShas] = useState<Record<string, string>>(() => {
    if (effectiveJobId) {
      const draft = loadDraft(workspace.id, effectiveJobId);
      return draft?.blobShas || {};
    }
    return {};
  });
  const [showOwnDiff, setShowOwnDiff] = useState(false);
  const [editorError, setEditorError] = useState<string>('');
  const [staleConflict, setStaleConflict] = useState<{
    serverHeadSha: string;
    serverBlobSha?: string;
    path: string;
    localContent: string;
    serverContent: string;
  } | null>(null);

  // Initialize draft state from localStorage during render (synchronous, no effect)
  const [draftComments, setDraftComments] = useState<Record<string, CuratorComment>>(() => {
    if (effectiveJobId) {
      const draft = loadDraft(workspace.id, effectiveJobId);
      return draft?.comments || {};
    }
    return {};
  });

  // Save drafts to localStorage when they change
  useEffect(() => {
    if (effectiveJobId) {
      saveDraft(workspace.id, effectiveJobId, {
        comments: draftComments,
        verdict: verdictDraft || undefined,
        fileEdits,
        blobShas: fileBlobShas,
      });
    }
  }, [draftComments, verdictDraft, fileEdits, fileBlobShas, workspace.id, effectiveJobId]);

  // Reviews query
  const reviewsQuery = useQuery({
    queryKey: ['curator-reviews', workspace.id, effectiveJobId],
    queryFn: () => api.listCuratorReviews(workspace.id, 'waiting', 50),
    enabled: canLink && Boolean(effectiveJobId) && activeTab === 'review',
  });

  // Diff query
  const diffQuery = useQuery({
    queryKey: ['curator-diff', workspace.id, effectiveJobId],
    queryFn: () => api.getCuratorJobDiff(workspace.id, effectiveJobId),
    enabled: canLink && Boolean(effectiveJobId) && activeTab === 'review',
  });

  // File diff query
  const fileDiffQuery = useQuery({
    queryKey: ['curator-file-diff', workspace.id, effectiveJobId, selectedFilePath],
    queryFn: () => api.getCuratorJobDiffFile(workspace.id, effectiveJobId, { path: selectedFilePath }),
    enabled: canLink && Boolean(effectiveJobId) && Boolean(selectedFilePath) && activeTab === 'review',
  });

  // Review head SHA, from the diff (fallback: the reviews list)
  const reviewHeadSha = diffQuery.data?.head_sha || reviewsQuery.data?.reviews[0]?.head_sha || '';

  // Comments query
  const commentsQuery = useQuery({
    queryKey: ['curator-comments', workspace.id, effectiveJobId],
    queryFn: () => api.getCuratorJobComments(workspace.id, effectiveJobId),
    enabled: canLink && Boolean(effectiveJobId) && activeTab === 'review',
  });

  // Merge server comments with drafts (using useMemo instead of useEffect)
  const mergedComments = useMemo(() => {
    const serverComments: Record<string, CuratorComment[]> = {};
    if (commentsQuery.data?.comments) {
      for (const c of commentsQuery.data.comments) {
        const key = `${c.path}:${c.side}:${c.line}:${c.start_line || c.line}`;
        if (!serverComments[key]) serverComments[key] = [];
        serverComments[key].push(c);
      }
    }
    return serverComments;
  }, [commentsQuery.data]);

  const linkMutation = useMutation({
    mutationFn: async () => {
      const jobId = jobIdInput.trim();
      if (!jobId) throw new Error('Job ID is required');
      return api.createCuratorWorkspaceLink({ workspace_id: workspace.id, job_id: jobId });
    },
    onSuccess: (data) => {
      toast.success(data.created ? 'Curator run linked' : 'Curator run already linked');
      setSelectedJobId(data.link.job_id);
      setJobIdInput('');
      void queryClient.invalidateQueries({ queryKey: ['curator-workspace-links', workspace.id] });
      void queryClient.invalidateQueries({ queryKey: ['curator-workspace-artifacts', workspace.id, data.link.job_id] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not link Curator run')),
  });

  const unlinkMutation = useMutation({
    mutationFn: async (jobId: string) => api.deleteCuratorWorkspaceLink({ workspace_id: workspace.id, job_id: jobId }),
    onSuccess: (_data, jobId) => {
      toast.success('Curator run unlinked');
      if (selectedJobId === jobId) setSelectedJobId('');
      setTodoDraft(null);
      void queryClient.invalidateQueries({ queryKey: ['curator-workspace-links', workspace.id] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not unlink Curator run')),
  });

  const syncMutation = useMutation({
    mutationFn: async (jobId?: string) => api.syncCuratorWorkspace({ workspace_id: workspace.id, ...(jobId ? { job_id: jobId } : {}) }),
    onSuccess: () => {
      toast.success('Sync requested');
      void queryClient.invalidateQueries({ queryKey: ['curator-workspace-links', workspace.id] });
      if (effectiveJobId) void queryClient.invalidateQueries({ queryKey: ['curator-workspace-artifacts', workspace.id, effectiveJobId] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not sync Curator artifacts')),
  });

  // Review mutations
  const postCommentMutation = useMutation({
    mutationFn: async (comment: { path: string; side: 'old' | 'new'; line: number; start_line?: number; body: string; head_sha: string; suggestion?: string }) => {
      return api.postCuratorJobComment(workspace.id, effectiveJobId, comment);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['curator-comments', workspace.id, effectiveJobId] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not post comment')),
  });

  const verdictMutation = useMutation({
    mutationFn: async (verdict: CuratorVerdictRequest) => api.postCuratorJobVerdict(workspace.id, effectiveJobId, verdict),
    onMutate: () => setBusyAction('verdict'),
    onSuccess: () => {
      toast.success('Verdict submitted');
      clearDraft(workspace.id, effectiveJobId);
      setDraftComments({});
      setVerdictDraft(null);
      setFileEdits({});
      setFileBlobShas({});
      void queryClient.invalidateQueries({ queryKey: ['curator-reviews', workspace.id, effectiveJobId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-comments', workspace.id, effectiveJobId] });
    },
    onError: (err) => {
      // Handle 409 stale
      if (err instanceof Error && err.message.includes('stale')) {
        toast.error('The branch has moved since you loaded this review. Please refresh and try again.');
      } else {
        toast.error(errorText(err, 'Could not submit verdict'));
      }
    },
    onSettled: () => setBusyAction(''),
  });

  const getFileMutation = useMutation({
    mutationFn: async (path: string) => api.getCuratorJobFile(workspace.id, effectiveJobId, { path, ref: reviewHeadSha }),
    onSuccess: (data) => {
      setEditingFilePath(data.path);
      setEditingFileContent(data.content);
      setEditingFileOriginal(data.content);
      setEditingFileBlobSha(data.blob_sha);
      setFileBlobShas((prev) => ({ ...prev, [data.path]: data.blob_sha }));
      setShowOwnDiff(false);
      setShowEditor(true);
      setEditorError('');
    },
    onError: (err) => {
      if (err instanceof Error && err.message.includes('409')) {
        // Handle stale blob conflict
        try {
          const parsed = JSON.parse(err.message);
          if (parsed.error === 'stale') {
            setStaleConflict({
              serverHeadSha: parsed.head_sha,
              serverBlobSha: parsed.blob_sha,
              path: editingFilePath,
              localContent: editingFileContent,
              serverContent: parsed.content || '',
            });
            return;
          }
        } catch {
          // ignore parse error
        }
      }
      setEditorError(errorText(err, 'Could not load file'));
      toast.error(errorText(err, 'Could not load file'));
    },
  });

  const postEditsMutation = useMutation({
    mutationFn: async (edits: CuratorEditsRequest) => api.postCuratorJobEdits(workspace.id, effectiveJobId, edits),
    onMutate: () => setBusyAction('commit'),
    onSuccess: () => {
      toast.success('Changes committed');
      setShowEditor(false);
      setEditingFilePath('');
      setEditingFileContent('');
      setEditingFileOriginal('');
      setEditingFileBlobSha('');
      setShowOwnDiff(false);
      setStaleConflict(null);
      // "Save as commit" commits every pending file at once, so all drafts
      // and captured blob shas are spent — clear them together.
      setFileEdits({});
      setFileBlobShas({});
      void queryClient.invalidateQueries({ queryKey: ['curator-diff', workspace.id, effectiveJobId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-reviews', workspace.id, effectiveJobId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-file-diff', workspace.id, effectiveJobId] });
    },
    onError: (err) => {
      if (err instanceof Error && err.message.includes('409')) {
        try {
          const parsed = JSON.parse(err.message);
          if (parsed.error === 'stale') {
            setStaleConflict({
              serverHeadSha: parsed.head_sha,
              serverBlobSha: parsed.blob_sha,
              path: editingFilePath,
              localContent: editingFileContent,
              serverContent: parsed.content || '',
            });
            return;
          }
        } catch {
          // ignore
        }
      }
      setEditorError(errorText(err, 'Could not commit changes'));
      toast.error(errorText(err, 'Could not commit changes'));
    },
    onSettled: () => setBusyAction(''),
  });

  async function saveTodo() {
    if (!effectiveJobId) return;
    setBusyAction('save');
    try {
      await api.writeWorkspaceFile(workspace.id, todoPath, displayedTodo);
      setTodoDraft(null);
      toast.success('TODO saved to workspace');
      void queryClient.invalidateQueries({ queryKey: ['curator-workspace-artifacts', workspace.id, effectiveJobId] });
    } catch (err) {
      toast.error(errorText(err, 'Could not save TODO'));
    } finally {
      setBusyAction('');
    }
  }

  async function sendTodoUpdateToOperator() {
    if (!effectiveJobId) return;
    setBusyAction('send');
    try {
      const session = await api.getCuratorOperatorSession();
      const sessionId = session.session?.id;
      if (!sessionId) throw new Error('No operator session available');
      const note = noteDraft.trim();
      const content = [
        `Workspace TODO update (workspace: ${workspace.id}, job: ${effectiveJobId})`,
        note ? `Comment: ${note}` : '',
        '',
        'Updated TODO.md:',
        displayedTodo || '(empty)',
      ].filter((line, idx, arr) => !(line === '' && arr[idx - 1] === '')).join('\n');
      await api.sendCuratorOperatorMessage(sessionId, { content, delivery: 'queue' });
      setNoteDraft('');
      toast.success('Update sent to Curator Operator session');
    } catch (err) {
      toast.error(errorText(err, 'Could not send update to operator session'));
    } finally {
      setBusyAction('');
    }
  }

  const runState = String(run.state || run.status || '');
  const runProvider = String(run.resolved_provider || run.provider || '');
  const runModel = String(run.resolved_model || run.model || '');

  const todoLines = useMemo(() => displayedTodo.split('\n'), [displayedTodo]);

  // Diff file selection from diff query (derived during render)
  // Diff file selection: pick the first changed file once the diff arrives (render-time sync)
  const derivedReviewFiles = diffQuery.data?.files || [];
  if (!selectedFilePath && derivedReviewFiles.length > 0) {
    setSelectedFilePath(derivedReviewFiles[0].path);
  }

  if (!devWorkspace) {
    return (
      <div className="rounded-2xl border border-white/10 bg-black/20 p-4">
        <div className="flex items-center gap-2 text-slate-200 font-bold">
          <Bot size={16} className="text-indigo-300" /> Curator runs
        </div>
        <p className="text-sm text-slate-500 mt-2">
          Curator workspace linking is available only for dev-privacy workspaces.
        </p>
      </div>
    );
  }

  if (nextcloudSynced) {
    return (
      <div className="rounded-2xl border border-white/10 bg-black/20 p-4">
        <div className="flex items-center gap-2 text-slate-200 font-bold">
          <Bot size={16} className="text-indigo-300" /> Curator runs
        </div>
        <p className="text-sm text-slate-500 mt-2">
          Nextcloud-synced workspaces cannot link Curator runs.
        </p>
      </div>
    );
  }

  const canReview = canLink && Boolean(effectiveJobId) && isAdmin;

  return (
    <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-slate-200 font-bold">
            <Bot size={16} className="text-indigo-300" /> Curator runs
          </div>
          <p className="text-xs text-slate-500 mt-1">Linked Curator jobs, synced artifacts, TODO flow-back, and code review.</p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/curator" className="inline-flex items-center gap-1 text-xs text-indigo-300 hover:text-indigo-200">
            Operator <ExternalLink size={12} />
          </Link>
          <button
            type="button"
            onClick={() => { void linksQuery.refetch(); if (effectiveJobId) void artifactsQuery.refetch(); }}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-xs text-slate-200"
          >
            <RefreshCw size={13} /> Refresh
          </button>
        </div>
      </div>

      {canManage ? (
        <div className="flex flex-col md:flex-row gap-2">
          <input
            value={jobIdInput}
            onChange={(e) => setJobIdInput(e.target.value)}
            placeholder="Curator job ID to link"
            aria-label="Curator job ID to link"
            className="flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-sm text-white placeholder:text-slate-600"
          />
          <button
            type="button"
            disabled={linkMutation.isPending || !jobIdInput.trim()}
            onClick={() => linkMutation.mutate()}
            className="inline-flex items-center justify-center gap-2 px-3 py-2 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 text-sm font-bold disabled:opacity-50"
          >
            {linkMutation.isPending ? <Loader2 size={14} className="animate-spin" /> : <Link2 size={14} />} Link job
          </button>
          <button
            type="button"
            disabled={syncMutation.isPending}
            onClick={() => syncMutation.mutate(effectiveJobId || undefined)}
            className="inline-flex items-center justify-center gap-2 px-3 py-2 rounded-xl bg-white/5 border border-white/10 text-slate-200 text-sm font-bold disabled:opacity-50"
          >
            {syncMutation.isPending ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} Sync
          </button>
        </div>
      ) : (
        <p className="text-xs text-slate-500">
          {isAdmin ? 'This workspace is not dev-privacy, so Curator linking controls are disabled.' : 'Read-only view. Admin access is required for link/sync controls and operator flow-back.'}
        </p>
      )}

      {/* Tab Navigation: the review view is an extra tab; without review
          access (or before a run is selected) the panel looks as before. */}
      {canReview && (
        <div className="flex border-b border-white/10">
          <button
            type="button"
            onClick={() => setActiveTab('runs')}
            className={`px-4 py-2 pointer-coarse:min-h-11 text-sm font-medium border-b-2 transition-colors ${
              activeTab === 'runs'
                ? 'border-indigo-500 text-indigo-300'
                : 'border-transparent text-slate-500 hover:text-slate-300'
            }`}
          >
            Linked runs
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('review')}
            className={`px-4 py-2 pointer-coarse:min-h-11 text-sm font-medium border-b-2 transition-colors ${
              activeTab === 'review'
                ? 'border-emerald-500 text-emerald-300'
                : 'border-transparent text-slate-500 hover:text-slate-300'
            }`}
          >
            <GitCompare size={14} className="inline mr-1" /> Review
          </button>
        </div>
      )}

      {activeTab === 'runs' && (
        <div className="space-y-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Linked runs</p>
          {linksQuery.isLoading ? (
            <div className="text-sm text-slate-400 flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> Loading links...</div>
          ) : links.length === 0 ? (
            <p className="text-sm text-slate-500">No linked Curator runs.</p>
          ) : (
            <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
              {links.map((link) => {
                const active = link.job_id === effectiveJobId;
                return (
                  <div key={link.job_id} className={`rounded-xl border px-3 py-3 ${active ? 'bg-indigo-600/10 border-indigo-500/30' : 'bg-black/20 border-white/10'}`}>
                    <button type="button" onClick={() => { setSelectedJobId(link.job_id); setTodoDraft(null); }} className="w-full text-left">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-sm font-bold text-white break-all">{link.job_id}</p>
                        {link.last_sync_status ? <span className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase tracking-widest border ${statusTone(String(link.last_sync_status))}`}>{String(link.last_sync_status)}</span> : null}
                      </div>
                      <div className="mt-2 text-[10px] text-slate-400 space-y-1">
                        {link.last_synced_at ? <p>synced: {String(link.last_synced_at)}</p> : <p>not synced yet</p>}
                        {link.last_sync_detail ? <p className="break-words">{String(link.last_sync_detail)}</p> : null}
                      </div>
                    </button>
                    {canManage ? (
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button type="button" onClick={() => syncMutation.mutate(link.job_id)} className="text-xs px-2 py-1.5 rounded-lg bg-white/5 border border-white/10 text-slate-200">Sync</button>
                        <button type="button" onClick={() => unlinkMutation.mutate(link.job_id)} className="inline-flex items-center gap-1 text-xs px-2 py-1.5 rounded-lg bg-red-500/10 border border-red-500/20 text-red-200">
                          <Unlink size={12} /> Unlink
                        </button>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {activeTab === 'runs' && (
        <div className="space-y-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Run details</p>
          {!effectiveJobId ? (
            <p className="text-sm text-slate-500">Select a linked run to view artifacts.</p>
          ) : artifactsQuery.isLoading ? (
            <div className="text-sm text-slate-400 flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> Loading artifacts...</div>
          ) : artifactsQuery.isError ? (
            <p className="text-sm text-red-300">{errorText(artifactsQuery.error, 'Could not load artifacts')}</p>
          ) : (
            <div className="space-y-3">
              <div className="rounded-xl border border-white/10 bg-black/20 p-3 text-sm">
                <div className="flex flex-wrap gap-2">
                  {runState ? <span className={`px-2 py-1 rounded-full text-[10px] font-black uppercase tracking-widest border ${statusTone(runState)}`}>{runState}</span> : null}
                  {runProvider ? <span className="px-2 py-1 rounded-full text-[10px] text-slate-300 bg-white/5 border border-white/10">provider: {runProvider}</span> : null}
                  {runModel ? <span className="px-2 py-1 rounded-full text-[10px] text-slate-300 bg-white/5 border border-white/10">model: {runModel}</span> : null}
                </div>
                <div className="mt-3 grid gap-2 sm:grid-cols-2 text-xs text-slate-300">
                  {['job_id', 'workspace_id', 'branch', 'commit_sha', 'review_verdict', 'review_status'].map((key) => {
                    const value = run[key];
                    if (value === undefined || value === null || value === '') return null;
                    return <div key={key}><span className="text-slate-500">{key}:</span> <span className="break-all">{String(value)}</span></div>;
                  })}
                </div>
              </div>

              <details className="rounded-xl border border-white/10 bg-black/20 p-3">
                <summary className="cursor-pointer text-sm font-bold text-slate-200">run.json</summary>
                <pre className="mt-3 text-xs text-slate-300 whitespace-pre-wrap break-words max-h-64 overflow-auto">{JSON.stringify(run, null, 2)}</pre>
              </details>

              <details className="rounded-xl border border-white/10 bg-black/20 p-3" open>
                <summary className="cursor-pointer text-sm font-bold text-slate-200">TODO.md</summary>
                <div className="mt-3 space-y-3">
                  <div className="space-y-1">
                    {todoLines.length === 0 || (todoLines.length === 1 && todoLines[0] === '') ? (
                      <p className="text-sm text-slate-500">No TODO content.</p>
                    ) : todoLines.map((line, idx) => (
                      isCheckboxLine(line) ? (
                        <label key={idx} className="flex items-start gap-2 text-sm text-slate-200">
                          <input
                            type="checkbox"
                            checked={/\[[xX]\]/.test(line)}
                            disabled={!isAdmin}
                            onChange={() => setTodoDraft(toggleCheckboxAtLine(displayedTodo, idx))}
                            className="mt-1"
                          />
                          <span className="whitespace-pre-wrap break-words">{line.replace(/^(\s*[-*]\s*)\[[ xX]\](\s*)/, '')}</span>
                        </label>
                      ) : (
                        <div key={idx} className="text-xs text-slate-400 whitespace-pre-wrap break-words">{line || '\u00A0'}</div>
                      )
                    ))}
                  </div>

                  {isAdmin ? (
                  <div>
                    <label htmlFor="workspace-curator-todo-notes" className="block text-[10px] font-black uppercase tracking-widest text-slate-500 mb-2">TODO notes / edits</label>
                    <textarea
                      id="workspace-curator-todo-notes"
                      value={displayedTodo}
                      onChange={(e) => setTodoDraft(e.target.value)}
                      rows={10}
                      placeholder="TODO.md content"
                      aria-label="TODO.md content"
                      className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-xs text-slate-200 font-mono"
                    />
                  </div>
                  ) : null}

                  {isAdmin ? (
                  <div>
                    <label htmlFor="workspace-curator-operator-note" className="block text-[10px] font-black uppercase tracking-widest text-slate-500 mb-2">Comment to send to operator</label>
                    <textarea
                      id="workspace-curator-operator-note"
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      rows={3}
                      placeholder="What changed, what needs review, or what the operator should know"
                      aria-label="Comment to send to operator"
                      className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-sm text-slate-200 placeholder:text-slate-600"
                    />
                  </div>
                  ) : null}

                  {isAdmin ? (
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busyAction === 'save' || !effectiveJobId}
                      onClick={() => void saveTodo()}
                      className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 text-sm font-bold disabled:opacity-50"
                    >
                      {busyAction === 'save' ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} Save TODO
                    </button>
                    <button
                      type="button"
                      disabled={busyAction === 'send' || !effectiveJobId}
                      onClick={() => void sendTodoUpdateToOperator()}
                      className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-emerald-600/20 border border-emerald-500/30 text-emerald-200 text-sm font-bold disabled:opacity-50"
                    >
                      {busyAction === 'send' ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />} Send update to operator
                    </button>
                  </div>
                  ) : null}
                  <p className="text-[11px] text-slate-500">
                    Saving updates the workspace artifact file. Sending update posts a comment/message to the Curator Operator session and does not mutate Curator execution state directly.
                  </p>
                </div>
              </details>

              <details className="rounded-xl border border-white/10 bg-black/20 p-3">
                <summary className="cursor-pointer text-sm font-bold text-slate-200">progress.md</summary>
                <pre className="mt-3 text-xs text-slate-300 whitespace-pre-wrap break-words max-h-64 overflow-auto">{progressContent || '(no progress artifact)'}</pre>
              </details>
            </div>
          )}
        </div>
      )}

      {activeTab === 'review' && canReview && (
        <ReviewView
          jobId={effectiveJobId}
          selectedFilePath={selectedFilePath}
          setSelectedFilePath={setSelectedFilePath}
          diffViewMode={diffViewMode}
          setDiffViewMode={setDiffViewMode}
          fileDiff={fileDiffQuery.data}
          fileDiffLoading={fileDiffQuery.isLoading}
          fileDiffError={fileDiffQuery.isError ? fileDiffQuery.error : null}
          comments={mergedComments}
          draftComments={draftComments}
          setDraftComments={setDraftComments}
          verdictDraft={verdictDraft}
          setVerdictDraft={setVerdictDraft}
          fileEdits={fileEdits}
          setFileEdits={setFileEdits}
          showDisapproveModal={showDisapproveModal}
          setShowDisapproveModal={setShowDisapproveModal}
          disapproveReason={disapproveReason}
          setDisapproveReason={setDisapproveReason}
          showEditor={showEditor}
          setShowEditor={setShowEditor}
          editingFilePath={editingFilePath}
          editingFileContent={editingFileContent}
          setEditingFileContent={setEditingFileContent}
          editingFileBlobSha={editingFileBlobSha}
          editorError={editorError}
          setEditorError={setEditorError}
          staleConflict={staleConflict}
          setStaleConflict={setStaleConflict}
          getFileMutation={getFileMutation}
          postEditsMutation={postEditsMutation}
          postCommentMutation={postCommentMutation}
          verdictMutation={verdictMutation}
          diffQuery={diffQuery}
          reviewsQuery={reviewsQuery}
          busyAction={busyAction}
        />
      )}

      {activeTab === 'review' && !canReview && (
        <div className="text-center py-8 text-slate-500">
          <GitCompare size={32} className="mx-auto text-slate-600 mb-3" />
          <p className="text-sm">Select a linked run and ensure you have admin access to use the review features.</p>
        </div>
      )}
    </div>
  );
}

// Review View Component
function ReviewView({
  jobId,
  selectedFilePath,
  setSelectedFilePath,
  diffViewMode,
  setDiffViewMode,
  fileDiff,
  fileDiffLoading,
  fileDiffError,
  comments: mergedComments,
  draftComments,
  setDraftComments,
  verdictDraft,
  setVerdictDraft,
  fileEdits,
  setFileEdits,
  showDisapproveModal,
  setShowDisapproveModal,
  disapproveReason,
  setDisapproveReason,
  showEditor,
  setShowEditor,
  editingFilePath,
  editingFileContent,
  setEditingFileContent,
  editingFileBlobSha,
  editorError,
  setEditorError,
  staleConflict,
  setStaleConflict,
  getFileMutation,
  postEditsMutation,
  postCommentMutation,
  verdictMutation,
  diffQuery,
  reviewsQuery,
  busyAction,
}: {
  jobId: string;
  selectedFilePath: string;
  setSelectedFilePath: (path: string) => void;
  diffViewMode: 'unified' | 'side-by-side';
  setDiffViewMode: (mode: 'unified' | 'side-by-side') => void;
  fileDiff: CuratorFileDiff | undefined;
  fileDiffLoading: boolean;
  fileDiffError: Error | null;
  comments: Record<string, CuratorComment[]>;
  draftComments: Record<string, CuratorComment>;
  setDraftComments: React.Dispatch<React.SetStateAction<Record<string, CuratorComment>>>;
  verdictDraft: CuratorVerdictRequest | null;
  setVerdictDraft: React.Dispatch<React.SetStateAction<CuratorVerdictRequest | null>>;
  fileEdits: Record<string, string>;
  setFileEdits: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  showDisapproveModal: boolean;
  setShowDisapproveModal: React.Dispatch<React.SetStateAction<boolean>>;
  disapproveReason: string;
  setDisapproveReason: React.Dispatch<React.SetStateAction<string>>;
  showEditor: boolean;
  setShowEditor: React.Dispatch<React.SetStateAction<boolean>>;
  editingFilePath: string;
  editingFileContent: string;
  setEditingFileContent: React.Dispatch<React.SetStateAction<string>>;
  editingFileBlobSha: string;
  editorError: string;
  setEditorError: React.Dispatch<React.SetStateAction<string>>;
  staleConflict: {
    serverHeadSha: string;
    serverBlobSha?: string;
    path: string;
    localContent: string;
    serverContent: string;
  } | null;
  setStaleConflict: React.Dispatch<React.SetStateAction<{
    serverHeadSha: string;
    serverBlobSha?: string;
    path: string;
    localContent: string;
    serverContent: string;
  } | null>>;
  getFileMutation: UseMutationResult<CuratorFileContentResponse, Error, string, unknown>;
  postEditsMutation: UseMutationResult<
    CuratorPostEditsResponse,
    Error,
    CuratorPostEditsRequest,
    unknown
  >;
  postCommentMutation: UseMutationResult<
    CuratorPostCommentResponse,
    Error,
    {
      path: string;
      side: 'old' | 'new';
      line: number;
      start_line?: number;
      body: string;
      head_sha: string;
    },
    unknown
  >;
  verdictMutation: UseMutationResult<
    CuratorPostVerdictResponse,
    Error,
    CuratorPostVerdictRequest,
    unknown
  >;
  diffQuery: UseQueryResult<CuratorDiffResponse>;
  reviewsQuery: UseQueryResult<CuratorReviewsResponse>;
  busyAction: string;
}) {
  const fileListRef = useRef<HTMLDivElement>(null);
  const [showFileList, setShowFileList] = useState(true);
  // Head SHA of the review as loaded; a verdict must name exactly this commit.
  const headSha = diffQuery.data?.head_sha || reviewsQuery.data?.reviews[0]?.head_sha || '';
  // Changed files come straight from the diff query
  const reviewFiles: CuratorDiffResponse['files'] = diffQuery.data?.files ?? [];
  const selectedFile = selectedFilePath && reviewFiles.some(f => f.path === selectedFilePath)
    ? selectedFilePath
    : (reviewFiles[0]?.path ?? '');

  const currentFile = reviewFiles.find(f => f.path === selectedFile);
  const fileComments = mergedComments[selectedFile] || [];
  const fileDraftComments = Object.values(draftComments).filter(c => c.path === selectedFile);

  // "Suggest a change" prefills the draft comment with the chosen lines so
  // the reviewer can edit the replacement text before publishing it.
  const handleSuggestChange = useCallback((path: string, side: 'old' | 'new', line: number, startLine: number) => {
    const fileDiffData = fileDiff;
    const lo = Math.min(startLine, line);
    const hi = Math.max(startLine, line);
    const collected: string[] = [];
    for (const hunk of fileDiffData?.hunks ?? []) {
      for (const hunkLine of hunk.lines) {
        const num = side === 'old' ? hunkLine.old : hunkLine.new;
        if (num === null || num === undefined) continue;
        if (num >= lo && num <= hi) collected.push(hunkLine.text);
      }
    }
    if (collected.length === 0) {
      toast.error('Could not prefill that line from the diff.');
      return;
    }
    const prefill = collected.join('\n');
    const key = `${path}:${side}:${line}:${startLine}`;
    setDraftComments(prev => ({
      ...prev,
      [key]: {
        id: `draft-${Date.now()}`,
        path,
        side,
        line,
        start_line: startLine,
        body: prefill,
        author: 'me',
        author_kind: 'person',
        severity: null,
        head_sha: headSha,
        outdated: false,
        resolved: false,
        created_at: new Date().toISOString(),
        draft: true,
        suggestion: prefill,
      },
    }));
  }, [fileDiff, headSha, setDraftComments]);

  // Submit verdict
  const handleSubmitVerdict = useCallback((verdict: 'approve' | 'send_back' | 'disapprove' | 'comment') => {
    const bodyParts: string[] = [];
    const unresolvedComments = Object.values(draftComments).filter(c => !c.resolved);
    
    if (verdict === 'disapprove') {
      if (!disapproveReason.trim()) {
        setShowDisapproveModal(true);
        return;
      }
      bodyParts.push(`Reason: ${disapproveReason.trim()}`);
    }

    if (unresolvedComments.length > 0) {
      bodyParts.push('\nUnresolved comments:');
      for (const c of unresolvedComments) {
        const loc = c.path ? `${c.path}:${c.side === 'new' ? c.line : c.line} (${c.side})` : 'General';
        bodyParts.push(`- ${loc}: ${c.body}`);
        if (c.suggestion) {
          bodyParts.push(`  Suggestion: ${c.suggestion}`);
        }
      }
    }

    if (verdictDraft?.body) {
      bodyParts.push(verdictDraft.body);
    }

    const verdictRequest: CuratorVerdictRequest = {
      verdict,
      body: bodyParts.join('\n').trim(),
      head_sha: headSha,
      author: 'me',
      idempotency_key: `${jobId}-${verdict}-${Date.now()}`,
    };

    setVerdictDraft(verdictRequest);
    verdictMutation.mutate(verdictRequest);
    setShowDisapproveModal(false);
  }, [draftComments, disapproveReason, verdictDraft, headSha, jobId, verdictMutation, setShowDisapproveModal, setVerdictDraft]);

  // Save comments only (publish drafts). Drafts are always line-anchored, so a
  // draft with no line number is malformed and is skipped rather than posted.
  const handleSaveComments = useCallback(() => {
    let posted = 0;
    let skipped = 0;
    for (const draft of Object.values(draftComments)) {
      if (!draft.draft) continue;
      if (draft.line === null || draft.line === undefined) {
        skipped += 1;
        continue;
      }
      postCommentMutation.mutate({
        path: draft.path,
        side: draft.side,
        line: draft.line,
        start_line: draft.start_line ?? undefined,
        body: draft.body,
        head_sha: headSha,
        // A suggestion travels as its own field so the brief can show the
        // exact replacement for the commented lines.
        ...(draft.suggestion !== undefined ? { suggestion: draft.suggestion } : {}),
      });
      posted += 1;
    }
    if (skipped > 0) {
      toast.error(`${skipped} draft(s) skipped: no line number`);
    }
    if (posted > 0) toast.success(posted === 1 ? 'Comment saved' : `${posted} comments saved`);
  }, [draftComments, headSha, postCommentMutation]);

  // Open file in editor
  const handleOpenInEditor = useCallback((path: string) => {
    getFileMutation.mutate(path);
  }, [getFileMutation]);

  // "Change code myself" is one of the four choices: it opens the selected
  // file in the in-place editor. Without a selected file there is nothing to
  // edit yet, so say so instead of opening an empty editor.
  const handleStartChangeCode = useCallback(() => {
    if (!selectedFilePath) {
      toast.error('Select a changed file first, then choose Change code myself.');
      return;
    }
    getFileMutation.mutate(selectedFilePath);
  }, [selectedFilePath, getFileMutation]);

  // Commit edits — one commit for every pending file, or nothing at all.
  // Each file needs the blob sha captured when it was opened; without it the
  // server cannot tell whether the file moved, so ask to reopen instead of
  // guessing.
  const handleCommitEdits = useCallback(() => {
    const entries = Object.entries(fileEdits);
    if (entries.length === 0) return;
    const missing = entries.filter(([path]) => !fileBlobShas[path]).map(([path]) => path);
    if (missing.length > 0) {
      toast.error(`Reopen ${missing.join(', ')} to refresh its version before saving.`);
      return;
    }
    const files = entries.map(([path, content]) => ({
      path,
      content,
      blob_sha: fileBlobShas[path],
      new_path: undefined,
    }));
    postEditsMutation.mutate({
      files,
      message: `Manual edit: ${files.map(f => f.path).join(', ')}`,
      head_sha: headSha,
      author: 'me',
      idempotency_key: `${jobId}-edit-${Date.now()}`,
    });
  }, [fileEdits, fileBlobShas, headSha, jobId, postEditsMutation]);

  // Resolve stale conflict - use server version: the local edit is dropped,
  // so the file is no longer pending.
  const handleUseServerVersion = useCallback(() => {
    if (!staleConflict) return;
    const { path, serverContent, serverBlobSha } = staleConflict;
    setEditingFileContent(serverContent);
    setEditingFileOriginal(serverContent);
    if (serverBlobSha) {
      setEditingFileBlobSha(serverBlobSha);
      setFileBlobShas((prev) => ({ ...prev, [path]: serverBlobSha }));
    } else {
      setEditingFileBlobSha('');
      setFileBlobShas((prev) => {
        const next = { ...prev };
        delete next[path];
        return next;
      });
    }
    setFileEdits((prev) => {
      const next = { ...prev };
      delete next[path];
      return next;
    });
    setEditorError('');
    setStaleConflict(null);
    // Refresh the review head so the next save commits against the current tip.
    void reviewsQuery.refetch();
  }, [staleConflict, reviewsQuery, setEditingFileContent, setEditingFileOriginal, setFileBlobShas, setFileEdits, setEditorError, setStaleConflict]);

  // Resolve stale conflict - keep local version: the local text stays in the
  // editor, but version anchors move to the server's current values so the
  // next save retries against the current branch (the local version wins).
  const handleKeepLocalVersion = useCallback(() => {
    if (!staleConflict) return;
    const { path, serverBlobSha } = staleConflict;
    if (serverBlobSha) {
      setEditingFileBlobSha(serverBlobSha);
      setFileBlobShas((prev) => ({ ...prev, [path]: serverBlobSha }));
    }
    setEditorError('');
    setStaleConflict(null);
    void reviewsQuery.refetch();
  }, [staleConflict, reviewsQuery, setEditingFileBlobSha, setFileBlobShas, setEditorError, setStaleConflict]);

  // Rows for the "your changes" preview the reviewer sees before saving.
  const ownDiffRows = useMemo(
    () => computeLineDiff(editingFileOriginal, editingFileContent),
    [editingFileOriginal, editingFileContent],
  );

  if (fileDiffLoading && !fileDiff) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 size={32} className="animate-spin text-indigo-400" />
        <span className="ml-3 text-slate-400">Loading diff...</span>
      </div>
    );
  }

  if (fileDiffError) {
    return (
      <div className="text-center py-8 text-red-300">
        <XCircle size={32} className="mx-auto mb-3" />
        <p className="text-sm">Failed to load file diff</p>
        <p className="text-xs text-slate-500 mt-1">{errorText(fileDiffError)}</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-[calc(100vh-300px)] min-h-[500px] max-h-[calc(100vh-200px)] overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-black/20 border-b border-white/10">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            {reviewFiles.map((f) => (
              <button
                key={f.path}
                type="button"
                onClick={() => setSelectedFilePath(f.path)}
                className={`px-2 py-1 text-xs rounded transition-colors truncate max-w-[150px] ${
                  f.path === selectedFile
                    ? 'bg-indigo-600/20 border border-indigo-500/30 text-indigo-200'
                    : 'bg-white/5 border border-white/10 text-slate-400 hover:text-slate-200'
                } ${f.status === 'added' ? 'border-emerald-500/30' : f.status === 'deleted' ? 'border-rose-500/30' : ''}`}
                title={f.path}
              >
                {f.status === 'added' && <span className="text-emerald-400 mr-1">+</span>}
                {f.status === 'deleted' && <span className="text-rose-400 mr-1">-</span>}
                {f.path.split('/').pop()}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1 border border-white/10 rounded-lg bg-white/5 p-1">
            <button
              type="button"
              onClick={() => setDiffViewMode('unified')}
              className={`px-3 py-1.5 text-xs rounded transition-colors ${
                diffViewMode === 'unified'
                  ? 'bg-indigo-600/20 text-indigo-200'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Unified
            </button>
            <button
              type="button"
              onClick={() => setDiffViewMode('side-by-side')}
              className={`px-3 py-1.5 text-xs rounded transition-colors ${
                diffViewMode === 'side-by-side'
                  ? 'bg-indigo-600/20 text-indigo-200'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Side-by-side
            </button>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowFileList(!showFileList)}
            className="px-3 py-1.5 text-xs bg-white/5 border border-white/10 rounded-lg text-slate-300 hover:bg-white/10"
          >
            {showFileList ? <Minimize2 size={12} /> : <FileText size={12} />} File list
          </button>
          <button
            type="button"
            onClick={() => handleOpenInEditor(selectedFile)}
            disabled={!currentFile || currentFile.status === 'deleted' || getFileMutation.isPending}
            className="inline-flex items-center gap-1 px-3 py-1.5 text-xs bg-sky-600/20 border border-sky-500/30 text-sky-300 rounded-lg hover:bg-sky-600/30 disabled:opacity-50"
          >
            <Code size={12} /> Edit file
          </button>
        </div>
      </div>

      {/* Main content area */}
      <div className="flex-1 flex overflow-hidden">
        {/* File list sidebar */}
        {showFileList && (
          <div
            ref={fileListRef}
            className="w-64 md:w-72 lg:w-80 border-r border-white/10 bg-black/30 overflow-y-auto flex-shrink-0 hidden md:block"
          >
            <div className="p-3 border-b border-white/10">
              <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Changed files</p>
              <p className="text-xs text-slate-500 mt-1">{reviewFiles.length} file(s) changed</p>
            </div>
            <div className="p-2 space-y-1">
              {reviewFiles.map((f) => (
                <button
                  key={f.path}
                  type="button"
                  onClick={() => setSelectedFilePath(f.path)}
                  className={`w-full text-left px-3 py-2 text-xs rounded-lg transition-colors truncate ${
                    f.path === selectedFile
                      ? 'bg-indigo-600/20 border border-indigo-500/30 text-indigo-200'
                      : 'bg-white/5 border border-white/10 text-slate-400 hover:text-slate-200 hover:bg-white/10'
                  }`}
                  title={f.path}
                >
                  <div className="flex items-center gap-2">
                    <span className={`font-mono truncate ${f.status === 'added' ? 'text-emerald-400' : f.status === 'deleted' ? 'text-rose-400' : 'text-white'}`}>
                      {f.status === 'added' ? '+' : f.status === 'deleted' ? '-' : '~'} {f.path.split('/').pop()}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 mt-1 text-[10px] text-slate-500">
                    {f.additions > 0 && <span className="text-emerald-400">+{f.additions}</span>}
                    {f.deletions > 0 && <span className="text-rose-400">-{f.deletions}</span>}
                    {f.status === 'binary' && <span className="text-amber-400">binary</span>}
                    {f.generated && <span className="text-slate-500">generated</span>}
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Diff view */}
        <div className="flex-1 min-w-0 overflow-auto">
          {fileDiff && currentFile ? (
            <>
              {/* File header */}
              <div className="p-3 border-b border-white/10 bg-black/20 flex flex-wrap items-center gap-3">
                <div className="flex items-center gap-2">
                  <FileText size={16} className="text-slate-400" />
                  <span className="font-mono text-sm text-white">{currentFile.path}</span>
                  {currentFile.status === 'added' && <span className="px-1.5 py-0.5 text-[10px] font-black uppercase tracking-widest bg-emerald-500/20 text-emerald-400 rounded border border-emerald-500/30">Added</span>}
                  {currentFile.status === 'deleted' && <span className="px-1.5 py-0.5 text-[10px] font-black uppercase tracking-widest bg-rose-500/20 text-rose-400 rounded border border-rose-500/30">Deleted</span>}
                  {currentFile.status === 'renamed' && <span className="px-1.5 py-0.5 text-[10px] font-black uppercase tracking-widest bg-amber-500/20 text-amber-400 rounded border border-amber-500/30">Renamed</span>}
                  {currentFile.status === 'modified' && <span className="px-1.5 py-0.5 text-[10px] font-black uppercase tracking-widest bg-sky-500/20 text-sky-400 rounded border border-sky-500/30">Modified</span>}
                </div>
                <div className="flex items-center gap-2 text-xs text-slate-400">
                  {currentFile.additions > 0 && <span className="text-emerald-400">+{currentFile.additions}</span>}
                  {currentFile.deletions > 0 && <span className="text-rose-400">-{currentFile.deletions}</span>}
                </div>
              </div>

              {/* Diff content */}
              <div className="p-3 font-mono text-xs">
                {diffViewMode === 'unified' ? (
                  <UnifiedDiff
                    hunks={fileDiff.hunks}
                    comments={fileComments}
                    draftComments={fileDraftComments}
                    onAddComment={(side, line, startLine) => {
                      const key = `${selectedFile}:${side}:${line}:${startLine}`;
                      setDraftComments(prev => ({
                        ...prev,
                        [key]: {
                          id: `draft-${Date.now()}`,
                          path: selectedFile,
                          side,
                          line,
                          start_line: startLine,
                          body: '',
                          author: 'me',
                          author_kind: 'person',
                          severity: null,
                          head_sha: headSha,
                          outdated: false,
                          resolved: false,
                          created_at: new Date().toISOString(),
                          draft: true,
                        },
                      }));
                    }}
                    onSuggestChange={handleSuggestChange}
                  />
                ) : (
                  <SideBySideDiff
                    hunks={fileDiff.hunks}
                    comments={fileComments}
                    draftComments={fileDraftComments}
                    onAddComment={(side, line, startLine) => {
                      const key = `${selectedFile}:${side}:${line}:${startLine}`;
                      setDraftComments(prev => ({
                        ...prev,
                        [key]: {
                          id: `draft-${Date.now()}`,
                          path: selectedFile,
                          side,
                          line,
                          start_line: startLine,
                          body: '',
                          author: 'me',
                          author_kind: 'person',
                          severity: null,
                          head_sha: headSha,
                          outdated: false,
                          resolved: false,
                          created_at: new Date().toISOString(),
                          draft: true,
                        },
                      }));
                    }}
                    onSuggestChange={handleSuggestChange}
                  />
                )}
              </div>
            </>
          ) : currentFile?.status === 'deleted' ? (
            <div className="p-8 text-center text-slate-500">
              <FileText size={32} className="mx-auto text-slate-600 mb-3" />
              <p>This file was deleted</p>
              <p className="text-xs mt-1">No diff available for deleted files</p>
            </div>
          ) : currentFile?.status === 'binary' ? (
            <div className="p-8 text-center text-slate-500">
              <FileText size={32} className="mx-auto text-slate-600 mb-3" />
              <p>Binary file</p>
              <p className="text-xs mt-1">No diff available for binary files</p>
            </div>
          ) : (
            <div className="p-8 text-center text-slate-500">
              <GitCompare size={32} className="mx-auto text-slate-600 mb-3" />
              <p>Select a file to view the diff</p>
            </div>
          )}
        </div>
      </div>

      {/* Verdict bar - fixed at bottom */}
      <div className="border-t border-white/10 bg-black/30 p-3 sticky bottom-0 z-10">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {/* Save comments link */}
            <button
              type="button"
              onClick={handleSaveComments}
              className="text-xs text-sky-400 hover:text-sky-300 underline decoration-dotted"
            >
              Save comments
            </button>
            {Object.keys(draftComments).length > 0 && (
              <span className="px-2 py-0.5 text-[10px] font-black uppercase tracking-widest bg-sky-500/20 text-sky-400 rounded border border-sky-500/30">
                {Object.values(draftComments).filter(c => c.draft).length} draft(s)
              </span>
            )}
          </div>
          {/* Exactly four clearly named choices (plus the "Save comments"
              link above, which is not a fifth choice). They wrap on phones
              so all four stay reachable without sideways scrolling. */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleSubmitVerdict('approve')}
              disabled={verdictMutation.isPending || busyAction === 'verdict'}
              className="inline-flex items-center gap-1.5 px-3 py-2 pointer-coarse:min-h-11 rounded-xl bg-emerald-600/20 border border-emerald-500/30 text-emerald-200 text-sm font-bold disabled:opacity-50"
            >
              <CheckCheck size={14} /> Approve
            </button>
            <button
              type="button"
              onClick={handleStartChangeCode}
              disabled={verdictMutation.isPending || busyAction === 'verdict'}
              className="inline-flex items-center gap-1.5 px-3 py-2 pointer-coarse:min-h-11 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 text-sm font-bold disabled:opacity-50"
            >
              <Pencil size={14} /> Change code myself
            </button>
            <button
              type="button"
              onClick={() => handleSubmitVerdict('send_back')}
              disabled={verdictMutation.isPending || busyAction === 'verdict'}
              className="inline-flex items-center gap-1.5 px-3 py-2 pointer-coarse:min-h-11 rounded-xl bg-amber-600/20 border border-amber-500/30 text-amber-200 text-sm font-bold disabled:opacity-50"
            >
              <RotateCcw size={14} /> Send back to AI
            </button>
            <button
              type="button"
              onClick={() => handleSubmitVerdict('disapprove')}
              disabled={verdictMutation.isPending || busyAction === 'verdict'}
              className="inline-flex items-center gap-1.5 px-3 py-2 pointer-coarse:min-h-11 rounded-xl bg-rose-600/20 border border-rose-500/30 text-rose-200 text-sm font-bold disabled:opacity-50"
            >
              <XCircle size={14} /> Disapprove
            </button>
          </div>
        </div>
        {busyAction === 'verdict' && (
          <div className="mt-2 flex items-center gap-2 text-xs text-slate-400">
            <Loader2 size={12} className="animate-spin" /> Submitting verdict...
          </div>
        )}
      </div>

      {/* Disapprove reason modal — the repo Modal component: bottom sheet on
          phones, centred dialog from sm up, Escape/focus-trap/scroll-lock free. */}
      <Modal
        isOpen={showDisapproveModal}
        onClose={() => setShowDisapproveModal(false)}
        title="Disapprove this review"
        size="md"
      >
        <p className="text-sm text-slate-400 mb-4">Please provide a reason for disapproving. This will close the job and it will not be continued automatically.</p>
        <textarea
          value={disapproveReason}
          onChange={(e) => setDisapproveReason(e.target.value)}
          rows={4}
          placeholder="Reason for disapproval..."
          aria-label="Reason for disapproval"
          className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-sm text-slate-200 placeholder:text-slate-600 mb-4"
        />
        <div className="flex gap-2 justify-end">
          <button
            type="button"
            onClick={() => setShowDisapproveModal(false)}
            className="px-4 py-2 rounded-xl bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 pointer-coarse:min-h-11"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => handleSubmitVerdict('disapprove')}
            disabled={!disapproveReason.trim() || verdictMutation.isPending}
            className="px-4 py-2 rounded-xl bg-rose-600/20 border border-rose-500/30 text-rose-200 font-bold disabled:opacity-50 pointer-coarse:min-h-11"
          >
            Disapprove
          </button>
        </div>
      </Modal>

      {/* Editor modal */}
      {showEditor && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={`Editing ${editingFilePath}`}>
          <div className="w-full max-w-4xl max-h-[90vh] bg-[#0d1222] border border-white/10 rounded-2xl overflow-hidden flex flex-col">
            <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-white/10">
              <div className="min-w-0 flex items-center gap-2">
                <Code size={16} className="text-slate-400" />
                <div className="truncate font-mono text-sm text-white">{editingFilePath}</div>
                {staleConflict && (
                  <span className="px-2 py-0.5 text-[10px] font-black uppercase tracking-widest bg-amber-500/20 text-amber-400 rounded border border-amber-500/30">
                    Conflict detected
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowOwnDiff((v) => !v)}
                  aria-pressed={showOwnDiff}
                  className={`inline-flex items-center gap-1 px-3 py-1.5 text-xs rounded-lg border pointer-coarse:min-h-11 ${
                    showOwnDiff
                      ? 'bg-emerald-600/20 border-emerald-500/30 text-emerald-200'
                      : 'bg-white/5 border-white/10 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  <GitCompare size={12} /> Your changes
                </button>
                <button
                  type="button"
                  onClick={() => { setShowEditor(false); setStaleConflict(null); }}
                  className="p-2 rounded-lg hover:bg-white/10 text-slate-400 pointer-coarse:min-h-11"
                  aria-label="Close editor"
                >
                  <X size={16} />
                </button>
              </div>
            </div>

            {/* Stale conflict banner */}
            {staleConflict && (
              <div className="border-b border-amber-500/30 bg-amber-500/10 p-3">
                <div className="flex items-center gap-2 text-sm text-amber-300 mb-2">
                  <RotateCcw size={14} /> The file has been modified since you opened it.
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="bg-black/30 p-2 rounded">
                    <div className="text-amber-400 mb-1">Server version (HEAD: {staleConflict.serverHeadSha.slice(0, 8)})</div>
                    <pre className="max-h-32 overflow-auto text-slate-300">{staleConflict.serverContent.slice(0, 500)}...</pre>
                  </div>
                  <div className="bg-black/30 p-2 rounded">
                    <div className="text-emerald-400 mb-1">Your version</div>
                    <pre className="max-h-32 overflow-auto text-slate-300">{staleConflict.localContent.slice(0, 500)}...</pre>
                  </div>
                </div>
                <div className="flex gap-2 mt-3">
                  <button
                    type="button"
                    onClick={handleUseServerVersion}
                    className="px-3 py-1.5 text-xs rounded-lg bg-amber-600/20 border border-amber-500/30 text-amber-200"
                  >
                    Use server version
                  </button>
                  <button
                    type="button"
                    onClick={handleKeepLocalVersion}
                    className="px-3 py-1.5 text-xs rounded-lg bg-emerald-600/20 border border-emerald-500/30 text-emerald-200"
                  >
                    Keep my changes
                  </button>
                </div>
              </div>
            )}

            {/* Editor error */}
            {editorError && (
              <div className="border-b border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-300">
                {editorError}
              </div>
            )}

            {/* Editor / own-diff preview */}
            {showOwnDiff ? (
              <div className="flex-1 overflow-auto p-3" aria-label="Your changes">
                <div className="rounded-xl border border-white/10 bg-black/30 overflow-auto max-h-[55vh]">
                  {ownDiffRows.length === 0 ? (
                    <p className="p-4 text-sm text-slate-500">No changes yet — edit the file to see your diff here.</p>
                  ) : (
                    <table className="w-full text-xs font-mono border-collapse">
                      <tbody>
                        {ownDiffRows.slice(0, 400).map((row, i) => (
                          <tr
                            key={i}
                            className={
                              row.type === 'add'
                                ? 'bg-emerald-500/10'
                                : row.type === 'del'
                                  ? 'bg-rose-500/10'
                                  : undefined
                            }
                          >
                            <td className="px-2 py-0.5 text-right text-slate-600 select-none whitespace-nowrap w-10 align-top">{row.old ?? ''}</td>
                            <td className="px-2 py-0.5 text-right text-slate-600 select-none whitespace-nowrap w-10 align-top">{row.new ?? ''}</td>
                            <td
                              className={`px-2 py-0.5 whitespace-pre-wrap break-all ${
                                row.type === 'add' ? 'text-emerald-300' : row.type === 'del' ? 'text-rose-300' : 'text-slate-400'
                              }`}
                            >
                              {row.type === 'add' ? '+ ' : row.type === 'del' ? '- ' : '  '}{row.text}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {ownDiffRows.length > 400 && (
                    <p className="p-2 text-xs text-slate-500">… and {ownDiffRows.length - 400} more rows</p>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex-1 overflow-hidden p-3">
                <div className="h-full min-h-[400px] rounded-xl border border-white/10 bg-black/30 overflow-hidden">
                  {/* The app's own editor: monospace, line numbers, Tab
                      inserts a tab. Several files can be edited before one
                      "Save as commit". */}
                  <CodeEditor
                    value={editingFileContent}
                    onChange={(next) => {
                      setEditingFileContent(next);
                      setFileEdits(prev => ({ ...prev, [editingFilePath]: next }));
                    }}
                    language={detectLanguage(editingFilePath)}
                    height="100%"
                  />
                </div>
              </div>
            )}

            {/* Footer */}
            <div className="border-t border-white/10 p-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-xs text-slate-400">
                <span>
                  {Object.keys(fileEdits).length === 1
                    ? '1 file ready to commit'
                    : `${Object.keys(fileEdits).length} files ready to commit`}
                </span>
                <span>•</span>
                <span>One commit, or nothing at all</span>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => { setShowEditor(false); setStaleConflict(null); }}
                  className="px-4 py-2 rounded-xl bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleCommitEdits}
                  disabled={postEditsMutation.isPending || busyAction === 'commit'}
                  className="inline-flex items-center gap-1.5 px-4 py-2 pointer-coarse:min-h-11 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 font-bold disabled:opacity-50"
                >
                  {busyAction === 'commit' ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} Save as commit
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Mobile file list sheet */}
      {showFileList && (
        <div className="md:hidden fixed bottom-0 left-0 right-0 z-40 bg-[#0d1222] border-t border-white/10 rounded-t-2xl max-h-[60vh] overflow-hidden">
          <div className="flex items-center justify-between p-3 border-b border-white/10">
            <p className="text-sm font-bold text-white">Changed files</p>
            <button
              type="button"
              onClick={() => setShowFileList(false)}
              className="p-2 rounded-lg hover:bg-white/10 text-slate-400"
            >
              <X size={20} />
            </button>
          </div>
          <div className="overflow-y-auto max-h-[50vh] p-2 space-y-1">
            {reviewFiles.map((f) => (
              <button
                key={f.path}
                type="button"
                onClick={() => { setSelectedFilePath(f.path); setShowFileList(false); }}
                className={`w-full text-left px-3 py-2 text-xs rounded-lg transition-colors truncate ${
                  f.path === selectedFile
                    ? 'bg-indigo-600/20 border border-indigo-500/30 text-indigo-200'
                    : 'bg-white/5 border border-white/10 text-slate-400 hover:text-slate-200 hover:bg-white/10'
                }`}
                title={f.path}
              >
                <div className="flex items-center gap-2">
                  <span className={`font-mono truncate ${f.status === 'added' ? 'text-emerald-400' : f.status === 'deleted' ? 'text-rose-400' : 'text-white'}`}>
                    {f.status === 'added' ? '+' : f.status === 'deleted' ? '-' : '~'} {f.path.split('/').pop()}
                  </span>
                </div>
                <div className="flex items-center gap-2 mt-1 text-[10px] text-slate-500">
                  {f.additions > 0 && <span className="text-emerald-400">+{f.additions}</span>}
                  {f.deletions > 0 && <span className="text-rose-400">-{f.deletions}</span>}
                  {f.status === 'binary' && <span className="text-amber-400">binary</span>}
                  {f.generated && <span className="text-slate-500">generated</span>}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// Unified Diff Component
function UnifiedDiff({
  hunks,
  comments,
  draftComments,
  onAddComment,
  onSuggestChange,
}: {
  hunks: CuratorFileDiff['hunks'];
  comments: CuratorComment[];
  draftComments: CuratorComment[];
  onAddComment: (side: 'old' | 'new', line: number, startLine: number) => void;
  onSuggestChange: (path: string, side: 'old' | 'new', line: number, startLine: number) => void;
}) {
  const allComments = [...comments, ...draftComments];

  return (
    <div className="font-mono text-xs">
      {hunks.map((hunk, hunkIdx) => (
        <div key={hunkIdx} className="space-y-1">
          <div className="px-2 py-1 bg-slate-800/50 text-slate-400 text-[10px] font-mono">
            {hunk.header}
          </div>
          {hunk.lines.map((line, lineIdx) => {
            const lineComments = allComments.filter(c => 
              c.line === (line.new || line.old) && 
              c.side === (line.type === 'add' ? 'new' : 'old')
            );
            const hasDraftComment = lineComments.some(c => c.draft);
            const hasAIComment = lineComments.some(c => c.author_kind === 'ai');

            return (
              <div
                key={lineIdx}
                className={`flex ${line.type === 'add' ? 'bg-emerald-500/5' : line.type === 'del' ? 'bg-rose-500/5' : ''}`}
              >
                <div className="w-16 text-right text-slate-600 pr-2 select-none border-r border-white/5">
                  {line.old !== null ? line.old : ' '}
                </div>
                <div className="w-16 text-right text-slate-600 pr-2 select-none border-r border-white/5">
                  {line.new !== null ? line.new : ' '}
                </div>
                <div className="flex-1 px-2 select-none relative group">
                  <span className={`whitespace-pre ${line.type === 'add' ? 'text-emerald-300' : line.type === 'del' ? 'text-rose-300' : 'text-slate-300'}`}>
                    {line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' '}{line.text}
                  </span>
                  {(hasDraftComment || hasAIComment || line.type !== 'context') && (
                    <div className="absolute right-2 top-0 flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                      {lineComments.map(c => (
                        <CommentBadge key={c.id} comment={c} onSuggestChange={onSuggestChange} />
                      ))}
                      <button
                        type="button"
                        onClick={() => onAddComment(line.type === 'add' ? 'new' : 'old', line.new || line.old || 1, line.new || line.old || 1)}
                        className="p-1 rounded hover:bg-white/10 text-slate-500 hover:text-slate-200"
                        aria-label="Add comment"
                      >
                        <MessageSquare size={12} />
                      </button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

// Side-by-Side Diff Component
function SideBySideDiff({
  hunks,
  comments,
  draftComments,
  onAddComment,
  onSuggestChange,
}: {
  hunks: CuratorFileDiff['hunks'];
  comments: CuratorComment[];
  draftComments: CuratorComment[];
  onAddComment: (side: 'old' | 'new', line: number, startLine: number) => void;
  onSuggestChange: (path: string, side: 'old' | 'new', line: number, startLine: number) => void;
}) {
  const allComments = [...comments, ...draftComments];

  return (
    <div className="font-mono text-xs">
      <div className="grid grid-cols-2 gap-0">
        <div className="border-r border-white/10">
          <div className="px-2 py-1 bg-slate-800/50 text-slate-400 text-[10px] font-mono sticky top-0 z-10">Old</div>
          {hunks.map((hunk, hunkIdx) => (
            <div key={hunkIdx} className="space-y-1">
              {hunk.lines.map((line, lineIdx) => {
                if (line.type === 'add') return null;
                const lineComments = allComments.filter(c => c.line === line.old && c.side === 'old');
                const hasDraftComment = lineComments.some(c => c.draft);
                const hasAIComment = lineComments.some(c => c.author_kind === 'ai');

                return (
                  <div
                    key={lineIdx}
                    className={`flex ${line.type === 'del' ? 'bg-rose-500/5' : ''}`}
                  >
                    <div className="w-16 text-right text-slate-600 pr-2 select-none border-r border-white/5">
                      {line.old !== null ? line.old : ' '}
                    </div>
                    <div className="flex-1 px-2 select-none relative group">
                      <span className={`whitespace-pre ${line.type === 'del' ? 'text-rose-300' : 'text-slate-300'}`}>
                        {line.type === 'del' ? '-' : ' '}{line.text}
                      </span>
                      {(hasDraftComment || hasAIComment || line.type !== 'context') && (
                        <div className="absolute right-2 top-0 flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                          {lineComments.map(c => (
                            <CommentBadge key={c.id} comment={c} onSuggestChange={onSuggestChange} />
                          ))}
                          <button
                            type="button"
                            onClick={() => onAddComment('old', line.old || 1, line.old || 1)}
                            className="p-1 rounded hover:bg-white/10 text-slate-500 hover:text-slate-200"
                            aria-label="Add comment"
                          >
                            <MessageSquare size={12} />
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        <div>
          <div className="px-2 py-1 bg-slate-800/50 text-slate-400 text-[10px] font-mono sticky top-0 z-10">New</div>
          {hunks.map((hunk, hunkIdx) => (
            <div key={hunkIdx} className="space-y-1">
              {hunk.lines.map((line, lineIdx) => {
                if (line.type === 'del') return null;
                const lineComments = allComments.filter(c => c.line === line.new && c.side === 'new');
                const hasDraftComment = lineComments.some(c => c.draft);
                const hasAIComment = lineComments.some(c => c.author_kind === 'ai');

                return (
                  <div
                    key={lineIdx}
                    className={`flex ${line.type === 'add' ? 'bg-emerald-500/5' : ''}`}
                  >
                    <div className="w-16 text-right text-slate-600 pr-2 select-none border-r border-white/5">
                      {line.new !== null ? line.new : ' '}
                    </div>
                    <div className="flex-1 px-2 select-none relative group">
                      <span className={`whitespace-pre ${line.type === 'add' ? 'text-emerald-300' : 'text-slate-300'}`}>
                        {line.type === 'add' ? '+' : ' '}{line.text}
                      </span>
                      {(hasDraftComment || hasAIComment || line.type !== 'context') && (
                        <div className="absolute right-2 top-0 flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                          {lineComments.map(c => (
                            <CommentBadge key={c.id} comment={c} onSuggestChange={onSuggestChange} />
                          ))}
                          <button
                            type="button"
                            onClick={() => onAddComment('new', line.new || 1, line.new || 1)}
                            className="p-1 rounded hover:bg-white/10 text-slate-500 hover:text-slate-200"
                            aria-label="Add comment"
                          >
                            <MessageSquare size={12} />
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// Comment Badge Component
function CommentBadge({
  comment,
  onSuggestChange,
}: {
  comment: CuratorComment;
  onSuggestChange: (path: string, side: 'old' | 'new', line: number, startLine: number) => void;
}) {
  const isDraft = comment.draft === true;
  const isAI = comment.author_kind === 'ai';
  const hasSuggestion = !!comment.suggestion;

  return (
    <div className="flex items-center gap-1">
      {isAI && <span className="text-[10px] bg-purple-500/20 text-purple-400 px-1.5 py-0.5 rounded">AI</span>}
      {isDraft && <span className="text-[10px] bg-sky-500/20 text-sky-400 px-1.5 py-0.5 rounded">Draft</span>}
      {hasSuggestion && comment.line !== null && (
        <button
          type="button"
          onClick={() =>
            onSuggestChange(comment.path, comment.side, comment.line as number, comment.start_line ?? (comment.line as number))
          }
          className="text-[10px] bg-emerald-500/20 text-emerald-400 px-1.5 py-0.5 rounded hover:bg-emerald-500/30"
          title="Suggest a change"
        >
          Suggest
        </button>
      )}
      <button
        type="button"
        className="p-1 rounded hover:bg-white/10 text-slate-500 hover:text-slate-200"
        aria-label="View comment"
      >
        <MessageSquare size={10} />
      </button>
    </div>
  );
}