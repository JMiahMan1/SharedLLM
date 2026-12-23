import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Bot, ExternalLink, Link2, Loader2, RefreshCw, Save, Send, Unlink } from 'lucide-react';
import { api, type Workspace } from '../../services/api';
import type { CuratorWorkspaceArtifacts, CuratorWorkspaceLink } from '../../types/curator';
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

function isCheckboxLine(line: string): boolean {
  return /^(\s*[-*]\s*)\[[ xX]\](\s*)/.test(line);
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

export default function WorkspaceCuratorPanel({
  workspace,
  isAdmin,
}: {
  workspace: Workspace;
  isAdmin: boolean;
  initialTab?: 'runs' | 'review';
}) {
  const queryClient = useQueryClient();
  const [jobIdInput, setJobIdInput] = useState('');
  const [selectedJobId, setSelectedJobId] = useState('');
  const [todoDraft, setTodoDraft] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [busyAction, setBusyAction] = useState('');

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

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspace.id);
  if (prevWorkspaceId !== workspace.id) {
    setPrevWorkspaceId(workspace.id);
    setSelectedJobId('');
    setJobIdInput('');
    setTodoDraft(null);
    setNoteDraft('');
  }

  const [prevJobId, setPrevJobId] = useState(effectiveJobId);
  if (prevJobId !== effectiveJobId) {
    setPrevJobId(effectiveJobId);
    setTodoDraft(null);
    setNoteDraft('');
  }

  const artifactsQuery = useQuery({
    queryKey: ['curator-workspace-artifacts', workspace.id, effectiveJobId],
    queryFn: () => api.getCuratorWorkspaceArtifacts(workspace.id, effectiveJobId),
    enabled: canLink && Boolean(effectiveJobId),
  });

  const reviewsQuery = useQuery({
    queryKey: ['curator-reviews', workspace.id, 'waiting'],
    queryFn: () => api.listCuratorReviews(workspace.id, 'waiting', 20),
    enabled: canLink,
  });

  const artifacts: CuratorWorkspaceArtifacts | null = artifactsQuery.data?.artifacts ?? null;
  const run = asRecord(artifacts?.run);
  const todoContent = artifacts?.todo ?? '';
  const progressContent = artifacts?.progress ?? '';
  const todoPath = asRecord(artifacts?.paths).todo_md ? String(asRecord(artifacts?.paths).todo_md) : `curator/run-${effectiveJobId}/TODO.md`;
  const displayedTodo = todoDraft ?? todoContent;
  const todoLines = useMemo(() => displayedTodo.split('\n'), [displayedTodo]);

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

  const waitingReviews = reviewsQuery.data?.reviews ?? [];

  return (
    <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-slate-200 font-bold">
            <Bot size={16} className="text-indigo-300" /> Curator runs
          </div>
          <p className="text-xs text-slate-500 mt-1">Linked Curator jobs, synced artifacts, and TODO flow-back.</p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/curator" className="inline-flex items-center gap-1 text-xs text-indigo-300 hover:text-indigo-200">
            Operator <ExternalLink size={12} />
          </Link>
          <button
            type="button"
            onClick={() => { void linksQuery.refetch(); if (effectiveJobId) void artifactsQuery.refetch(); void reviewsQuery.refetch(); }}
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

      {/* Waiting for your review (links to full review page) */}
      <div className="rounded-xl border border-amber-500/20 bg-amber-500/[0.04] p-3 space-y-2">
        <p className="text-[10px] font-black uppercase tracking-widest text-amber-300/80">Waiting for your review</p>
        {reviewsQuery.isLoading ? (
          <p className="text-sm text-slate-400 flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> Loading reviews...</p>
        ) : waitingReviews.length === 0 ? (
          <p className="text-sm text-slate-500">Nothing is waiting for your review.</p>
        ) : (
          <div className="space-y-2">
            {waitingReviews.map((r) => (
              <Link
                key={r.job_id}
                to={`/workspaces/review/${encodeURIComponent(r.job_id)}`}
                className="block rounded-lg border border-white/10 bg-black/20 px-3 py-2 hover:bg-white/[0.04] transition-colors"
              >
                <p className="text-sm font-semibold text-white truncate">{r.title || r.job_id}</p>
                <p className="text-xs text-slate-400 mt-0.5 truncate">{r.question || r.why || 'Open to review this change.'}</p>
                <p className="text-[11px] text-slate-500 mt-1">{r.files_changed} {r.files_changed === 1 ? 'file' : 'files'} · <span className="text-emerald-300">+{r.additions}</span> / <span className="text-rose-300">-{r.deletions}</span></p>
              </Link>
            ))}
          </div>
        )}
      </div>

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
    </div>
  );
}
