import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { CheckCircle2, Play, RefreshCcw, Terminal, Wrench, Zap, Eye, Filter, Trash2, Pause, PlayCircle, FlaskConical, Shield, Square, Plus, Search, ExternalLink } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../lib/errorText';
import { MISSION_ACTIVE, MISSION_PAUSEABLE, MISSION_TERMINAL, isStoppedResult } from '../lib/missionLog';
import { api } from '../services/api';
import type { LogEntry, RavenMission, SmokeTestResult, Workspace } from '../services/api';
import RavenLiveTrace from '../components/settings/RavenLiveTrace';
import RavenMissionDetail from '../components/settings/RavenMissionDetail';
import TrainerPane from '../components/settings/TrainerPane';
import { useWebSocket, type ConnectionState } from '../lib/wsManager';
import { useAuth } from '../context/AuthContext';
import { useSystemHealth } from '../hooks/useSystemHealth';
import { confirmDialog } from '../components/ui/confirmDialog';

const MISSION_TEMPLATES = [
  { label: 'Audit Codebase', query: 'Audit the codebase for lint errors, unused imports, and code quality issues. Fix all findings.' },
  { label: 'Sync Workspaces', query: 'Check workspace status, pull latest from remote, and report any conflicts.' },
  { label: 'Convert Files', query: 'Find all PNG images in the Assets workspace and convert them to WebP format.' },
  { label: 'Check Dependencies', query: 'Review requirements.txt and package.json for outdated or vulnerable dependencies.' },
];

// User View

