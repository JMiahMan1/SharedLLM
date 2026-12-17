import { useState } from 'react';
import {
  Activity,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Cpu,
  ExternalLink,
  FileText,
  Home,
  Loader2,
  Lock,
  Palette,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Wrench,
} from 'lucide-react';
import { api } from '../../services/api';
import type {
  WorkspaceAskMode,
  WorkspaceIntegrationsSnapshot,
  WorkspaceServiceCard,
} from '../../types/api';
import { cn } from '../../lib/utils';

interface WorkspaceIntegrationsPanelProps {
  workspaceId: string;
  snapshot: WorkspaceIntegrationsSnapshot | null;
  loading: boolean;
  selectedModel: string;
  onSelectModel: (model: string) => void;
  onRefresh: () => void;
  onStartChat: (prompt: string, mode: WorkspaceAskMode) => void;
  onOpenSecrets: () => void;
  onServiceAction: (action: 'open_tools' | 'pull_notes' | 'open_studio') => void;
}

const SERVICE_ICONS: Record<string, typeof Home> = {
  homehub: Home,
  esphome: Wrench,
  bible: BookOpen,
  notes_nextcloud: FileText,
  studio: Palette,
  rag_trainer: Sparkles,
  ops_logs: Server,
  household: Activity,
};

function jobTone(state: string): string {
  const s = (state || '').toLowerCase();
  if (s === 'done' || s === 'completed') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
  if (s === 'running' || s === 'requested') return 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30';
  if (s === 'failed' || s === 'error') return 'bg-rose-500/15 text-rose-300 border-rose-500/30';
  return 'bg-white/5 text-slate-300 border-white/10';
}

