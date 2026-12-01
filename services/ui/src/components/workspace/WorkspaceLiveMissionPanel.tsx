import { useCallback, useEffect, useState } from 'react';
import { Pause, Play, Square, Send } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import { parseMissionLog, MISSION_TERMINAL } from '../../lib/missionLog';
import type { RavenMission } from '../../types/api';

const ACTIVE_STATUSES = ['pending', 'scheduled', 'queued', 'executing', 'running', 'paused'];

function isActiveStatus(status?: string | null) {
  return ACTIVE_STATUSES.includes(status ?? '');
}

function isTerminalStatus(status?: string | null) {
  return MISSION_TERMINAL.includes(status ?? '');
}

export default function WorkspaceLiveMissionPanel({ workspaceId }: { workspaceId: string }) {
  const [missions, setMissions] = useState<RavenMission[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [mission, setMission] = useState<RavenMission | null>(null);
  const [guidance, setGuidance] = useState('');
  const [steering, setSteering] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadMissions = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const list = await api.getWorkspaceMissions(workspaceId, 25);
      const arr = Array.isArray(list) ? list : [];
      setMissions(arr);
      const active = arr.find((m) => isActiveStatus(m.status));
      const pick = active || arr[0];
      setSelectedId(pick ? pick.id : null);
    } catch (e: unknown) {
      toast.error(`Failed to load missions: ${errorText(e)}`);
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    const t = setTimeout(() => { void loadMissions(); }, 0);
    return () => clearTimeout(t);
  }, [loadMissions]);

  const loadDetail = useCallback(async (id: number) => {
    try {
      const m = await api.getRavenMission(id);
      setMission(m);
    } catch {
      setMission(null);
    }
  }, []);

  useEffect(() => {
    if (selectedId == null) {
      const t = setTimeout(() => setMission(null), 0);
      return () => clearTimeout(t);
    }
    const t = setTimeout(() => { void loadDetail(selectedId); }, 0);
    const interval = setInterval(() => {
      void loadDetail(selectedId);
    }, 4000);
    return () => { clearTimeout(t); clearInterval(interval); };
  }, [selectedId, loadDetail]);

  const current = mission || missions.find((m) => m.id === selectedId) || null;
  const status = current?.status ?? '';
  const active = isActiveStatus(status);
  const terminal = isTerminalStatus(status);

  const events = parseMissionLog(current?.output_log);
  const recent = events.slice(-6);
  const guidanceEvents = events.filter((e) => e.type === 'user_guidance');
  const sectionsTotal = (current as { sections_total?: number } | null)?.sections_total;
  const sectionsAnswered = (current as { sections_answered?: number } | null)?.sections_answered;

  const handlePause = async () => {
    if (selectedId == null) return;
    setBusy(true);
    try {
      await api.pauseRavenMission(selectedId);
      toast.success('Paused');
      await loadMissions();
      await loadDetail(selectedId);
    } catch (e: unknown) {
      toast.error(errorText(e) || 'Pause failed');
    } finally {
      setBusy(false);
    }
  };

  const handleResume = async () => {
    if (selectedId == null) return;
    setBusy(true);
    try {
      await api.resumeRavenMission(selectedId);
      toast.success('Resumed');
      await loadMissions();
      await loadDetail(selectedId);
    } catch (e: unknown) {
      toast.error(errorText(e) || 'Resume failed');
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    if (selectedId == null) return;
    setBusy(true);
    try {
      await api.cancelRavenMission(selectedId);
      toast.success('Stopped');
      await loadMissions();
      await loadDetail(selectedId);
    } catch (e: unknown) {
      toast.error(errorText(e) || 'Stop failed');
    } finally {
      setBusy(false);
    }
  };

  const handleSteer = async () => {
    if (selectedId == null || !guidance.trim()) return;
    setSteering(true);
    try {
      await api.steerRavenMission(selectedId, guidance.trim());
      setFeedback('Guidance sent');
      setGuidance('');
      await loadDetail(selectedId);
      setTimeout(() => setFeedback(null), 3000);
    } catch (e: unknown) {
      toast.error(errorText(e) || 'Failed to send guidance');
    } finally {
      setSteering(false);
    }
  };

  if (loading && missions.length === 0) {
    return <div className="text-xs text-slate-500 p-2">Loading missions...</div>;
  }

  if (missions.length === 0) {
    return <div className="text-xs text-slate-500 p-2">No missions yet.</div>;
  }

  return (
    <div className="rounded-lg border border-white/10 bg-black/20 p-3 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[10px] uppercase tracking-widest text-slate-500">Live mission</div>
          <div className="text-xs font-semibold text-slate-200 truncate">
            #{current?.id ?? selectedId} {current?.mission_type ? `- ${current.mission_type}` : ''}
          </div>
        </div>
        <span className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${active ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-500/20 text-slate-300'}`}>
          {status || 'unknown'}
        </span>
      </div>

      {sectionsTotal != null && sectionsTotal > 0 && (
        <div className="text-[11px] text-slate-400">
          Sections: {sectionsAnswered ?? 0} / {sectionsTotal}
        </div>
      )}

      {current?.progress != null && (
        <div className="w-full bg-black/40 rounded-full h-1.5 overflow-hidden">
          <div className="bg-emerald-500 h-1.5 rounded-full transition-all duration-500" style={{ width: `${current.progress || 0}%` }} />
        </div>
      )}

      <div className="max-h-32 overflow-y-auto space-y-1 text-[11px] text-slate-300">
        {recent.length === 0 ? (
          <p className="text-slate-500 italic">No steps yet.</p>
        ) : (
          recent.map((e, i) => (
            <div key={i} className="truncate">{String(e.data ?? '')}</div>
          ))
        )}
      </div>

      {guidanceEvents.length > 0 && (
        <div className="space-y-1">
          <div className="text-[10px] uppercase tracking-widest text-slate-500">Guidance</div>
          {guidanceEvents.slice(-3).map((e, i) => (
            <div key={i} className="text-[11px] text-indigo-200 bg-indigo-500/10 rounded px-2 py-1">{String(e.data ?? '')}</div>
          ))}
        </div>
      )}

      {active && (
        <div className="flex flex-wrap gap-2">
          {status === 'paused' ? (
            <button
              type="button"
              onClick={handleResume}
              disabled={busy}
              className="min-h-9 px-3 rounded-lg bg-emerald-500/20 text-emerald-300 text-xs flex items-center gap-1 disabled:opacity-50"
            >
              <Play size={12} /> Resume
            </button>
          ) : (
            <button
              type="button"
              onClick={handlePause}
              disabled={busy}
              className="min-h-9 px-3 rounded-lg bg-amber-500/20 text-amber-300 text-xs flex items-center gap-1 disabled:opacity-50"
            >
              <Pause size={12} /> Pause
            </button>
          )}
          <button
            type="button"
            onClick={handleStop}
            disabled={busy}
            className="min-h-9 px-3 rounded-lg bg-red-500/20 text-red-300 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <Square size={12} /> Stop
          </button>
        </div>
      )}

      {!terminal ? (
        <div className="flex gap-2">
          <input
            value={guidance}
            onChange={(e) => setGuidance(e.target.value)}
            placeholder="Send guidance..."
            aria-label="Send guidance to mission"
            disabled={!active}
            className="flex-1 min-h-9 bg-black/40 border border-white/10 rounded-lg px-2 py-1.5 text-xs text-white placeholder-slate-600 focus:border-indigo-500 outline-none disabled:opacity-50"
            data-testid="steer-input"
          />
          <button
            type="button"
            onClick={handleSteer}
            disabled={!active || !guidance.trim() || steering}
            className="min-h-9 px-3 rounded-lg bg-indigo-500/20 text-indigo-300 text-xs flex items-center gap-1 disabled:opacity-50"
            data-testid="steer-submit"
          >
            <Send size={12} /> Send
          </button>
        </div>
      ) : (
        <p className="text-[11px] text-slate-500">Mission finished.</p>
      )}

      {feedback && <p className="text-[11px] text-emerald-300" data-testid="steer-feedback">{feedback}</p>}
    </div>
  );
}
