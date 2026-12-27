import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import {
  Bot,
  ChevronDown,
  Clock3,
  ExternalLink,
  Loader2,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  CuratorConfirmation,
  CuratorDelivery,
  CuratorModelCandidate,
  CuratorOperatorMessage,
  CuratorOperatorSession,
} from '../types/curator';
import { errorText } from '../lib/errorText';

const DELIVERY_OPTIONS: { value: CuratorDelivery; label: string }[] = [
  { value: 'queue', label: 'Queue' },
  { value: 'steer', label: 'Steer' },
  { value: 'follow_up', label: 'Follow up' },
];

function fmtTime(ts?: number): string {
  if (!ts) return '';
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return '';
  }
}

function shortId(value: unknown, max = 16): string {
  const s = String(value ?? '');
  if (s.length <= max) return s;
  return `${s.slice(0, max - 3)}...`;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function asArray<T = unknown>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

function statusTone(status: string): string {
  const s = status.toLowerCase();
  if (s.includes('done') || s.includes('complete') || s.includes('pass') || s.includes('approved')) return 'text-emerald-300 bg-emerald-500/10 border-emerald-500/20';
  if (s.includes('fail') || s.includes('error') || s.includes('reject') || s.includes('cancel')) return 'text-red-300 bg-red-500/10 border-red-500/20';
  if (s.includes('run') || s.includes('progress') || s.includes('pending') || s.includes('wait')) return 'text-amber-300 bg-amber-500/10 border-amber-500/20';
  return 'text-slate-300 bg-white/5 border-white/10';
}

/** Delivery modes the Curator harness accepts for a job session message. */
const JOB_DELIVERY_OPTIONS: { value: CuratorDelivery; label: string }[] = [
  { value: 'queue', label: 'Queue' },
  { value: 'steer', label: 'Steer' },
];

const TERMINAL_JOB_STATE_MARKERS = [
  'done', 'complete', 'success', 'fail', 'error', 'cancel', 'abort', 'stop', 'reject', 'skip',
];

/** A job counts as "active" (for the provider summary) unless its state is terminal. */
function isTerminalJobState(state: string): boolean {
  const s = state.trim().toLowerCase();
  if (!s) return false;
  return TERMINAL_JOB_STATE_MARKERS.some((marker) => s.includes(marker));
}

function jobModel(job: Record<string, unknown>): string {
  for (const key of ['resolved_model', 'model']) {
    const value = job[key];
    if (value !== undefined && value !== null && String(value).trim()) return String(value).trim();
  }
  return '';
}

/**
 * Provider for a job record. An explicit provider field wins; otherwise the
 * model-id prefix before the first "/" is used (e.g. "vendor/model" ->
 * "vendor"). Provider names are never hardcoded or guessed here.
 */
function jobProvider(job: Record<string, unknown>): string {
  for (const key of ['model_provider_id', 'provider', 'resolved_provider']) {
    const value = job[key];
    if (value !== undefined && value !== null && String(value).trim()) return String(value).trim();
  }
  const model = jobModel(job);
  const slash = model.indexOf('/');
  if (slash > 0) return model.slice(0, slash);
  return '';
}

/** Last path segment of a worktree path (jobs store full worktree paths). */
function worktreeBasename(value: unknown): string {
  const s = String(value ?? '').trim();
  if (!s) return '';
  const segments = s.split('/').filter(Boolean);
  return segments.length ? segments[segments.length - 1] : s;
}

function firstPresent(job: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const value = job[key];
    if (value !== undefined && value !== null && String(value).trim() !== '') return String(value).trim();
  }
  return '';
}

function jobCommitCount(job: Record<string, unknown>): string {
  const commits = job.commits;
  if (Array.isArray(commits)) return String(commits.length);
  return firstPresent(job, ['commit_count', 'commits']);
}

/** Epoch seconds from a timestamp field that may be seconds or milliseconds. */
function epochSeconds(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return n > 1e12 ? n / 1000 : n;
}

function fmtDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

/** Elapsed/run time: explicit duration field, else start -> finish (or start -> now). */
function jobElapsed(job: Record<string, unknown>, nowSec: number): string {
  for (const key of ['elapsed_seconds', 'run_time_seconds', 'duration_seconds']) {
    const value = job[key];
    if (value !== undefined && value !== null && Number.isFinite(Number(value))) return fmtDuration(Number(value));
  }
  const start = epochSeconds(job.started_at ?? job.created_at);
  if (!start) return '';
  const end = epochSeconds(job.finished_at ?? job.ended_at ?? job.completed_at) || nowSec;
  return fmtDuration(end - start);
}

/**
 * The gateway answers confirm-policy tool calls with 409
 * {"error": "confirmation_required", "confirmation": {...}}. Recognize that
 * shape so the UI can point at the Confirmations panel instead of a raw
 * status-code message. Returns the pending confirmation id when present.
 */
