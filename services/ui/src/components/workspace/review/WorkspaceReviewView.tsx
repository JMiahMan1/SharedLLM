import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCheck,
  Code,
  Loader2,
  PanelLeft,
  RefreshCw,
  X,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { api } from '../../../services/api';
import { errorText } from '../../../lib/errorText';
import { detectLanguage } from '../../../lib/editorLanguages';
import { CodeEditor } from '../../editor/CodeEditor';
import type {
  CuratorComment,
  CuratorDiffFile,
  CuratorVerdict,
} from '../../../types/curator';
import ReviewHeader from './ReviewHeader';
import ReviewFileList from './ReviewFileList';
import ReviewDiff from './ReviewDiff';
import ReviewDecisionBar from './ReviewDecisionBar';
import { useViewedFiles } from './useViewedFiles';

type ViewMode = 'unified' | 'side-by-side';

function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName?.toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
  if (el.isContentEditable) return true;
  return false;
}

function makeDraftId(): string {
  return `draft-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function WorkspaceReviewView({
  workspaceId,
  jobId,
  isAdmin,
  readOnlyReason,
}: {
  workspaceId: string;
  jobId: string;
  isAdmin: boolean;
  readOnlyReason?: string | null;
}) {
  const queryClient = useQueryClient();
  const [selectedPath, setSelectedPath] = useState('');
  const [viewMode, setViewMode] = useState<ViewMode>('unified');
  const [showFileListDesktop, setShowFileListDesktop] = useState(true);
  const [showFileListMobile, setShowFileListMobile] = useState(false);
  const [showFolded, setShowFolded] = useState(false);
  const [draftComments, setDraftComments] = useState<Record<string, CuratorComment>>({});
  const [activeComment, setActiveComment] = useState<{ side: 'old' | 'new'; line: number; startLine: number; text: string } | null>(null);
  const [staleHead, setStaleHead] = useState<string | null>(null);
  const [showEditor, setShowEditor] = useState(false);
  const [editorPath, setEditorPath] = useState('');
  const [editorContent, setEditorContent] = useState('');
  const [editorOriginal, setEditorOriginal] = useState('');
  const [editorBlobSha, setEditorBlobSha] = useState('');
  const [editorHeadSha, setEditorHeadSha] = useState('');
  const [editorError, setEditorError] = useState('');
  const [editorBusy, setEditorBusy] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const mainRef = useRef<HTMLDivElement>(null);
  const touchStartX = useRef<number | null>(null);

  const reviewsQuery = useQuery({
    queryKey: ['curator-reviews', workspaceId, jobId],
    queryFn: async () => {
      const res = await api.listCuratorReviews(workspaceId, 'all', 100);
      return res;
    },
  });

  const diffQuery = useQuery({
    queryKey: ['curator-diff', workspaceId, jobId],
    queryFn: () => api.getCuratorJobDiff(workspaceId, jobId),
    retry: false,
  });

  const commentsQuery = useQuery({
    queryKey: ['curator-comments', workspaceId, jobId],
    queryFn: () => api.getCuratorJobComments(workspaceId, jobId),
    retry: false,
  });

  // Find the review for this specific job; do NOT fall back to another job's review.
  const review = useMemo(() => {
    const list = reviewsQuery.data?.reviews ?? [];
    return list.find((r) => r.job_id === jobId) ?? null;
  }, [reviewsQuery.data, jobId]);

  // Use review data if available, otherwise fall back to diff data (which comes from the job itself).
  const title = review?.title ?? diffQuery.data?.title ?? 'Code review';
  const why = review?.why ?? diffQuery.data?.brief ?? 'A change is ready for you to look over before it goes in.';
  const question = review?.question ?? 'Do you want this change to go in as it is?';
  const headSha = diffQuery.data?.head_sha || review?.head_sha || '';

  const files = useMemo(() => diffQuery.data?.files ?? [], [diffQuery.data]);
  const selectedFile: CuratorDiffFile | null = useMemo(() => {
    if (files.length === 0) return null;
    return files.find((f) => f.path === selectedPath) ?? files[0];
  }, [files, selectedPath]);

  // A file only counts as viewed after the person has been on it for two
  // seconds or moved on to another one — not when the page opens on it.
  // $FlowExpectedError - TypeScript infers the argument as string|null but the hook handles null internally
  const viewed = useViewedFiles(selectedFile?.path ?? '');

  // When review is null, the job is not in the list — show message, hide choices.
  const reviewNull = review === null;

  const selectedIndex = useMemo(() => {
    if (!selectedFile) return 0;
    const i = files.findIndex((f) => f.path === selectedFile.path);
    return i >= 0 ? i : 0;
  }, [files, selectedFile]);

  const fileDiffQuery = useQuery({
    queryKey: ['curator-file-diff', workspaceId, jobId, selectedFile?.path, diffQuery.data?.head_sha],
    queryFn: () => api.getCuratorJobDiffFile(workspaceId, jobId, { path: selectedFile!.path }),
    enabled: Boolean(selectedFile?.path),
    retry: false,
  });

  const serverComments = useMemo(() => commentsQuery.data?.comments ?? [], [commentsQuery.data?.comments]);
  const allOpenComments = useMemo(() => {
    const drafts = Object.values(draftComments).filter((c) => c.draft);
    return [...serverComments.filter((c) => !c.resolved), ...drafts];
  }, [serverComments, draftComments]);

  const selectFile = useCallback((path: string) => {
    setSelectedPath(path);
    setShowFileListMobile(false);
    setActiveComment(null);
  }, []);

  const goPrev = useCallback(() => {
    if (files.length === 0) return;
    const i = selectedIndex <= 0 ? files.length - 1 : selectedIndex - 1;
    selectFile(files[i].path);
  }, [files, selectedIndex, selectFile]);

  const goNext = useCallback(() => {
    if (files.length === 0) return;
    const i = selectedIndex >= files.length - 1 ? 0 : selectedIndex + 1;
    selectFile(files[i].path);
  }, [files, selectedIndex, selectFile]);

  // Keyboard shortcuts (desktop): j/k next/prev file, c comment, ? help. Not while typing.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'j') { e.preventDefault(); goNext(); }
      else if (e.key === 'k') { e.preventDefault(); goPrev(); }
      else if (e.key === '?') { e.preventDefault(); setShowShortcuts((v) => !v); }
      else if (e.key === 'c') {
        // open comment on the first changed line in current file if none active
        if (activeComment) return;
        const hunk = fileDiffQuery.data?.hunks?.[0];
        const line = hunk?.lines.find((l) => l.type === 'add' || l.type === 'del');
        if (!line) return;
        const side = line.type === 'del' ? 'old' : 'new';
        const n = side === 'old' ? line.old : line.new;
        if (n === null) return;
        e.preventDefault();
        setActiveComment({ side, line: n, startLine: n, text: line.text });
      } else if (e.key === 'Escape') {
        setShowShortcuts(false);
        setActiveComment(null);
        setShowFileListMobile(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [goNext, goPrev, activeComment, fileDiffQuery.data]);

  // Swipe left/right on phone to move between files.
  const onTouchStart = (e: React.TouchEvent) => { touchStartX.current = e.touches[0]?.clientX ?? null; };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touchStartX.current;
    touchStartX.current = null;
    if (start === null) return;
    const end = e.changedTouches[0]?.clientX ?? start;
    const dx = end - start;
    if (Math.abs(dx) < 60) return;
    if (dx < 0) goNext();
    else goPrev();
  };

  const onSaveDraft = useCallback((path: string, side: 'old' | 'new', line: number, startLine: number, body: string, suggestion?: string) => {
    const key = `${path}:${side}:${line}:${startLine}`;
    setDraftComments((prev) => ({
      ...prev,
      [key]: {
        id: prev[key]?.id || makeDraftId(),
        path,
        side,
        line,
        start_line: startLine,
        body,
        suggestion,
        author: 'you',
        author_kind: 'person',
        severity: null,
        head_sha: headSha,
        outdated: false,
        resolved: false,
        created_at: new Date().toISOString(),
        draft: true,
      },
    }));
    setActiveComment(null);
  }, [headSha]);

  const onCancelDraft = useCallback((key: string) => {
    setDraftComments((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      // Keep saved drafts? No - cancel means discard the open editor box. If it was a new unsaved draft, drop it.
      // If it existed, keep it (user may reopen). We'll only drop if body empty.
      if (!prev[key].body && !prev[key].suggestion) delete next[key];
      return next;
    });
  }, []);


  const verdictMutation = useMutation({
    mutationFn: async (input: { verdict: CuratorVerdict; body: string }) => {
      const drafts = Object.values(draftComments).filter((c) => c.draft);
      // publish drafts first (they are comments the decision refers to)
      for (const d of drafts) {
        if (d.line === null || d.line === undefined) continue;
        await api.postCuratorJobComment(workspaceId, jobId, {
          path: d.path,
          side: d.side,
          line: d.line,
          start_line: d.start_line ?? undefined,
          body: d.body || (d.suggestion ? 'Suggested change' : ''),
          suggestion: d.suggestion,
          head_sha: headSha,
        } as import('../../../types/curator').CuratorPostCommentRequest & { suggestion?: string });
      }
      return api.postCuratorJobVerdict(workspaceId, jobId, {
        verdict: input.verdict,
        body: input.body,
        head_sha: headSha,
        author: 'me',
        idempotency_key: `${jobId}-${input.verdict}-${headSha}-${Date.now()}`,
      });
    },
    onSuccess: (_data, input) => {
      setDraftComments({});
      setStaleHead(null);
      void queryClient.invalidateQueries({ queryKey: ['curator-comments', workspaceId, jobId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-reviews', workspaceId, jobId] });
      const label = input.verdict === 'approve' ? 'Approved' : input.verdict === 'send_back' ? 'Sent back to AI' : 'Disapproved';
      toast.success(label);
    },
    onError: (err: unknown) => {
      const e = err as { response?: { status?: number; data?: { head_sha?: string } } };
      const status = e?.response?.status;
      const body = e?.response?.data;
      if (status === 409) {
        const serverHead = typeof body?.head_sha === 'string' ? body.head_sha : '';
        setStaleHead(serverHead || 'changed');
        return;
      }
      toast.error(errorText(err, 'Could not send your decision'));
    },
  });

  const handleApprove = () => verdictMutation.mutate({ verdict: 'approve', body: 'Approved from review page.' });
  const handleSendBack = (message: string) => {
    const unresolved = serverComments.filter((c) => !c.resolved);
    const parts: string[] = [];
    if (message) parts.push(message);
    if (unresolved.length > 0) {
      parts.push('');
      parts.push('Open comments:');
      for (const c of unresolved) {
        parts.push(`- ${c.path}${c.line ? `:${c.line}` : ''}: ${c.body}`);
      }
    }
    verdictMutation.mutate({ verdict: 'send_back', body: parts.join('\n').trim() || 'Please look at the comments.' });
  };
  const handleDisapprove = (reason: string) => verdictMutation.mutate({ verdict: 'disapprove', body: reason });

  // Change code myself: open editor for selected file.
  const openEditor = useCallback(async (path: string) => {
    setEditorError('');
    setEditorBusy(true);
    try {
      const data = await api.getCuratorJobFile(workspaceId, jobId, { path, ref: headSha || undefined });
      setEditorPath(data.path);
      setEditorContent(data.content);
      setEditorOriginal(data.content);
      setEditorBlobSha(data.blob_sha);
      setEditorHeadSha(data.head_sha || headSha);
      setShowEditor(true);
    } catch (err) {
      toast.error(errorText(err, 'Could not open this file'));
    } finally {
      setEditorBusy(false);
    }
  }, [workspaceId, jobId, headSha]);

  const handleChangeCode = () => {
    if (!selectedFile) {
      toast.error('Pick a file first, then choose Change the code myself.');
      return;
    }
    void openEditor(selectedFile.path);
  };

  const saveEditor = async () => {
    if (!editorPath) return;
    setEditorBusy(true);
    setEditorError('');
    try {
      await api.postCuratorJobEdits(workspaceId, jobId, {
        head_sha: editorHeadSha || headSha,
        message: `Edit ${editorPath} from review`,
        author: 'reviewer',
        idempotency_key: `${jobId}-edit-${Date.now()}`,
        files: [{ path: editorPath, content: editorContent, blob_sha: editorBlobSha }],
      });
      toast.success('Your change was saved.');
      setShowEditor(false);
      setStaleHead(null);
      await queryClient.invalidateQueries({ queryKey: ['curator-diff', workspaceId, jobId] });
      await queryClient.invalidateQueries({ queryKey: ['curator-file-diff', workspaceId, jobId, editorPath] });
      await queryClient.invalidateQueries({ queryKey: ['curator-reviews', workspaceId, jobId] });
    } catch (err: unknown) {
      const e = err as { response?: { status?: number; data?: { head_sha?: string } } };
      const status = e?.response?.status;
      const body = e?.response?.data;
      if (status === 409) {
        const serverHead = typeof body?.head_sha === 'string' ? body.head_sha : '';
        setStaleHead(serverHead || 'changed');
        setEditorError('The code changed while you were editing. Close this, show the new changes, then try again.');
      } else {
        setEditorError(errorText(err, 'Could not save your change'));
      }
    } finally {
      setEditorBusy(false);
    }
  };

  const refreshAll = async () => {
    setStaleHead(null);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['curator-diff', workspaceId, jobId] }),
      queryClient.invalidateQueries({ queryKey: ['curator-file-diff', workspaceId, jobId] }),
      queryClient.invalidateQueries({ queryKey: ['curator-comments', workspaceId, jobId] }),
      queryClient.invalidateQueries({ queryKey: ['curator-reviews', workspaceId, jobId] }),
    ]);
  };



  // --- States ---
  if (diffQuery.isLoading) {
    return (
      <div className="flex-1 min-h-0 flex flex-col" aria-busy="true" aria-label="Loading review">
        <div className="px-4 py-4 sm:px-6 border-b border-white/10 space-y-3 animate-pulse">
          <div className="h-3 w-40 rounded bg-white/10" />
          <div className="h-8 w-2/3 rounded bg-white/10" />
          <div className="grid gap-3 sm:grid-cols-3 mt-4">
            <div className="h-24 rounded-xl bg-white/5" />
            <div className="h-24 rounded-xl bg-white/5" />
            <div className="h-24 rounded-xl bg-white/5" />
          </div>
        </div>
        <div className="flex-1 min-h-0 flex">
          <div className="hidden md:block w-72 border-r border-white/10 p-3 space-y-2 animate-pulse">
            <div className="h-4 w-32 rounded bg-white/10" />
            <div className="h-14 rounded bg-white/5" />
            <div className="h-14 rounded bg-white/5" />
            <div className="h-14 rounded bg-white/5" />
          </div>
          <div className="flex-1 p-4 space-y-2 animate-pulse">
            <div className="h-5 w-64 rounded bg-white/10" />
            <div className="h-4 w-full rounded bg-white/5" />
            <div className="h-4 w-11/12 rounded bg-white/5" />
            <div className="h-4 w-5/6 rounded bg-white/5" />
            <div className="h-4 w-full rounded bg-white/5" />
          </div>
        </div>
        <div className="border-t border-white/10 px-4 py-3">
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 animate-pulse">
            <div className="h-12 rounded-xl bg-white/10" />
            <div className="h-12 rounded-xl bg-white/5" />
            <div className="h-12 rounded-xl bg-white/5" />
            <div className="h-12 rounded-xl bg-white/5" />
          </div>
        </div>
      </div>
    );
  }

  if (diffQuery.isError) {
    const msg = errorText(diffQuery.error, 'Could not load this review.');
    return (
      <div className="flex-1 min-h-0 flex items-center justify-center p-6">
        <div className="max-w-md w-full text-center rounded-2xl border border-rose-500/20 bg-rose-500/5 p-6">
          <AlertTriangle size={32} className="mx-auto text-rose-300 mb-3" />
          <h2 className="text-lg font-semibold text-white">Could not load this review</h2>
          <p className="text-sm text-slate-300 mt-2">{msg}</p>
          <button
            type="button"
            onClick={() => void refreshAll()}
            className="mt-4 inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/10 border border-white/15 text-white font-semibold hover:bg-white/15 pointer-coarse:min-h-11"
          >
            <RefreshCw size={15} /> Try again
          </button>
        </div>
      </div>
    );
  }

  const diff = diffQuery.data ?? null;

  if (!diff || files.length === 0) {
    return (
      <div className="flex-1 min-h-0 flex flex-col">
        <ReviewHeader jobId={jobId} title={title} why={why} question={question} diff={diff} />
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-md w-full text-center rounded-2xl border border-white/10 bg-white/[0.03] p-8">
            <CheckCheck size={36} className="mx-auto text-emerald-300 mb-3" />
            <h2 className="text-lg font-semibold text-white">Nothing to review</h2>
            <p className="text-sm text-slate-400 mt-2">There are no file changes to look over for this job.</p>
            <Link to="/workspaces" className="mt-5 inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/10 border border-white/15 text-white font-semibold hover:bg-white/15 pointer-coarse:min-h-11">
              <ArrowLeft size={15} /> Back to workspaces
            </Link>
          </div>
        </div>
      </div>
    );
  }

  // When review is null, the job is not in the review list — show message only,
  // no decisions can be made.
  const canAct = isAdmin && !readOnlyReason && review !== null;

  return (
    <section className="flex-1 min-h-0 flex flex-col bg-slate-950" data-testid="workspace-review-view">
      <ReviewHeader jobId={jobId} title={title} why={why} question={question} diff={diff} />

      {review === null ? (
        <div className="mx-4 mt-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100 shrink-0" role="status">
          This job does not have a review record. Title, reason and question are shown from the change itself.
        </div>
      ) : null}

      {staleHead ? (
        <div className="mx-4 mt-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 flex flex-col sm:flex-row sm:items-center gap-3 justify-between shrink-0" role="status" aria-live="polite">
          <div className="flex items-start gap-2 text-amber-100">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" />
            <p className="text-sm">The code changed while you read it. Show the new changes.</p>
          </div>
          <button
            type="button"
            onClick={() => void refreshAll()}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-amber-500/20 border border-amber-500/30 text-amber-100 text-sm font-semibold hover:bg-amber-500/30 pointer-coarse:min-h-11"
          >
            <RefreshCw size={14} /> Show the new changes
          </button>
        </div>
      ) : null}

      {readOnlyReason ? (
        <div className="mx-4 mt-3 rounded-xl border border-slate-500/30 bg-white/[0.03] px-4 py-3 text-sm text-slate-300 shrink-0">
          {readOnlyReason}
        </div>
      ) : null}

      {/* Toolbar */}
      <div className="px-4 py-2 border-b border-white/10 hidden md:flex items-center justify-between gap-3 bg-black/20 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => setShowFileListDesktop((v) => !v)}
            className="hidden md:inline-flex items-center gap-2 px-3 py-2 rounded-lg border border-white/10 bg-white/5 text-sm text-slate-200 hover:bg-white/10 pointer-coarse:min-h-11"
            aria-pressed={showFileListDesktop}
            aria-label={showFileListDesktop ? 'Hide file list' : 'Show file list'}
          >
            <PanelLeft size={15} />
            <span>{showFileListDesktop ? 'Hide files' : 'Show files'}</span>
          </button>
          <span className="text-xs text-slate-500 hidden sm:inline">
            {selectedIndex + 1} of {files.length} {files.length === 1 ? 'file' : 'files'}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <div className="hidden lg:flex items-center rounded-lg border border-white/10 bg-white/5 p-0.5">
            <button
              type="button"
              onClick={() => setViewMode('unified')}
              className={`px-3 py-1.5 text-xs rounded-md transition-colors pointer-coarse:min-h-11 ${viewMode === 'unified' ? 'bg-indigo-600/25 text-indigo-100' : 'text-slate-400 hover:text-slate-200'}`}
              aria-pressed={viewMode === 'unified'}
            >
              Unified
            </button>
            <button
              type="button"
              onClick={() => setViewMode('side-by-side')}
              className={`px-3 py-1.5 text-xs rounded-md transition-colors pointer-coarse:min-h-11 ${viewMode === 'side-by-side' ? 'bg-indigo-600/25 text-indigo-100' : 'text-slate-400 hover:text-slate-200'}`}
              aria-pressed={viewMode === 'side-by-side'}
            >
              Side by side
            </button>
          </div>
          <button
            type="button"
            onClick={() => setShowShortcuts((v) => !v)}
            className="hidden md:inline-flex items-center justify-center px-2.5 py-2 rounded-lg border border-white/10 bg-white/5 text-xs text-slate-400 hover:text-slate-200 pointer-coarse:min-h-11"
            aria-label="Keyboard shortcuts"
            title="Keyboard shortcuts (?)"
          >
            ?
          </button>
        </div>
      </div>

      {showShortcuts ? (
        <div className="mx-4 mt-2 rounded-xl border border-white/10 bg-black/30 px-4 py-3 text-xs text-slate-300 shrink-0">
          <p className="font-semibold text-slate-200 mb-1">Keyboard shortcuts</p>
          <p><span className="font-mono text-slate-100">j</span> next file · <span className="font-mono text-slate-100">k</span> previous file · <span className="font-mono text-slate-100">c</span> comment · <span className="font-mono text-slate-100">?</span> show this help</p>
        </div>
      ) : null}

      {/* Main content area - file list and diff */}
      <div className="flex-1 min-h-0 flex overflow-hidden" onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}>
        {showFileListDesktop ? (
          <aside className="hidden md:flex md:w-72 lg:w-80 xl:w-[22rem] shrink-0 border-r border-white/10 bg-black/20 min-h-0 flex-col">
            <ReviewFileList
              files={files}
              selectedPath={selectedFile?.path ?? ''}
              viewed={viewed}
              onSelect={selectFile}
              showFolded={showFolded}
              onToggleFolded={() => setShowFolded((v) => !v)}
            />
          </aside>
        ) : null}

        <section ref={mainRef} className="flex-1 min-w-0 min-h-0 flex flex-col pb-clear-bottom-bar">
          <ReviewDiff
            file={selectedFile ? { path: selectedFile.path, status: selectedFile.status } : null}
            fileDiff={fileDiffQuery.data}
            isLoading={fileDiffQuery.isLoading}
            error={fileDiffQuery.isError ? errorText(fileDiffQuery.error, 'Could not load this file.') : null}
            viewMode={viewMode === 'side-by-side' ? 'side-by-side' : 'unified'}
            comments={serverComments.filter((c) => c.path === selectedFile?.path)}
            draftComments={Object.fromEntries(Object.entries(draftComments).filter(([, c]) => c.path === selectedFile?.path))}
            onSaveDraft={onSaveDraft}
            onCancelDraft={(key) => { onCancelDraft(key); setActiveComment(null); }}
            activeComment={activeComment}
            onSetActiveComment={setActiveComment}
            onPrevFile={goPrev}
            onNextFile={goNext}
            onOpenFileList={() => setShowFileListMobile(true)}
            fileIndex={selectedIndex}
            fileCount={files.length}
          />
        </section>
      </div>

      {/* Mobile file list sheet */}
      {showFileListMobile ? (
        <div className="md:hidden fixed inset-0 z-50">
          <button
            type="button"
            className="absolute inset-0 bg-black/60"
            aria-label="Close file list"
            onClick={() => setShowFileListMobile(false)}
          />
          <div className="absolute inset-x-0 bottom-0 max-h-[75vh] rounded-t-2xl border-t border-white/10 bg-slate-950 shadow-2xl flex flex-col min-h-0">
            <div className="flex items-center justify-between px-4 py-3 border-b border-white/10 shrink-0">
              <p className="text-sm font-semibold text-white">Files in this change</p>
              <button type="button" onClick={() => setShowFileListMobile(false)} className="p-2 rounded-lg hover:bg-white/10 text-slate-300 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center" aria-label="Close file list">
                <X size={16} />
              </button>
            </div>
            <div className="min-h-0 overflow-y-auto flex-1">
              <ReviewFileList
                files={files}
                selectedPath={selectedFile?.path ?? ''}
                viewed={viewed}
                onSelect={selectFile}
                showFolded={showFolded}
                onToggleFolded={() => setShowFolded((v) => !v)}
              />
            </div>
          </div>
        </div>
      ) : null}

      {review !== null && (
        <ReviewDecisionBar
          canAct={canAct}
          busy={verdictMutation.isPending || editorBusy}
          openComments={allOpenComments}
          onApprove={handleApprove}
          onChangeCode={handleChangeCode}
          onSendBack={handleSendBack}
          onDisapprove={handleDisapprove}
        />
      )}

      {/* Editor modal */}
      {showEditor ? (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-end sm:items-center justify-center p-0 sm:p-4" role="dialog" aria-modal="true" aria-label={`Editing ${editorPath}`}>
          <div className="w-full sm:max-w-5xl h-[92dvh] sm:h-auto sm:max-h-[90vh] bg-[#0d1222] border border-white/10 rounded-t-2xl sm:rounded-2xl overflow-hidden flex flex-col">
            <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-white/10">
              <div className="min-w-0">
                <p className="text-[11px] text-slate-500">Change the code myself</p>
                <div className="truncate font-mono text-sm text-white">{editorPath}</div>
              </div>
              <button type="button" onClick={() => setShowEditor(false)} className="p-2 rounded-lg hover:bg-white/10 text-slate-400 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center" aria-label="Close editor">
                <X size={16} />
              </button>
            </div>
            {editorError ? (
              <div className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">{editorError}</div>
            ) : null}
            <div className="flex-1 min-h-0 overflow-hidden p-3">
              <div className="h-full min-h-[300px] rounded-xl border border-white/10 bg-black/30 overflow-hidden">
                <CodeEditor
                  value={editorContent}
                  onChange={(next) => setEditorContent(next)}
                  language={detectLanguage(editorPath)}
                  height="100%"
                />
              </div>
            </div>
            <div className="px-4 py-3 border-t border-white/10 flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-slate-500">Your changes are saved to this job when you press Save.</p>
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setShowEditor(false)} className="px-4 py-2 rounded-xl border border-white/10 text-slate-200 hover:bg-white/5 pointer-coarse:min-h-11">Cancel</button>
                <button
                  type="button"
                  onClick={() => void saveEditor()}
                  disabled={editorBusy || editorContent === editorOriginal}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-sky-600/25 border border-sky-500/30 text-sky-100 font-semibold hover:bg-sky-600/35 disabled:opacity-50 pointer-coarse:min-h-11"
                >
                  {editorBusy ? <Loader2 size={14} className="animate-spin" /> : <Code size={14} />} Save
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