const JarvisLab = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const tabQuery = searchParams.get('tab');
  const initialTab =
    tabQuery === 'tests' || tabQuery === 'missions' || tabQuery === 'training' ? tabQuery : 'missions';
  const [activeTab, setActiveTab] = useState<'tests' | 'missions' | 'training'>(initialTab);
  const { user } = useAuth();
  const isAdmin = user?.is_admin ?? false;
  const navigate = useNavigate();

  // Sync tab state to query parameter when changed
  const handleTabChange = (tab: 'tests' | 'missions' | 'training') => {
    setActiveTab(tab);
    setSearchParams({ tab });
  };

  return (
    <div className="space-y-8 pb-12">
      <header className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="text-3xl sm:text-4xl font-black tracking-tighter text-white uppercase">Jarvis Lab</h2>
          <p className="mt-2 text-slate-400">Live verification, autonomous missions, and workspace management.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex flex-wrap rounded-2xl border border-white/10 bg-white/5 p-1">
            {([
              ['missions', 'Missions'],
              ['tests', 'Tests'],
              ['training', 'Training'],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                onClick={() => handleTabChange(key)}
                className={`min-h-11 rounded-xl px-4 text-xs font-black uppercase tracking-widest ${
                  activeTab === key ? 'bg-indigo-600/40 text-white' : 'text-slate-500 hover:text-white'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {isAdmin && (
            <button
              onClick={() => navigate('/lab/admin')}
              className="flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-xl border border-purple-500/30 bg-purple-500/10 px-3 text-xs font-black uppercase tracking-widest text-purple-300 hover:bg-purple-500/20 transition-colors"
              title="Switch to Admin Lab view"
              aria-label="Admin view"
            >
              <Shield size={14} />
              <span className="hidden md:inline">Admin View</span>
            </button>
          )}
        </div>
      </header>

      {activeTab === 'tests' && <TestsPane />}
      {activeTab === 'missions' && <MissionsPane />}
      {activeTab === 'training' && <TrainerPane />}
    </div>
  );
};

// Admin View

export const JarvisLabAdmin = () => {
  const [activeTab, setActiveTab] = useState<'overview' | 'tests' | 'logs'>('overview');
  const { user } = useAuth();
  const navigate = useNavigate();

  // Guard: non-admins should not reach this page, but redirect defensively
  if (!user?.is_admin) {
    return (
      <div className="flex flex-col items-center justify-center gap-4 py-24 text-center">
        <Shield size={48} className="text-slate-600" />
        <p className="text-slate-400">You don't have permission to view this page.</p>
        <button
          onClick={() => navigate('/lab')}
          className="glass-button px-6 py-3 text-xs font-black uppercase tracking-widest min-h-11"
        >
          Go to Jarvis Lab
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-8 pb-12">
      <header className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-3">
            <h2 className="text-3xl sm:text-4xl font-black tracking-tighter text-white uppercase">Advanced Lab</h2>
            <span className="inline-flex items-center px-2 py-1 rounded-lg text-xs font-black uppercase tracking-wider bg-purple-500/20 text-purple-300 border border-purple-500/20">
              Admin
            </span>
          </div>
          <p className="mt-2 text-slate-400">System-wide diagnostics, live telemetry, and advanced controls.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex flex-wrap rounded-2xl border border-white/10 bg-white/5 p-1">
            {([
              ['overview', 'System Health'],
              ['logs', 'Live Telemetry'],
              ['tests', 'Verification'],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setActiveTab(key)}
                className={`min-h-11 rounded-xl px-4 text-xs font-black uppercase tracking-widest ${
                  activeTab === key ? 'bg-indigo-600/40 text-white' : 'text-slate-500 hover:text-white'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            onClick={() => navigate('/lab')}
            className="flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-black uppercase tracking-widest text-slate-400 hover:text-white hover:bg-white/10 transition-colors"
            title="Switch to User Lab view"
            aria-label="User view"
          >
            <FlaskConical size={14} />
            <span className="hidden md:inline">User View</span>
          </button>
        </div>
      </header>

      {activeTab === 'overview' && <AdvancedOverviewPane />}
      {activeTab === 'tests' && <TestsPane advanced />}
      {activeTab === 'logs' && <LogTelemetryStream />}
    </div>
  );
};

// Shared Panes

// Advanced overview adds faster polling and more runtime detail
const AdvancedOverviewPane = () => {
  const { data: health, isError: healthError, isLoading: healthLoading } = useSystemHealth();

  const {
    data: workspaces = [],
    isError: workspacesError,
    isLoading: workspacesLoading,
  } = useQuery<Workspace[]>({
    queryKey: ['workspaces'],
    queryFn: () => api.getWorkspaces(),
    refetchInterval: 5000,
  });
  // A failed read used to leave both panels blank, which reads the same as a
  // stack with nothing to report.
  const services = Object.entries(health?.services || {});

  return (
    <div className="grid grid-cols-1 gap-8 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
      <section className="glass-panel p-4 sm:p-6">
        <div className="mb-6 flex items-center gap-3">
          <CheckCircle2 size={20} className="text-emerald-300" />
          <div>
            <h3 className="text-xl font-bold text-white">Mesh Health</h3>
            <p className="text-sm text-slate-400">Real-time readiness across the running stack.</p>
          </div>
        </div>
        {healthError ? (
          <p className="text-sm text-amber-200">Could not read the stack&apos;s readiness just now.</p>
        ) : healthLoading ? (
          <p className="text-sm text-slate-400">Checking...</p>
        ) : services.length === 0 ? (
          <p className="text-sm text-slate-400">No service has reported yet.</p>
        ) : (
          <div className="space-y-3">
            {services.map(([service, status]) => (
              <div key={service} className="glass-card flex items-center justify-between p-4 gap-4 overflow-hidden">
                <span className="font-semibold text-white [overflow-wrap:anywhere]">{service}</span>
                <span className={`text-xs font-black uppercase tracking-widest shrink-0 ${status === 'OK' ? 'text-emerald-300' : 'text-red-300'}`}>
                  {status}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="glass-panel p-4 sm:p-6">
        <div className="mb-6 flex items-center gap-3">
          <Wrench size={20} className="text-cyan-300" />
          <div>
            <h3 className="text-xl font-bold text-white">Workspace Runtime</h3>
            <p className="text-sm text-slate-400">Registered workspaces exposed by the workspace runtime service.</p>
          </div>
        </div>
        {workspacesError ? (
          <p className="text-sm text-amber-200">Could not read the registered workspaces just now.</p>
        ) : workspacesLoading ? (
          <p className="text-sm text-slate-400">Loading...</p>
        ) : workspaces.length === 0 ? (
          <p className="text-sm text-slate-400">No workspace is registered yet.</p>
        ) : (
          <div className="space-y-3">
            {workspaces.map((workspace) => (
              <div key={workspace.id} className="glass-card p-4">
                <div className="flex items-center justify-between gap-4 overflow-hidden">
                  <p className="font-semibold text-white [overflow-wrap:anywhere]">{workspace.display_name || workspace.id}</p>
                  <span className={`text-xs font-black uppercase tracking-widest shrink-0 ${workspace.available ? 'text-emerald-300' : 'text-red-300'}`}>
                    {workspace.available ? 'Available' : 'Unavailable'}
                  </span>
                </div>
                <p className="mt-2 font-mono text-xs text-slate-400 break-all">{workspace.resolved_path}</p>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};

// `advanced` prop unlocks both smoke tests and unit tests; user view shows smoke only
const TestsPane = ({ advanced = false }: { advanced?: boolean }) => {
  // The most recent run, whichever button started it: `runSmokeMutation.data`
  // stays set after a passing smoke test, so reading it first meant a later
  // failing unit run still showed the smoke test's PASS.
  const [lastRun, setLastRun] = useState<{ label: string; result: SmokeTestResult } | null>(null);

  const runSmokeMutation = useMutation<SmokeTestResult>({
    mutationFn: () => api.runSmokeTest(),
    onSuccess: (result) => {
      setLastRun({ label: 'Smoke test', result });
      toast.success('Smoke test completed');
    },
    onError: () => toast.error('Smoke test failed'),
  });

  const runUnitMutation = useMutation<SmokeTestResult>({
    mutationFn: () => api.runUnitTests(),
    onSuccess: (result) => {
      setLastRun({ label: 'Unit tests', result });
      toast.success('Unit tests completed');
    },
    onError: () => toast.error('Unit tests failed'),
  });

  const activeMutation = runSmokeMutation.isPending ? runSmokeMutation : runUnitMutation.isPending ? runUnitMutation : null;
  const lastResult = lastRun?.result;

  return (
    <section className="glass-panel p-4 sm:p-6">
      <div className="mb-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h3 className="text-xl font-bold text-white">
            {advanced ? 'Verification Engine' : 'Test Runner'}
          </h3>
          <p className="text-sm text-slate-400">
            {advanced
              ? 'Execute system-wide functional and logic verification suites.'
              : 'Run a smoke test to verify core system connectivity.'}
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          {advanced && (
            <button
              onClick={() => runUnitMutation.mutate()}
              disabled={!!activeMutation}
              className="glass-button min-h-11 flex items-center gap-2 px-4 text-xs font-black uppercase tracking-widest disabled:opacity-50"
            >
              {runUnitMutation.isPending ? <RefreshCcw size={14} className="animate-spin" /> : <Terminal size={14} />}
              Run Unit Tests
            </button>
          )}
          <button
            onClick={() => runSmokeMutation.mutate()}
            disabled={!!activeMutation}
            className="glass-button min-h-11 flex items-center gap-2 px-4 text-xs font-black uppercase tracking-widest disabled:opacity-50"
          >
            {runSmokeMutation.isPending ? <RefreshCcw size={14} className="animate-spin" /> : <Play size={14} />}
            Run Smoke Test
          </button>
        </div>
      </div>

      {lastResult && (
        <div className="mb-6 rounded-2xl border border-white/5 bg-white/5 p-4">
          <p className="text-sm text-white">
            {lastRun?.label} - last run result:{' '}
            <span className={lastResult.passed ? 'text-emerald-300' : 'text-red-300'}>
              {lastResult.passed ? 'PASS' : 'FAIL'}
            </span>
          </p>
        </div>
      )}

      <div className="rounded-2xl border border-white/5 bg-black/30 p-4">
        <div className="mb-3 flex items-center gap-2 text-xs font-black uppercase tracking-widest text-slate-500">
          <Terminal size={14} />
          Raw Output
        </div>
        <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-300 max-h-[500px] overflow-y-auto custom-scrollbar">
          {lastResult?.results || 'Select a test suite to begin verification.'}
        </pre>
      </div>
    </section>
  );
};

const HEALTH_CHECK_PATTERNS = ['/health', '/health/ready', 'health check', 'heartbeat'];
const isHealthCheck = (log: LogEntry) => {
  const msg = String(log.message ?? '').toLowerCase();
  return HEALTH_CHECK_PATTERNS.some((p) => msg.includes(p));
};

const STREAM_STATE: Record<ConnectionState, { label: string; color: string }> = {
  CONNECTING: { label: 'Connecting', color: 'text-slate-400' },
  CONNECTED: { label: 'Live', color: 'text-emerald-300' },
  RECONNECTING: { label: 'Reconnecting', color: 'text-amber-300' },
  DISCONNECTED: { label: 'Offline', color: 'text-slate-500' },
  FAILED: { label: 'Stream unavailable', color: 'text-red-300' },
};

// The system's logs: the last 50 from the logging service, then live lines
// over its WebSocket (admin key required).
const LogTelemetryStream = () => {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [hideHealthChecks, setHideHealthChecks] = useState(true);

  // The panel used to swallow this, so a logging service that was down left it
  // saying "Waiting for log lines..." as if nothing had happened.
  const [historyFailed, setHistoryFailed] = useState(false);

  useEffect(() => {
    api.getLogs(50).then((historical) => {
      setLogs((current) => [...current, ...historical].slice(0, 80));
    }).catch(() => setHistoryFailed(true));
  }, []);

  const [streamUrl] = useState(() => api.getLogWebSocketUrl());
  const { state } = useWebSocket(streamUrl, {
    onMessage: (event) => {
      let payload: (LogEntry & { ping?: boolean }) | null;
      try {
        payload = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!payload || payload.ping) return;
      const entry: LogEntry = payload;
      setLogs((current) => [entry, ...current].slice(0, 80));
    },
  });

  const visibleLogs = hideHealthChecks ? logs.filter((log) => !isHealthCheck(log)) : logs;
  const status = STREAM_STATE[state];

  return (
    <section className="glass-panel p-4 sm:p-6">
      <div className="mb-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div className="flex items-center gap-3">
          <Terminal size={20} className="text-indigo-300 shrink-0" />
          <div>
            <h3 className="text-xl font-bold text-white">Live Telemetry</h3>
            <p className="text-sm text-slate-400">
              Every service&rsquo;s log lines as they arrive.{' '}
              <span className={`text-xs font-black uppercase tracking-widest ${status.color}`}>{status.label}</span>
            </p>
          </div>
        </div>
        <label className="flex min-h-11 items-center gap-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={hideHealthChecks}
            onChange={(e) => setHideHealthChecks(e.target.checked)}
            className="sr-only"
          />
          <span aria-hidden className={`w-8 h-4 rounded-full relative transition-colors ${hideHealthChecks ? 'bg-indigo-600' : 'bg-slate-700'}`}>
            <span className={`absolute top-0.5 left-0.5 w-3 h-3 rounded-full bg-white transition-transform ${hideHealthChecks ? 'translate-x-4' : ''}`} />
          </span>
          <span className="text-xs font-black uppercase tracking-widest text-slate-400">Hide health checks</span>
        </label>
      </div>
      <div className="space-y-3">
        {visibleLogs.map((log, index) => (
          <div key={`${log.timestamp}-${index}`} className="glass-card p-4 overflow-hidden">
            <div className="flex items-center justify-between gap-4">
              <p className="font-semibold text-white [overflow-wrap:anywhere]">{log.service}</p>
              <span className="text-xs uppercase tracking-widest text-slate-500 shrink-0">{log.level}</span>
            </div>
            <p className="mt-2 text-sm text-slate-300 break-words">{String(log.message ?? '')}</p>
            <p className="mt-2 text-xs text-slate-500">{log.timestamp}</p>
          </div>
        ))}
        {!visibleLogs.length && (
          <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-8 text-center text-sm text-slate-500">
            {historyFailed
              ? 'Could not read the recent log lines, and nothing has streamed in yet.'
              : logs.length > 0
                ? 'Every line so far is a health check. Turn the filter off to see them.'
                : 'Waiting for log lines...'}
          </p>
        )}
      </div>
    </section>
  );
};

const actionBtn = 'glass-button min-h-11 px-3 flex items-center gap-1 text-xs sm:text-[10px] font-black uppercase tracking-widest disabled:opacity-50';

const MissionsPane = () => {
  const [missionQuery, setMissionQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [liveMissionId, setLiveMissionId] = useState<number | null>(null);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [missionSearch, setMissionSearch] = useState('');
  const [liveAnnouncement, setLiveAnnouncement] = useState('');
  const launchBoxRef = useRef<HTMLTextAreaElement | null>(null);
  const prevMissionStatuses = useRef<Record<number, string>>({});

  // A notice or a dashboard card deep-links here: /lab?tab=missions&mission=<id>.
  // The pane opens that mission's detail and drops the parameter, so closing
  // the detail and navigating again does not reopen it.
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedMission = searchParams.get('mission');
  useEffect(() => {
    if (!linkedMission) return;
    const id = Number(linkedMission);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- following the link
    if (Number.isInteger(id) && id > 0) setDetailId(id);
    setSearchParams((params) => {
      params.delete('mission');
      return params;
    }, { replace: true });
  }, [linkedMission, setSearchParams]);

  const { data: missions = [], refetch, isLoading, isError: missionsError } = useQuery<RavenMission[]>({
    queryKey: ['user-missions'],
    queryFn: () => api.getUserMissions(),
    refetchInterval: 5000,
  });

  const act = (fn: (id: number) => Promise<unknown>, done: string, failed: string) => ({
    mutationFn: fn,
    onSuccess: () => {
      toast.success(done);
      refetch();
    },
    onError: (err: unknown) => toast.error(errorText(err, failed)),
  });

  const createMissionMutation = useMutation({
    mutationFn: () => api.createUserMission(missionQuery.trim()),
    onSuccess: (data) => {
      setMissionQuery('');
      toast.success(`Mission #${data.mission.id} queued`);
      setLiveMissionId(data.mission.id);
      refetch();
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to dispatch mission')),
  });
  const killMissionMutation = useMutation(act((id) => api.killRavenMission(id), 'Stop requested', 'Failed to stop mission'));
  const cancelMissionMutation = useMutation(act((id) => api.cancelRavenMission(id), 'Mission cancelled', 'Failed to cancel mission'));
  const deleteMissionMutation = useMutation(act((id) => api.deleteRavenMission(id), 'Mission deleted', 'Failed to delete mission'));
  const pauseMissionMutation = useMutation(act((id) => api.pauseRavenMission(id), 'Mission paused', 'Failed to pause mission'));
  const resumeMissionMutation = useMutation(act((id) => api.resumeRavenMission(id), 'Mission resumed', 'Failed to resume mission'));

  const runAgainMutation = useMutation({
    mutationFn: (mission: RavenMission) => api.createUserMission(mission.proposed_mission, mission.priority, mission.workspace_id ?? null),
    onSuccess: (data) => {
      toast.success(`Mission #${data.mission.id} queued`);
      setLiveMissionId(data.mission.id);
      refetch();
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to dispatch mission')),
  });

  // The chips come from the missions that are actually on screen, with counts;
  // active missions lead, so an in-flight job never hides below a finished one.
  const statusFilters = useMemo(() => {
    const counts = new Map<string, number>();
    for (const m of missions) counts.set(m.status, (counts.get(m.status) ?? 0) + 1);
    const present = [...counts.entries()]
      .sort((a, b) => {
        const aLive = MISSION_ACTIVE.includes(a[0]) ? 0 : 1;
        const bLive = MISSION_ACTIVE.includes(b[0]) ? 0 : 1;
        if (aLive !== bLive) return aLive - bLive;
        return a[0] < b[0] ? -1 : 1;
      });
    return [
      { status: 'all', count: missions.length },
      ...present.map(([status, count]) => ({ status, count })),
    ];
  }, [missions]);

  const filteredMissions = useMemo(() => {
    const needle = missionSearch.trim().toLowerCase().replace(/^#/, '');
    const list = missions.filter((m) => statusFilter === 'all' || m.status === statusFilter);
    const sorted = [...list].sort((a, b) => {
      const aActive = MISSION_ACTIVE.includes(a.status) ? 0 : 1;
      const bActive = MISSION_ACTIVE.includes(b.status) ? 0 : 1;
      if (aActive !== bActive) return aActive - bActive;
      return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
    });
    if (!needle) return sorted;
    return sorted.filter((m) => m.proposed_mission.toLowerCase().includes(needle) || m.id.toString().includes(needle));
  }, [missions, statusFilter, missionSearch]);

  // Coarse pointers (touch) get a newline on Enter; precise ones (desktop) send.
  const [isCoarsePointer, setIsCoarsePointer] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia?.('(pointer: coarse)');
    if (!mq) return;
    const update = () => setIsCoarsePointer(mq.matches);
    update();
    const listener = (e: MediaQueryListEvent) => setIsCoarsePointer(e.matches);
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', listener);
    else if (typeof (mq as MediaQueryList & { addListener?: unknown }).addListener === 'function') (mq as MediaQueryList & { addListener: (l: unknown) => void }).addListener(listener);
    return () => {
      if (typeof mq.removeEventListener === 'function') mq.removeEventListener('change', listener);
      else if (typeof (mq as MediaQueryList & { removeListener?: unknown }).removeListener === 'function') (mq as MediaQueryList & { removeListener: (l: unknown) => void }).removeListener(listener);
    };
  }, []);

  // Polite live region: say what happened to a mission when it left the live set.
  useEffect(() => {
    const prev = prevMissionStatuses.current;
    for (const m of missions) {
      const before = prev[m.id];
      if (before && before !== m.status && MISSION_TERMINAL.includes(m.status)) {
        setLiveAnnouncement(`Mission #${m.id} ${m.status}`);
      }
    }
    prevMissionStatuses.current = Object.fromEntries(missions.map((m) => [m.id, m.status]));
  }, [missions]);

  const dispatch = () => {
    if (missionQuery.trim() && !createMissionMutation.isPending) createMissionMutation.mutate();
  };

  return (
    <section className="glass-panel p-4 sm:p-6">
      {liveAnnouncement && (
        <div aria-live="polite" role="status" className="sr-only">{liveAnnouncement}</div>
      )}
      <div className="mb-6">
        <h3 className="text-xl font-bold text-white flex items-center gap-2">
          <Play size={20} className="text-indigo-400" />
          Raven Missions
        </h3>
        <p className="text-sm text-slate-400 mt-1">Hand Raven a long-running task; it works in the background and reports back here.</p>
      </div>

      <div className="mb-4">
        <h4 className="text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Start from</h4>
        <div className="flex flex-wrap gap-2">
          {MISSION_TEMPLATES.map(t => (
            <button
              key={t.label}
              onClick={() => setMissionQuery(t.query)}
              className="min-h-11 px-3 rounded-xl border border-white/10 bg-white/5 text-xs text-slate-300 hover:bg-indigo-500/20 hover:border-indigo-500/30 hover:text-indigo-300 transition-colors"
            >
              <Zap size={12} className="inline mr-1" />
              {t.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-col sm:flex-row gap-3 mb-8">
        <textarea
          ref={launchBoxRef}
          value={missionQuery}
          onChange={(e) => setMissionQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey) return;
            e.preventDefault();
            if (e.ctrlKey || e.metaKey) {
              // Desktop shorthand for "send now".
              dispatch();
              return;
            }
            if (isCoarsePointer) {
              // Touch: Enter makes a newline rather than sending.
              const el = e.currentTarget;
              const start = el.selectionStart ?? missionQuery.length;
              const end = el.selectionEnd ?? missionQuery.length;
              const next = `${missionQuery.slice(0, start)}\n${missionQuery.slice(end)}`;
              setMissionQuery(next);
              requestAnimationFrame(() => { el.selectionStart = el.selectionEnd = start + 1; });
              return;
            }
            dispatch();
          }}
          rows={4}
          enterKeyHint="enter"
          aria-label="Mission"
          placeholder="Describe the task, e.g. 'Convert the PNGs in my Assets workspace to WebP'"
          className="glass-input flex-1 resize-none text-base"
        />
        <button
          onClick={dispatch}
          disabled={!missionQuery.trim() || createMissionMutation.isPending}
          className="glass-button min-h-11 px-6 bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 hover:bg-indigo-500/30 text-xs font-black uppercase tracking-widest disabled:opacity-50 flex items-center justify-center gap-2"
        >
          {createMissionMutation.isPending ? 'Dispatching...' : (<><Play size={14} /> Dispatch</>)}
        </button>
      </div>

      {/* Phones: the launch box sits below the templates, so a thumb needs a way in. */}
      <button
        type="button"
        onClick={() => {
          launchBoxRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
          launchBoxRef.current?.focus({ preventScroll: true });
        }}
        className="lg:hidden fixed right-4 bottom-[calc(env(safe-area-inset-bottom)+1rem)] min-h-14 z-40 glass-button flex items-center gap-2 px-5 text-indigo-300"
      >
        <Plus size={18} /> New mission
      </button>

      <div className="mb-4 flex flex-col sm:flex-row gap-2">
        <div className="relative w-full sm:w-64">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500 pointer-events-none" />
          <input
            type="search"
            value={missionSearch}
            onChange={(e) => setMissionSearch(e.target.value)}
            placeholder="Search missions or #id"
            aria-label="Search missions"
            className="glass-input w-full min-h-11 text-base pl-9 pr-3 sm:w-64"
          />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-2 overflow-x-auto pb-1" role="group" aria-label="Filter by status">
          <Filter size={14} className="text-slate-500 shrink-0" />
          {statusFilters.map((f) => (
            <button
              key={f.status}
              onClick={() => setStatusFilter(f.status)}
              aria-pressed={statusFilter === f.status}
              className={`min-h-11 px-3 rounded-lg text-xs sm:text-[10px] font-black uppercase tracking-widest transition-colors whitespace-nowrap ${
                statusFilter === f.status ? 'bg-indigo-500/30 text-indigo-300' : 'text-slate-500 hover:text-white'
              }`}
            >
              {f.status === 'all' ? 'all' : `${f.status} (${f.count})`}
            </button>
          ))}
        </div>
      </div>

      <h4 className="text-xs font-black uppercase tracking-widest text-slate-500 mb-2">
        Missions ({filteredMissions.length})
      </h4>

      <div className="grid grid-cols-1 lg:grid lg:grid-cols-2 lg:gap-4">
        {isLoading ? (
          <p className="text-sm text-slate-500">Loading missions...</p>
        ) : missionsError ? (
          <div className="rounded-2xl border border-amber-500/20 bg-amber-500/10 px-4 py-8 text-center text-sm text-amber-200">
            Could not read the missions just now.
          </div>
        ) : filteredMissions.length === 0 ? (
          <div className="rounded-2xl border border-white/5 bg-white/5 px-4 py-8 text-center text-sm text-slate-500">
            {missions.length ? 'No missions match this filter.' : 'No missions yet. Describe a task above to start one.'}
          </div>
        ) : (
          filteredMissions.map((mission) => (
            <div key={mission.id} className="glass-card p-4 border-l-4 border-l-indigo-500/50 flex flex-col gap-3 min-w-0">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mb-1">
                  <span className={`px-2 py-0.5 rounded text-xs sm:text-[10px] font-black uppercase tracking-widest ${
                    mission.status === 'completed' ? 'bg-emerald-500/10 text-emerald-300' :
                    mission.status === 'failed' ? 'bg-red-500/10 text-red-300' :
                    MISSION_ACTIVE.includes(mission.status) ? 'bg-indigo-500/10 text-indigo-300 animate-pulse' :
                    'bg-slate-500/10 text-slate-300'
                  }`}>
                    {mission.status}
                  </span>
                  <span className="text-xs text-slate-400">#{mission.id}</span>
                  <span className="text-xs sm:text-[10px] text-slate-500 font-mono">
                    {new Date(mission.started_at ?? mission.created_at).toLocaleString()}
                  </span>
                </div>
                <p className="text-sm text-white [overflow-wrap:anywhere] break-words">{mission.proposed_mission}</p>
              </div>

              {(MISSION_ACTIVE.includes(mission.status) || mission.progress > 0) && (
                <div className="w-full bg-black/40 rounded-full h-1.5 overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${
                      mission.status === 'failed' ? 'bg-red-500' : mission.status === 'completed' ? 'bg-emerald-500' : 'bg-indigo-500'
                    }`}
                    style={{ width: `${Math.max(5, mission.progress || 0)}%` }}
                  />
                </div>
              )}

              {mission.result && isStoppedResult(mission.result) && (
                <span className="self-start px-2 py-0.5 rounded bg-slate-500/20 text-slate-300 text-xs sm:text-[10px] font-black uppercase tracking-widest">STOPPED</span>
              )}

              {mission.result && (
                <div className="p-3 bg-black/30 rounded-xl border border-white/5 text-xs text-slate-300 font-mono whitespace-pre-wrap break-words line-clamp-6">
                  {mission.result}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                {MISSION_ACTIVE.includes(mission.status) && (
                  <button onClick={() => setLiveMissionId(mission.id)} className={`${actionBtn} text-blue-300`}>
                    <Eye size={12} /> Watch live
                  </button>
                )}
                <button onClick={() => setDetailId(mission.id)} className={`${actionBtn} text-indigo-300`}>
                  <Terminal size={12} /> {MISSION_TERMINAL.includes(mission.status) ? 'Inspect & refine' : 'Inspect'}
                </button>
                {MISSION_PAUSEABLE.includes(mission.status) && (
                  <button onClick={() => pauseMissionMutation.mutate(mission.id)} disabled={pauseMissionMutation.isPending} className={`${actionBtn} text-yellow-300`}>
                    <Pause size={12} /> Pause
                  </button>
                )}
                {(mission.status === 'executing' || mission.status === 'running' || mission.status === 'paused') && (
                  <button
                    onClick={async () => {
                      if (await confirmDialog({ title: 'Stop this mission?', body: `Stop mission #${mission.id}?`, confirmLabel: 'Stop', danger: true })) killMissionMutation.mutate(mission.id);
                    }}
                    disabled={killMissionMutation.isPending}
                    className={`${actionBtn} text-red-400`}
                  >
                    <Square size={12} /> Stop
                  </button>
                )}
                {mission.status === 'paused' && (
                  <button onClick={() => resumeMissionMutation.mutate(mission.id)} disabled={resumeMissionMutation.isPending} className={`${actionBtn} text-emerald-300`}>
                    <PlayCircle size={12} /> Resume
                  </button>
                )}
                {(mission.status === 'pending' || mission.status === 'queued' || mission.status === 'scheduled') && (
                  <button
                    onClick={async () => {
                      if (await confirmDialog({ title: 'Cancel this mission?', body: `Cancel mission #${mission.id}? Its queued job is cleaned up.`, confirmLabel: 'Cancel', danger: true })) cancelMissionMutation.mutate(mission.id);
                    }}
                    disabled={cancelMissionMutation.isPending}
                    className={`${actionBtn} text-amber-300`}
                  >
                    <Square size={12} /> Cancel
                  </button>
                )}
                {MISSION_TERMINAL.includes(mission.status) && (
                  <>
                    <button
                      onClick={() => runAgainMutation.mutate(mission)}
                      disabled={runAgainMutation.isPending}
                      className={`${actionBtn} text-emerald-300`}
                    >
                      <RefreshCcw size={12} /> Run again
                    </button>
                    <button
                      onClick={() => {
                        setMissionQuery(mission.proposed_mission);
                        launchBoxRef.current?.focus();
                      }}
                      className={`${actionBtn} text-indigo-300`}
                    >
                      <Wrench size={12} /> Edit & re-run
                    </button>
                    <button
                      onClick={async () => {
                        if (await confirmDialog({ title: 'Delete this mission?', body: `Delete mission #${mission.id} and its log?`, confirmLabel: 'Delete', danger: true })) deleteMissionMutation.mutate(mission.id);
                      }}
                      disabled={deleteMissionMutation.isPending}
                      className={`${actionBtn} text-slate-400 hover:text-red-300`}
                    >
                      <Trash2 size={12} /> Delete
                    </button>
                  </>
                )}
                {mission.workspace_id && (
                  <Link to={`/workspaces?select=${mission.workspace_id}`} className={`${actionBtn} text-blue-300`}>
                    <ExternalLink size={12} /> Open workspace
                  </Link>
                )}
              </div>
            </div>
          ))
        )}
      </div>
      <div className="h-20 lg:hidden" aria-hidden="true" />

      <RavenLiveTrace isOpen={liveMissionId !== null} onClose={() => setLiveMissionId(null)} missionId={liveMissionId} />
      <RavenMissionDetail
        missionId={detailId}
        onClose={() => setDetailId(null)}
        onRefined={(id) => {
          refetch();
          setLiveMissionId(id);
        }}
      />
    </section>
  );
};

export default JarvisLab;