function confirmationRequiredGate(err: unknown): { id: string } | null {
  const response = (err as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  if (response?.status !== 409) return null;
  const detail = response.data?.detail;
  if (!detail || typeof detail !== 'object') return null;
  const record = detail as { error?: string; confirmation?: { id?: string } };
  if (record.error !== 'confirmation_required') return null;
  return { id: String(record.confirmation?.id ?? '') };
}

function MessageBubble({ message }: { message: CuratorOperatorMessage }) {
  const isUser = message.role === 'user';
  const meta = message.meta || {};
  return (
    <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
      <div className={`max-w-[92%] md:max-w-[78%] rounded-2xl border px-4 py-3 ${isUser ? 'bg-indigo-600/20 border-indigo-500/30 text-slate-100' : 'bg-white/5 border-white/10 text-slate-200'}`}>
        <div className="flex items-center gap-2 text-xs uppercase tracking-widest text-slate-500 mb-2">
          <span>{isUser ? 'You' : 'Operator'}</span>
          {message.delivery ? <span className="px-1.5 py-0.5 rounded bg-black/20 border border-white/10">{message.delivery}</span> : null}
          {message.ts ? <span>{fmtTime(message.ts)}</span> : null}
        </div>
        <div className="whitespace-pre-wrap break-words text-sm leading-relaxed">{message.content}</div>
        {!isUser && (meta.resolved_model || meta.resolved_provider || meta.selection_reason) ? (
          <div className="mt-3 flex flex-wrap gap-2 text-xs text-slate-400">
            {meta.resolved_model ? <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">Model: {String(meta.resolved_model)}</span> : null}
            {meta.resolved_provider ? <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">Provider: {String(meta.resolved_provider)}</span> : null}
            {meta.selection_reason ? <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">Reason: {String(meta.selection_reason)}</span> : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ConfirmationCard({
  confirmation,
  onDecide,
  busy,
}: {
  confirmation: CuratorConfirmation;
  onDecide: (id: string, decision: 'approved' | 'rejected', note: string) => void;
  busy: boolean;
}) {
  const [note, setNote] = useState('');
  const pending = confirmation.status === 'pending';
  let parsedArgs: unknown;
  try {
    parsedArgs = confirmation.args_json ? JSON.parse(confirmation.args_json) : {};
  } catch {
    parsedArgs = confirmation.args_json || {};
  }
  return (
    <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <ShieldAlert size={16} className={pending ? 'text-amber-300' : 'text-slate-400'} />
            <p className="text-sm font-bold text-white break-all">{confirmation.tool_name}</p>
          </div>
          <p className="text-xs text-slate-500 mt-1">Confirmation {confirmation.id}</p>
        </div>
        <span className={`px-2 py-1 rounded-full text-xs font-black uppercase tracking-widest border ${statusTone(String(confirmation.status))}`}>
          {confirmation.status}
        </span>
      </div>
      <pre className="text-xs text-slate-300 bg-black/30 border border-white/5 rounded-xl p-3 overflow-auto max-h-40 whitespace-pre-wrap break-words">{JSON.stringify(parsedArgs, null, 2)}</pre>
      {confirmation.reason ? <p className="text-xs text-slate-400">Reason: {confirmation.reason}</p> : null}
      {pending ? (
        <div className="space-y-2">
          <label htmlFor={`curator-confirmation-note-${confirmation.id}`} className="block text-xs font-black uppercase tracking-widest text-slate-500">Decision note (optional)</label>
          <input
            id={`curator-confirmation-note-${confirmation.id}`}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-base text-white placeholder:text-slate-600 focus:outline-none focus:border-indigo-500/40"
            placeholder="Why you approved or rejected this action"
            aria-label="Decision note"
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => onDecide(confirmation.id, 'approved', note)}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-xl min-h-11 bg-emerald-600/20 border border-emerald-500/30 text-emerald-200 text-sm font-bold disabled:opacity-50"
            >
              <ShieldCheck size={14} /> Approve
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onDecide(confirmation.id, 'rejected', note)}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-xl min-h-11 bg-red-600/20 border border-red-500/30 text-red-200 text-sm font-bold disabled:opacity-50"
            >
              <XCircle size={14} /> Reject
            </button>
          </div>
        </div>
      ) : (
        <div className="text-xs text-slate-400 space-y-1">
          {confirmation.decided_by ? <p>Decided by: {confirmation.decided_by}</p> : null}
          {confirmation.decided_at ? <p>Decided at: {fmtTime(confirmation.decided_at)}</p> : null}
          {confirmation.decision_note ? <p>Note: {confirmation.decision_note}</p> : null}
        </div>
      )}
    </div>
  );
}

export default function Curator() {
  const queryClient = useQueryClient();
  const [selectedSessionId, setSelectedSessionId] = useState('');
  const [messageText, setMessageText] = useState('');
  const [delivery, setDelivery] = useState<CuratorDelivery>('queue');
  const [jobIdInput, setJobIdInput] = useState('');
  const [selectedJobId, setSelectedJobId] = useState('');
  const [jobInspect, setJobInspect] = useState<Record<string, unknown> | null>(null);
  const [jobEvents, setJobEvents] = useState<Array<Record<string, unknown>>>([]);
  const [jobProgress, setJobProgress] = useState<Record<string, unknown> | null>(null);
  const [jobBusy, setJobBusy] = useState(false);
  const [jobMessageText, setJobMessageText] = useState('');
  const [jobDelivery, setJobDelivery] = useState<CuratorDelivery>('queue');
  const [jobActionBusy, setJobActionBusy] = useState(false);
  const [cancelConfirmationId, setCancelConfirmationId] = useState('');
  const [nowTick, setNowTick] = useState(() => Date.now());
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  // Keep elapsed/run-time labels on job cards honest while jobs run.
  useEffect(() => {
    const id = window.setInterval(() => setNowTick(Date.now()), 30000);
    return () => window.clearInterval(id);
  }, []);

  const sessionQuery = useQuery({
    queryKey: ['curator-operator-session'],
    queryFn: () => api.getCuratorOperatorSession(),
  });

  const sessionsQuery = useQuery({
    queryKey: ['curator-operator-chats'],
    queryFn: () => api.listCuratorOperatorChats(50),
  });

  const activeSessionId = selectedSessionId || sessionQuery.data?.session?.id || '';

  const messagesQuery = useQuery({
    queryKey: ['curator-operator-messages', activeSessionId],
    queryFn: () => api.listCuratorOperatorMessages(activeSessionId, { limit: 100 }),
    enabled: Boolean(activeSessionId),
    refetchInterval: 10000,
  });

  const modelsQuery = useQuery({
    queryKey: ['curator-operator-models', activeSessionId],
    queryFn: () => api.getCuratorOperatorModels(activeSessionId),
    enabled: Boolean(activeSessionId),
  });

  const confirmationsQuery = useQuery({
    queryKey: ['curator-operator-confirmations'],
    queryFn: () => api.listCuratorOperatorConfirmations(''),
    refetchInterval: 15000,
  });

  const toolsQuery = useQuery({
    queryKey: ['curator-operator-tools'],
    queryFn: () => api.listCuratorOperatorTools(),
  });

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ block: 'end' });
  }, [messagesQuery.data?.messages?.length]);

  const activeSession: CuratorOperatorSession | undefined = useMemo(() => {
    const sessions = sessionsQuery.data?.chats || [];
    return sessions.find((s) => s.id === activeSessionId) || sessionQuery.data?.session;
  }, [sessionsQuery.data, sessionQuery.data, activeSessionId]);

  const sendMutation = useMutation({
    mutationFn: async () => {
      const content = messageText.trim();
      if (!activeSessionId || !content) throw new Error('Message is empty');
      await api.sendCuratorOperatorMessage(activeSessionId, { content, delivery });
      // Generate an operator response from current history (prompt empty avoids double-append).
      const turn = await api.runCuratorOperatorTurn({ session_id: activeSessionId, prompt: '' });
      return turn;
    },
    onSuccess: () => {
      setMessageText('');
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-messages', activeSessionId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-models', activeSessionId] });
    },
    onError: (err) => {
      // The message may have been posted even if turn failed; refresh.
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-messages', activeSessionId] });
      // A 409 confirmation_required from the turn must surface in the
      // Confirmations panel immediately instead of waiting for the poll.
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-confirmations'] });
      const gate = confirmationRequiredGate(err);
      toast.error(
        gate
          ? 'Confirmation required before the operator can continue - review it under Confirmations.'
          : errorText(err, 'Could not send message'),
      );
    },
  });

  const overrideMutation = useMutation({
    mutationFn: (model: CuratorModelCandidate) =>
      api.setCuratorOperatorModelOverride({
        session_id: activeSessionId,
        model: model.name,
        provider: model.provider,
      }),
    onSuccess: () => {
      toast.success('Model override updated');
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-models', activeSessionId] });
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-session'] });
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-chats'] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not set model override')),
  });

  const decisionMutation = useMutation({
    mutationFn: ({ id, decision, note }: { id: string; decision: 'approved' | 'rejected'; note: string }) =>
      api.decideCuratorOperatorConfirmation(id, { decision, note: note || undefined }),
    onSuccess: (_data, vars) => {
      toast.success(vars.decision === 'approved' ? 'Confirmation approved' : 'Confirmation rejected');
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-confirmations'] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not record decision')),
  });

  async function loadJob(jobId: string) {
    const clean = jobId.trim();
    if (!clean) return;
    setJobBusy(true);
    setSelectedJobId(clean);
    // Per-job composer and cancel-confirmation state belong to the previous job.
    setJobMessageText('');
    setCancelConfirmationId('');
    try {
      const [inspectRes, eventsRes, progressRes] = await Promise.all([
        api.callCuratorOperatorTool('curator.inspect_job', { args: { job_id: clean }, session_id: activeSessionId }),
        api.callCuratorOperatorTool('curator.read_events', { args: { job_id: clean, limit: 50 }, session_id: activeSessionId }),
        api.callCuratorOperatorTool('curator.read_progress', { args: { job_id: clean }, session_id: activeSessionId }),
      ]);
      setJobInspect(asRecord(inspectRes.data));
      const evData = asRecord(eventsRes.data);
      setJobEvents(asArray<Record<string, unknown>>(evData.events || evData.items || evData.recent_events || []));
      setJobProgress(asRecord(progressRes.data));
    } catch (err) {
      toast.error(errorText(err, 'Could not load job details'));
      setJobInspect(null);
      setJobEvents([]);
      setJobProgress(null);
    } finally {
      setJobBusy(false);
    }
  }

  async function loadJobsList() {
    setJobBusy(true);
    try {
      const res = await api.callCuratorOperatorTool('curator.list_jobs', { args: { limit: 20 }, session_id: activeSessionId });
      const data = asRecord(res.data);
      const jobs = asArray<Record<string, unknown>>(data.jobs || data.items || []);
      if (jobs.length === 0) {
        toast('No jobs returned.', { icon: 'i' });
      } else {
        // Show the first job automatically and keep the list in inspect state.
        setJobInspect({ jobs });
        const first = String(asRecord(jobs[0]).job_id || asRecord(jobs[0]).id || '');
        if (first) {
          setJobIdInput(first);
        }
      }
    } catch (err) {
      toast.error(errorText(err, 'Could not list jobs'));
    } finally {
      setJobBusy(false);
    }
  }

  /** Inject a message into the selected job's agent session (curator.send_session_message). */
  async function sendJobMessage() {
    const text = jobMessageText.trim();
    if (!selectedJobId || !text || jobActionBusy) return;
    const sessionId = firstPresent(inspectedJob, ['session_id', 'sessionId', 'agent_session_id']);
    const worktree = firstPresent(inspectedJob, ['worktree']);
    if (!sessionId || !worktree) {
      toast.error('This job record has no session_id/worktree; reload the job before sending.');
      return;
    }
    setJobActionBusy(true);
    try {
      const res = await api.callCuratorOperatorTool('curator.send_session_message', {
        args: { session_id: sessionId, worktree, text, delivery: jobDelivery },
        session_id: activeSessionId,
      });
      if (res && res.ok === false) {
        throw new Error(firstPresent(asRecord(res.data), ['error']) || 'Curator returned an error');
      }
      setJobMessageText('');
      toast.success('Message delivered to the job session');
    } catch (err) {
      toast.error(errorText(err, 'Could not send message to the job session'));
    } finally {
      setJobActionBusy(false);
    }
  }

  /**
   * Cancel the selected job (curator.cancel_job). The tool is confirm-policy:
   * the first call creates a pending confirmation and answers 409, so catch
   * that, refresh the Confirmations panel, and allow a retry with the
   * confirmation id once a human has approved it.
   */
  async function cancelJob() {
    if (!selectedJobId || jobActionBusy) return;
    setJobActionBusy(true);
    try {
      const args: Record<string, unknown> = { job_id: selectedJobId };
      if (cancelConfirmationId) args.confirmation_id = cancelConfirmationId;
      const res = await api.callCuratorOperatorTool('curator.cancel_job', { args, session_id: activeSessionId });
      if (res && res.ok === false) {
        throw new Error(firstPresent(asRecord(res.data), ['error']) || 'Curator returned an error');
      }
      toast.success('Cancel requested');
      setCancelConfirmationId('');
      void queryClient.invalidateQueries({ queryKey: ['curator-operator-confirmations'] });
      void loadJob(selectedJobId);
    } catch (err) {
      const gate = confirmationRequiredGate(err);
      if (gate) {
        if (gate.id) setCancelConfirmationId(gate.id);
        toast('Cancel job needs confirmation - approve it under Confirmations, then retry.', { icon: '!' });
        void queryClient.invalidateQueries({ queryKey: ['curator-operator-confirmations'] });
      } else {
        toast.error(errorText(err, 'Could not cancel job'));
      }
    } finally {
      setJobActionBusy(false);
    }
  }

  const messages = messagesQuery.data?.messages || [];
  const models = modelsQuery.data?.eligible || [];
  const confirmations = confirmationsQuery.data?.confirmations || [];
  const pendingConfirmations = confirmations.filter((c) => c.status === 'pending');
  const selectedModel = activeSession?.model_override || modelsQuery.data?.resolved || '';

  const jobsFromInspect = asArray<Record<string, unknown>>(asRecord(jobInspect).jobs);
  const inspectedJob = asRecord(asRecord(jobInspect).job || (jobsFromInspect.length ? null : jobInspect));
  const progressJob = asRecord(asRecord(jobProgress).job || jobProgress);

  const nowSec = Math.floor(nowTick / 1000);

  // Active-by-provider summary for the jobs list. Providers are read from the
  // job records themselves (explicit field or model-id prefix); nothing here
  // hardcodes a provider or model name.
  const providerSummary = (() => {
    const counts = new Map<string, number>();
    for (const job of jobsFromInspect) {
      if (isTerminalJobState(String(job.state || job.status || ''))) continue;
      const provider = jobProvider(job) || 'unknown';
      counts.set(provider, (counts.get(provider) || 0) + 1);
    }
    return [...counts.entries()]
      .map(([provider, count]) => ({ provider, count }))
      .sort((a, b) => b.count - a.count || a.provider.localeCompare(b.provider));
  })();

  return (
    <div className="space-y-6 animate-in fade-in duration-500">
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-xs font-black uppercase tracking-widest text-indigo-300/80">Admin / Curator</p>
          <h1 className="text-3xl font-bold text-white mt-1">Curator Operator</h1>
          <p className="text-slate-400 mt-2 max-w-3xl">
            Chat with the Curator Operator, choose from live eligible models, review confirmation-gated actions, and inspect job progress.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/admin" className="inline-flex min-h-[44px] items-center px-3 py-3 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10">Back to Admin</Link>
          <button
            type="button"
            onClick={() => {
              void queryClient.invalidateQueries({ queryKey: ['curator-operator-session'] });
              void queryClient.invalidateQueries({ queryKey: ['curator-operator-chats'] });
              void queryClient.invalidateQueries({ queryKey: ['curator-operator-messages', activeSessionId] });
              void queryClient.invalidateQueries({ queryKey: ['curator-operator-models', activeSessionId] });
              void queryClient.invalidateQueries({ queryKey: ['curator-operator-confirmations'] });
            }}
            className="inline-flex items-center gap-2 px-3 py-3 rounded-xl bg-white/5 border border-white/10 text-sm text-slate-200 hover:bg-white/10 min-h-[44px]"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-[1.1fr_0.9fr] gap-6">
        <section className="glass-panel p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-bold text-white flex items-center gap-2"><MessageSquare size={18} className="text-indigo-300" /> Operator chat</h2>
              <p className="text-xs text-slate-500 mt-1">Session: {activeSessionId || 'loading...'} {activeSession?.title ? `(${activeSession.title})` : ''}</p>
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="curator-operator-session" className="text-xs font-black uppercase tracking-widest text-slate-500">Session</label>
              <select
                id="curator-operator-session"
                value={activeSessionId}
                onChange={(e) => setSelectedSessionId(e.target.value)}
                className="bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-base text-white max-w-[260px]"
              >
                {(sessionsQuery.data?.chats || []).map((s) => (
                  <option key={s.id} value={s.id}>{shortId(s.id, 24)}{s.title ? ` - ${s.title}` : ''}</option>
                ))}
                {activeSessionId && !(sessionsQuery.data?.chats || []).some((s) => s.id === activeSessionId) ? (
                  <option value={activeSessionId}>{shortId(activeSessionId, 24)}</option>
                ) : null}
              </select>
            </div>
          </div>

          <div className="rounded-2xl border border-white/10 bg-black/20 p-4 min-h-[320px] max-h-[56vh] overflow-y-auto space-y-4">
            {messagesQuery.isLoading ? (
              <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 size={16} className="animate-spin" /> Loading messages...</div>
            ) : messages.length === 0 ? (
              <div className="text-sm text-slate-500">No messages yet. Send a message to start the operator session.</div>
            ) : (
              messages.map((m) => <MessageBubble key={m.id} message={m} />)
            )}
            <div ref={messagesEndRef} />
          </div>

          <div className="space-y-3">
            <div className="flex flex-wrap gap-3 items-end">
              <div className="flex-1 min-w-[220px]">
                <label htmlFor="curator-operator-message" className="block text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Message</label>
                <textarea
                  id="curator-operator-message"
                  value={messageText}
                  onChange={(e) => setMessageText(e.target.value)}
                  rows={4}
                  placeholder="Describe what you want the Curator Operator to do..."
                  className="w-full bg-black/20 border border-white/10 rounded-2xl px-4 py-3 text-base text-white placeholder:text-slate-600 focus:outline-none focus:border-indigo-500/40"
                />
              </div>
              <div className="w-full sm:w-44">
                <label htmlFor="curator-operator-delivery" className="block text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Delivery mode</label>
                <select
                  id="curator-operator-delivery"
                  value={delivery}
                  onChange={(e) => setDelivery(e.target.value as CuratorDelivery)}
                  className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-3 text-base text-white"
                >
                  {DELIVERY_OPTIONS.map((opt) => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
                </select>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                disabled={sendMutation.isPending || !messageText.trim() || !activeSessionId}
                onClick={() => sendMutation.mutate()}
                className="inline-flex items-center gap-2 px-4 py-3 rounded-xl min-h-[44px] bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-sm disabled:opacity-50"
              >
                {sendMutation.isPending ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />}
                Send message
              </button>
              <p className="text-xs text-slate-500">Sends via the operator messages API, then runs an operator turn.</p>
            </div>
          </div>
        </section>

        <section className="space-y-6">
          <div className="glass-panel p-5 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-bold text-white flex items-center gap-2"><Bot size={18} className="text-indigo-300" /> Live model selector</h2>
                <p className="text-xs text-slate-500 mt-1">Models come from the live operator catalog. No hardcoded model IDs.</p>
              </div>
              {modelsQuery.isLoading ? <Loader2 size={16} className="animate-spin text-slate-400" /> : null}
            </div>

            <div className="rounded-xl border border-white/10 bg-black/20 p-3 text-sm text-slate-300 space-y-1">
              <p><span className="text-slate-500">Resolved model:</span> {modelsQuery.data?.resolved || 'none'}</p>
              <p><span className="text-slate-500">Selection reason:</span> {modelsQuery.data?.selection_reason || 'unknown'}</p>
              <p><span className="text-slate-500">Session override:</span> {activeSession?.model_override || 'none'}</p>
            </div>

            <div className="space-y-2 max-h-[280px] overflow-y-auto pr-1">
              {models.length === 0 && !modelsQuery.isLoading ? (
                <p className="text-sm text-slate-500">No eligible models reported.</p>
              ) : models.map((model) => {
                const active = selectedModel === model.name;
                return (
                  <button
                    key={`${model.provider}:${model.name}`}
                    type="button"
                    disabled={overrideMutation.isPending || !activeSessionId}
                    onClick={() => overrideMutation.mutate(model)}
                    className={`w-full text-left rounded-xl border px-3 py-3 transition-colors ${active ? 'bg-indigo-600/15 border-indigo-500/40' : 'bg-black/20 border-white/10 hover:bg-white/5'}`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-bold text-white break-all">{model.name}</p>
                        <p className="text-xs text-slate-400 mt-1">{model.provider} {model.privacy ? `| ${model.privacy}` : ''}</p>
                      </div>
                      {active ? <span className="text-xs font-black uppercase tracking-widest text-indigo-300">Active</span> : null}
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-400">
                      <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">health: {model.health || 'unknown'}</span>
                      <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">tools: {model.tool_calling ? 'yes' : 'no'}</span>
                      <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">context: {model.context_window || 0}</span>
                      {model.latency_ms !== null && model.latency_ms !== undefined ? <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">latency: {model.latency_ms}ms</span> : null}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="glass-panel p-5 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-bold text-white flex items-center gap-2"><ShieldAlert size={18} className="text-amber-300" /> Confirmations</h2>
                <p className="text-xs text-slate-500 mt-1">Human approval for gated tool actions.</p>
              </div>
              <span className="text-xs text-slate-400">{pendingConfirmations.length} pending</span>
            </div>
            <div className="space-y-3 max-h-[360px] overflow-y-auto pr-1">
              {confirmations.length === 0 ? (
                <p className="text-sm text-slate-500">No confirmation records.</p>
              ) : confirmations.map((c) => (
                <ConfirmationCard
                  key={c.id}
                  confirmation={c}
                  busy={decisionMutation.isPending}
                  onDecide={(id, decision, note) => decisionMutation.mutate({ id, decision, note })}
                />
              ))}
            </div>
          </div>
        </section>
      </div>

      <section className="glass-panel p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-white flex items-center gap-2"><Clock3 size={18} className="text-indigo-300" /> Per-job view</h2>
            <p className="text-xs text-slate-500 mt-1">Inspect jobs, events, progress, and review status via Curator operator tools.</p>
          </div>
          <Link to="/workspaces" className="inline-flex items-center gap-2 text-sm text-indigo-300 hover:text-indigo-200 min-h-[44px] py-3">
            Open Workspaces <ExternalLink size={14} />
          </Link>
        </div>

        <div className="flex flex-col md:flex-row gap-3">
          <input
            value={jobIdInput}
            onChange={(e) => setJobIdInput(e.target.value)}
            placeholder="Job ID"
            aria-label="Job ID"
            className="min-h-11 flex-1 bg-black/20 border border-white/10 rounded-xl px-3 py-2.5 text-base text-white placeholder:text-slate-600"
          />
          <button
            type="button"
            disabled={jobBusy || !jobIdInput.trim()}
            onClick={() => void loadJob(jobIdInput)}
            className="inline-flex items-center justify-center gap-2 px-4 py-3 rounded-xl min-h-[44px] bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 font-bold text-sm disabled:opacity-50"
          >
            {jobBusy ? <Loader2 size={14} className="animate-spin" /> : <ChevronDown size={14} />} Load job
          </button>
          <button
            type="button"
            disabled={jobBusy}
            onClick={() => void loadJobsList()}
            className="inline-flex items-center justify-center gap-2 px-4 py-3 rounded-xl min-h-[44px] bg-white/5 border border-white/10 text-slate-200 font-bold text-sm disabled:opacity-50"
          >
            List jobs
          </button>
        </div>

        {jobsFromInspect.length > 0 ? (
          <div className="rounded-2xl border border-white/10 bg-black/20 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <p className="text-xs font-black uppercase tracking-widest text-slate-500">Jobs</p>
              {providerSummary.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                  <span className="font-black uppercase tracking-widest text-slate-500">Active by provider:</span>
                  {providerSummary.map((entry) => (
                    <span key={entry.provider} className="px-2 py-1 rounded-full bg-black/20 border border-white/10">
                      {entry.provider}: {entry.count}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
            <div className="grid gap-2 md:grid-cols-2">
              {jobsFromInspect.map((job, idx) => {
                const id = String(job.job_id || job.id || idx);
                const state = String(job.state || job.status || '');
                // The selected job's card is enriched with the full inspected record.
                const card = id === selectedJobId && Object.keys(inspectedJob).length > 0 ? { ...job, ...inspectedJob } : job;
                const provider = jobProvider(card);
                const model = jobModel(card);
                const harness = firstPresent(card, ['harness']);
                const worktree = worktreeBasename(card.worktree);
                const elapsed = jobElapsed(card, nowSec);
                const attempts = firstPresent(card, ['attempts', 'attempt_count', 'retries', 'retry_count']);
                const commits = jobCommitCount(card);
                const lane = firstPresent(card, ['lane']);
                const priority = firstPresent(card, ['priority']);
                const lanePriority =
                  [lane ? `lane ${lane}` : '', priority ? `priority ${priority}` : ''].filter(Boolean).join(' / ') || 'unknown';
                const waitReason = firstPresent(card, ['wait_reason', 'waiting_reason', 'blocked_reason']);
                const reviewStatus = firstPresent(card, ['review_status', 'review_verdict']);
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => { setJobIdInput(id); void loadJob(id); }}
                    className="text-left rounded-xl border border-white/10 bg-black/20 px-3 py-3 hover:bg-white/5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-bold text-white break-all">{id}</p>
                      {state ? <span className={`px-2 py-0.5 rounded-full text-xs font-black uppercase tracking-widest border ${statusTone(state)}`}>{state}</span> : null}
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className="px-2 py-0.5 rounded-full text-xs font-black uppercase tracking-wider bg-indigo-600/15 border border-indigo-500/30 text-indigo-200">
                        {provider || 'provider unknown'}
                      </span>
                      <span className="px-2 py-0.5 rounded-full text-xs bg-black/20 border border-white/10 text-slate-300 break-all">
                        model: {model || 'unknown'}
                      </span>
                      {harness ? (
                        <span className="px-2 py-0.5 rounded-full text-xs bg-black/20 border border-white/10 text-slate-300 break-all">
                          harness: {harness}
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-2 grid grid-cols-2 sm:grid-cols-3 gap-1 text-xs text-slate-400">
                      <span className="break-all">worktree: {worktree || 'unknown'}</span>
                      <span>elapsed: {elapsed || 'unknown'}</span>
                      <span>attempts: {attempts || 'unknown'}</span>
                      <span>commits: {commits || 'unknown'}</span>
                      <span className="break-all">{lanePriority}</span>
                      <span className="break-all">review: {reviewStatus || 'unknown'}</span>
                      <span className="col-span-2 sm:col-span-3 break-all">wait: {waitReason || 'unknown'}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-3">
            <p className="text-xs font-black uppercase tracking-widest text-slate-500">Job details</p>
            {selectedJobId ? <p className="text-xs text-slate-400 break-all">Selected: {selectedJobId}</p> : <p className="text-sm text-slate-500">No job selected.</p>}
            {inspectedJob && Object.keys(inspectedJob).length > 0 ? (
              <div className="space-y-2 text-sm">
                {['state', 'status', 'worktree', 'branch', 'resolved_provider', 'resolved_model', 'provider', 'model', 'review_status', 'review_verdict'].map((key) => {
                  const value = inspectedJob[key] ?? progressJob[key];
                  if (value === undefined || value === null || value === '') return null;
                  return (
                    <div key={key} className="flex items-start justify-between gap-3">
                      <span className="text-slate-500">{key}</span>
                      <span className="text-slate-200 text-right break-all">{String(value)}</span>
                    </div>
                  );
                })}
                {Object.keys(inspectedJob).length > 0 ? (
                  <details className="pt-2">
                    <summary className="cursor-pointer text-xs text-slate-400">Raw job JSON</summary>
                    <pre className="mt-2 text-xs text-slate-300 whitespace-pre-wrap break-words max-h-64 overflow-auto">{JSON.stringify(inspectedJob, null, 2)}</pre>
                  </details>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-3">
            <p className="text-xs font-black uppercase tracking-widest text-slate-500">Progress / review</p>
            {progressJob && Object.keys(progressJob).length > 0 ? (
              <>
                <div className="space-y-2 text-sm">
                  {['state', 'review_status', 'review_verdict', 'commit_sha', 'branch'].map((key) => {
                    const value = progressJob[key] ?? inspectedJob[key];
                    if (value === undefined || value === null || value === '') return null;
                    return (
                      <div key={key} className="flex items-start justify-between gap-3">
                        <span className="text-slate-500">{key}</span>
                        <span className="text-slate-200 text-right break-all">{String(value)}</span>
                      </div>
                    );
                  })}
                </div>
                <details>
                  <summary className="cursor-pointer text-xs text-slate-400">Raw progress JSON</summary>
                  <pre className="mt-2 text-xs text-slate-300 whitespace-pre-wrap break-words max-h-64 overflow-auto">{JSON.stringify(jobProgress, null, 2)}</pre>
                </details>
              </>
            ) : (
              <p className="text-sm text-slate-500">Load a job to see progress and review status.</p>
            )}
            {selectedJobId ? (
              <p className="text-xs text-slate-500">
                Workspace artifacts: open <Link to="/workspaces" className="text-indigo-300 hover:text-indigo-200 underline">Workspaces</Link> and use the Curator panel for the linked workspace.
              </p>
            ) : null}
          </div>

          <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-3">
            <p className="text-xs font-black uppercase tracking-widest text-slate-500">Event timeline</p>
            {jobEvents.length === 0 ? (
              <p className="text-sm text-slate-500">No events loaded.</p>
            ) : (
              <div className="space-y-2 max-h-[360px] overflow-y-auto pr-1">
                {jobEvents.map((ev, idx) => {
                  const seq = ev.sequence ?? ev.seq ?? idx;
                  const type = String(ev.type || ev.event_type || 'event');
                  const summary = String(ev.summary || ev.message || '');
                  return (
                    <div key={String(seq) + String(type) + String(idx)} className="rounded-xl border border-white/10 bg-black/20 px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-slate-200">{type}</span>
                        <span className="text-xs text-slate-500">#{String(seq)}</span>
                      </div>
                      {summary ? <p className="text-xs text-slate-400 mt-1 whitespace-pre-wrap break-words">{summary}</p> : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {selectedJobId ? (
          <div className="rounded-2xl border border-white/10 bg-black/20 p-4 space-y-3">
            <div>
              <p className="text-xs font-black uppercase tracking-widest text-slate-500">Job actions</p>
              <p className="text-xs text-slate-500 mt-1 break-all">Session messages and cancel for {selectedJobId}.</p>
            </div>
            <div className="flex flex-col md:flex-row gap-3 md:items-end">
              <div className="flex-1 w-full">
                <label htmlFor="curator-job-message" className="block text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Message to job session</label>
                <textarea
                  id="curator-job-message"
                  value={jobMessageText}
                  onChange={(e) => setJobMessageText(e.target.value)}
                  rows={3}
                  placeholder="Message to the job session..."
                  aria-label="Message to job session"
                  className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2 text-base text-white placeholder:text-slate-600 focus:outline-none focus:border-indigo-500/40"
                />
              </div>
              <div className="w-full md:w-40">
                <label htmlFor="curator-job-delivery" className="block text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Delivery</label>
                <select
                  id="curator-job-delivery"
                  value={jobDelivery}
                  onChange={(e) => setJobDelivery(e.target.value as CuratorDelivery)}
                  aria-label="Job delivery mode"
                  className="w-full bg-black/20 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white"
                >
                  {JOB_DELIVERY_OPTIONS.map((opt) => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
                </select>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                disabled={jobActionBusy || !jobMessageText.trim()}
                onClick={() => void sendJobMessage()}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl min-h-11 bg-indigo-600/20 border border-indigo-500/30 text-indigo-200 font-bold text-sm disabled:opacity-50"
              >
                {jobActionBusy ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />} Send to job
              </button>
              <button
                type="button"
                disabled={jobActionBusy}
                onClick={() => void cancelJob()}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl min-h-11 bg-red-600/15 border border-red-500/30 text-red-200 font-bold text-sm disabled:opacity-50"
              >
                {jobActionBusy ? <Loader2 size={14} className="animate-spin" /> : <XCircle size={14} />}
                {cancelConfirmationId ? 'Retry cancel (awaiting confirmation)' : 'Cancel job'}
              </button>
              {cancelConfirmationId ? (
                <p className="text-xs text-amber-300/90 break-all">
                  Cancel is confirmation-gated: approve confirmation {cancelConfirmationId} under Confirmations, then retry.
                </p>
              ) : (
                <p className="text-xs text-slate-500">Cancel requires human confirmation; the gateway creates a pending confirmation first.</p>
              )}
            </div>
          </div>
        ) : null}

        <div className="rounded-2xl border border-amber-500/20 bg-amber-500/5 p-4 text-xs text-amber-100/80">
          <p className="font-bold text-amber-200 mb-1">Safety notes</p>
          <p>High-impact actions require explicit human confirmation records. This UI never exposes Curator tokens or credentials to the browser; all calls go through gateway APIs.</p>
          {toolsQuery.data?.tools?.length ? <p className="mt-2 text-amber-100/70">Loaded {toolsQuery.data.tools.length} operator tools from the live tool schema.</p> : null}
        </div>
      </section>
    </div>
  );
}