export default function WorkspaceIntegrationsPanel({
  workspaceId,
  snapshot,
  loading,
  selectedModel,
  onSelectModel,
  onRefresh,
  onStartChat,
  onOpenSecrets,
  onServiceAction,
}: WorkspaceIntegrationsPanelProps) {
  const [expandedJob, setExpandedJob] = useState<string | null>(null);
  const [jobEvents, setJobEvents] = useState<
    Record<string, Array<{ sequence?: number; type?: string; summary?: string }>>
  >({});
  const [loadingJob, setLoadingJob] = useState<string | null>(null);

  const toggleJob = async (jobId: string) => {
    if (expandedJob === jobId) {
      setExpandedJob(null);
      return;
    }
    setExpandedJob(jobId);
    if (jobEvents[jobId]) return;
    setLoadingJob(jobId);
    try {
      const detail = await api.getWorkspaceCuratorJob(workspaceId, jobId);
      setJobEvents((prev) => ({ ...prev, [jobId]: detail.recent_events ?? [] }));
    } catch {
      setJobEvents((prev) => ({ ...prev, [jobId]: [] }));
    } finally {
      setLoadingJob(null);
    }
  };

  const handleServiceClick = (svc: WorkspaceServiceCard) => {
    if (svc.action) {
      onServiceAction(svc.action);
      return;
    }
    if (svc.prompt) {
      onStartChat(svc.prompt, svc.default_mode || 'auto');
    }
  };

  const gpu = snapshot?.alpaca.gpu;
  const vramPct =
    gpu?.vram_used_mb && gpu?.vram_total_mb
      ? Math.min(100, Math.round((gpu.vram_used_mb / gpu.vram_total_mb) * 100))
      : null;

  const jobs =
    snapshot?.curator.workspace_jobs && snapshot.curator.workspace_jobs.length > 0
      ? snapshot.curator.workspace_jobs
      : snapshot?.curator.jobs ?? [];

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="ws-integrations-panel">
      <div className="flex items-center justify-between gap-2 border-b border-white/10 px-3 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <Cpu size={14} className="text-indigo-400 shrink-0" />
          <span className="text-xs font-semibold text-slate-200 truncate">Alpaca &amp; SharedLLM Hub</span>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          aria-label="Refresh integrations"
          className="inline-flex min-h-8 min-w-8 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10 hover:text-white disabled:opacity-40"
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>

      <div className="custom-scrollbar flex-1 overflow-y-auto p-3 space-y-4">
        {loading && !snapshot ? (
          <div className="flex items-center justify-center py-8 text-xs text-slate-400 gap-2">
            <Loader2 size={14} className="animate-spin" /> Loading Alpaca &amp; services...
          </div>
        ) : (
          <>
            {/* 1. Alpaca Local Inference Engine */}
            <section className="rounded-xl border border-white/10 bg-black/30 p-3 space-y-2.5" data-testid="ws-alpaca-card">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-white">Alpaca Local Engine</span>
                <span
                  className={cn(
                    'rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider',
                    snapshot?.alpaca.status === 'online'
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : 'border-slate-500/35 bg-slate-500/15 text-slate-300',
                  )}
                >
                  {snapshot?.alpaca.status ?? 'offline'}
                </span>
              </div>

              {gpu && (
                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[11px] text-slate-400">
                    <span className="truncate">{gpu.name || 'Local GPU'}</span>
                    {gpu.vram_used_mb != null && gpu.vram_total_mb != null && (
                      <span className="font-mono text-[10px] text-slate-300 shrink-0">
                        {(gpu.vram_used_mb / 1024).toFixed(1)} / {(gpu.vram_total_mb / 1024).toFixed(1)} GiB
                      </span>
                    )}
                  </div>
                  {vramPct !== null && (
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/10">
                      <div
                        className="h-full rounded-full bg-indigo-500 transition-all"
                        style={{ width: `${vramPct}%` }}
                      />
                    </div>
                  )}
                </div>
              )}

              <div className="space-y-1">
                <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400" htmlFor="ws-alpaca-model">
                  Chat Model Override
                </label>
                <select
                  id="ws-alpaca-model"
                  value={selectedModel}
                  onChange={(e) => onSelectModel(e.target.value)}
                  data-testid="ws-alpaca-model-select"
                  className="w-full min-h-9 rounded-lg border border-white/10 bg-[#0a0e1a] px-2.5 text-xs text-slate-100 outline-none focus:border-indigo-500"
                >
                  <option value="">Auto (Default Jarvis Model)</option>
                  {(snapshot?.alpaca.models ?? []).map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.id}
                      {m.loaded ? ' (Loaded)' : ''}
                    </option>
                  ))}
                </select>
              </div>
            </section>

            {/* 2. Alpaca Curator & Zero-Secret Auth-Broker */}
            <section className="rounded-xl border border-white/10 bg-black/30 p-3 space-y-2.5" data-testid="ws-curator-card">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                  {snapshot?.curator.enabled_for_workspace ? (
                    <ShieldCheck size={14} className="text-emerald-400" />
                  ) : (
                    <Lock size={14} className="text-amber-400" />
                  )}
                  <span>Alpaca Curator</span>
                </div>
                <button
                  type="button"
                  onClick={onOpenSecrets}
                  className="text-[10px] font-semibold text-indigo-300 hover:text-indigo-200"
                >
                  Privacy
                </button>
              </div>

              <p className="text-[11px] leading-snug text-slate-400">
                {snapshot?.curator.enabled_for_workspace ? (
                  <>
                    <span className="font-semibold text-emerald-300">Zero-Secret Auth-Broker ready</span> for{' '}
                    <code className="text-slate-200">{snapshot.curator.worktree}</code>. Hosted models run tests &amp;
                    pushes without seeing secrets.
                  </>
                ) : (
                  <>
                    Workspace is <strong className="text-amber-300">Private (100% local)</strong>. Opt into{' '}
                    <strong className="text-slate-200">Dev</strong> in Privacy settings to offload non-private jobs.
                  </>
                )}
              </p>

              {snapshot?.curator.enabled_for_workspace && (
                <button
                  type="button"
                  onClick={() =>
                    onStartChat('Implement and verify (with tests) the following non-private task: ', 'curator')
                  }
                  data-testid="ws-curator-new-job-btn"
                  className="w-full min-h-9 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 transition-colors"
                >
                  + Send Non-Private Job to Curator
                </button>
              )}

              {jobs.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    Recent Curator Jobs
                  </div>
                  {jobs.slice(0, 5).map((job) => {
                    const isOpen = expandedJob === job.id;
                    return (
                      <div key={job.id} className="rounded-lg border border-white/10 bg-[#0a0e1a]/80">
                        <button
                          type="button"
                          onClick={() => void toggleJob(job.id)}
                          className="flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left text-[11px] hover:bg-white/5"
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            {isOpen ? (
                              <ChevronDown size={12} className="text-slate-400 shrink-0" />
                            ) : (
                              <ChevronRight size={12} className="text-slate-400 shrink-0" />
                            )}
                            <span className="font-mono text-slate-200 truncate">{job.id}</span>
                          </div>
                          <span className={cn('shrink-0 rounded-full border px-1.5 py-0.5 text-[9px] font-bold uppercase', jobTone(job.state))}>
                            {job.state}
                          </span>
                        </button>
                        {isOpen && (
                          <div className="border-t border-white/10 px-2.5 py-2 text-[10px] text-slate-400 space-y-1">
                            {job.model && (
                              <div>
                                Model: <span className="font-mono text-slate-300">{job.model}</span>
                              </div>
                            )}
                            {loadingJob === job.id ? (
                              <div className="flex items-center gap-1 text-slate-500">
                                <Loader2 size={11} className="animate-spin" /> Loading events...
                              </div>
                            ) : (jobEvents[job.id] ?? []).length > 0 ? (
                              <ul className="space-y-0.5 font-mono text-[10px] text-slate-400">
                                {(jobEvents[job.id] ?? []).slice(-4).map((ev, i) => (
                                  <li key={i} className="truncate">
                                    #{ev.sequence} {ev.type}: {ev.summary}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <div className="text-slate-500">No recent events recorded.</div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* 3. SharedLLM Services Hub */}
            <section className="space-y-2" data-testid="ws-sharedllm-services">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 px-0.5">
                SharedLLM Services
              </div>
              <div className="space-y-1.5">
                {(snapshot?.services ?? []).map((svc) => {
                  const Icon = SERVICE_ICONS[svc.id] ?? Activity;
                  return (
                    <div
                      key={svc.id}
                      className="flex items-start justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.03] p-2.5 hover:bg-white/[0.06] transition-colors"
                    >
                      <button
                        type="button"
                        onClick={() => handleServiceClick(svc)}
                        className="flex flex-1 min-w-0 items-start gap-2.5 text-left"
                      >
                        <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-300">
                          <Icon size={14} />
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="text-xs font-semibold text-slate-100 truncate">{svc.name}</span>
                            <span
                              className={cn(
                                'h-1.5 w-1.5 shrink-0 rounded-full',
                                svc.status === 'online' ? 'bg-emerald-400' : 'bg-slate-500',
                              )}
                              title={svc.status}
                            />
                          </div>
                          <p className="mt-0.5 text-[11px] leading-snug text-slate-400">{svc.description}</p>
                        </div>
                      </button>
                      {svc.route && (
                        <a
                          href={svc.route}
                          title={`Open ${svc.name}`}
                          aria-label={`Open ${svc.name}`}
                          className="shrink-0 p-1.5 text-slate-500 hover:text-indigo-300"
                        >
                          <ExternalLink size={13} />
                        </a>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
