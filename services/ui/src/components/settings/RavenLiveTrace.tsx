import { useEffect, useRef, useState } from 'react';
import { Terminal, Loader, Download } from 'lucide-react';
import Modal from '../ui/Modal';
import { api } from '../../services/api';
import { storageGetSync } from '../../lib/storage';
import { gatewaySocketUrl } from '../../lib/serverUrl';
import { downloadMissionLog, type MissionLogEvent } from '../../lib/missionLog';
import { MissionTimeline } from './MissionTimeline';

/** Mission states after which nothing more happens. Unified terminal list. */
const FINISHED = ['completed', 'failed', 'cancelled', 'killed', 'rejected'];

/** Human-readable labels for the source badge. */
const SOURCE_LABELS: Record<string, string> = {
  full: 'Full record',
  live: 'Live',
  summary: 'Summary only (full record not saved)',
};

interface RavenLiveTraceProps {
  isOpen: boolean;
  onClose: () => void;
  missionId: number | null;
  onStop?: () => void;
  onPause?: () => void;
  onResume?: () => void;
}

/** A running mission's events as they happen (WebSocket), with the stored log as fallback. */
export default function RavenLiveTrace({ isOpen, onClose, missionId }: RavenLiveTraceProps) {
  const [logs, setLogs] = useState<MissionLogEvent[]>([]);
  const [isConnected, setIsConnected] = useState(false);
  const [missionResult, setMissionResult] = useState<string | null>(null);
  const [missionStatus, setMissionStatus] = useState<string>('');
  const [source, setSource] = useState<'full' | 'live' | 'summary' | undefined>();
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const stoppedRef = useRef(false);
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    // Reset state when missionId changes to avoid state leak.
    if (!isOpen || !missionId) {
      stoppedRef.current = true;
      return;
    }
    stoppedRef.current = false;

    const token = storageGetSync('jarvis_api_key') || '';
    // The server's origin, not the page's: in the Android app they differ.
    const wsUrl = gatewaySocketUrl(`/api/raven/missions/${missionId}/stream`, token);

    const fetchHttpLogs = () => {
      api.getMissionLogs(missionId).then((resp) => {
        if (stoppedRef.current || !resp || !Array.isArray(resp.logs)) return;
        // HTTP 403/404 stops polling with a message.
        if (resp.logs.length === 0 && (resp as { error?: string }).error) {
          setError((resp as { error?: string }).error ?? 'Mission logs unavailable');
          return;
        }
        setSource(resp.source);
        setLogs(resp.logs.map((line) => {
          try {
            return JSON.parse(line) as MissionLogEvent;
          } catch {
            return { type: 'system', data: line };
          }
        }));
        setError(null);
      }).catch((err) => {
        if (err?.response?.status === 403 || err?.response?.status === 404) {
          setError('This mission no longer exists or isn\'t yours.');
          clearInterval(pollIntervalRef.current!);
          ws.close();
          return;
        }
        setError("Can't reach the server, retrying...");
      });
    };

    // Deferred so the effect does not set state synchronously.
    requestAnimationFrame(() => {
      if (!stoppedRef.current) setLogs([{ type: 'system', data: `Connecting to mission #${missionId}...` }]);
    });
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      setIsConnected(true);
      setLogs([]); // the server replays the history, then streams
      setError(null);
    };
    ws.onmessage = (event) => {
      let parsed: MissionLogEvent;
      try {
        parsed = JSON.parse(event.data);
      } catch {
        parsed = { type: 'system', data: String(event.data) };
      }
      setLogs((prev) => [...prev, parsed]);
    };
    ws.onclose = () => {
      if (stoppedRef.current) return;
      setIsConnected(false);
      // Fall back to polling on ws error.
      fetchHttpLogs();
    };
    ws.onerror = () => {
      // Fallback to polling on WebSocket error.
      if (!stoppedRef.current) fetchHttpLogs();
    };

    const poll = () => {
      api.getRavenMission(missionId).then((mission) => {
        if (stoppedRef.current || !mission) return;
        setMissionStatus(mission.status);
        if (mission.result) setMissionResult(mission.result);
        // A finished mission has nothing more to say: one last read of its
        // log, then stop (this used to re-download the whole log every 4 s).
        if (FINISHED.includes(mission.status)) {
          clearInterval(pollIntervalRef.current!);
          fetchHttpLogs();
        }
      }).catch((err) => {
        if (err?.response?.status === 403 || err?.response?.status === 404) {
          setError('This mission no longer exists or isn\'t yours.');
          clearInterval(pollIntervalRef.current!);
          ws.close();
        }
      });
      if (wsRef.current?.readyState !== WebSocket.OPEN) fetchHttpLogs();
    };
    poll();
    pollIntervalRef.current = setInterval(poll, 4000);

    return () => {
      stoppedRef.current = true;
      setLogs([]);
      setIsConnected(false);
      setMissionResult(null);
      setMissionStatus('');
      setSource(undefined);
      setError(null);
      clearInterval(pollIntervalRef.current!);
      ws.close();
    };
  }, [isOpen, missionId]);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [logs]);

  const finished = FINISHED.includes(missionStatus);

  return (
    <Modal isOpen={isOpen} onClose={onClose} title={`Mission #${missionId ?? ''} (live)`} size="4xl">
      <div className="flex flex-col h-[calc(100dvh-5rem)] sm:h-[min(600px,calc(90dvh-6rem))] bg-black border-t border-white/10 overflow-hidden text-sm">
        <div className="bg-white/5 border-b border-white/10 px-4 py-1 flex flex-wrap items-center justify-between gap-2 gap-y-1">
          <div className="flex items-center gap-3 min-w-0">
            <Terminal size={14} className="text-slate-400 shrink-0" />
            <div className="flex items-center gap-2 min-w-0">
              {isConnected ? (
                <span className="flex items-center gap-1.5 text-[10px] text-emerald-400 uppercase tracking-widest shrink-0">
                  <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" /> Live
                </span>
              ) : (
                <span className="flex items-center gap-1.5 text-[10px] text-slate-400 uppercase tracking-widest shrink-0">
                  <span className="w-2 h-2 rounded-full bg-slate-500" /> {finished ? 'Finished' : 'Polling saved log'}
                </span>
              )}
              {source && (
                <span className="text-xs sm:text-[10px] text-slate-500 uppercase tracking-wider shrink-0 border border-white/10 rounded px-1 py-0.5">
                  {SOURCE_LABELS[source] ?? source}
                </span>
              )}
            </div>
          </div>
          <button
            onClick={() => missionId && downloadMissionLog(missionId, logs, missionResult)}
            className="min-h-11 px-3 flex items-center gap-1 text-[10px] font-black uppercase tracking-widest text-slate-400 hover:text-slate-200"
          >
            <Download size={12} /> Download
          </button>
        </div>

        <div ref={scrollRef} className="flex-1 overflow-y-auto p-4 custom-scrollbar">
          <MissionTimeline events={logs} showPayloads limit={Infinity} emptyText="No events yet." />
          {error && (
            <div className="flex items-center gap-2 text-amber-400/80 pt-2 text-xs border-l-2 border-amber-500/40 pl-2">
              <span>{error}</span>
            </div>
          )}
          {isConnected && !finished && (
            <div className="flex items-center gap-2 text-slate-500 pt-2 opacity-50 text-xs">
              <Loader size={12} className="animate-spin" /> Waiting for the next step...
            </div>
          )}
        </div>

        {finished && missionResult && (
          <div className="border-t border-white/10">
            <div className="bg-white/5 px-3 py-1.5 border-b border-white/10 flex items-center gap-2">
              <span className={`px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-widest ${
                missionStatus === 'completed' ? 'bg-emerald-500/10 text-emerald-400' : 'bg-red-500/10 text-red-400'
              }`}>
                {missionStatus}
              </span>
              <span className="text-[10px] font-bold uppercase tracking-widest text-slate-400">Result</span>
            </div>
            <div className="max-h-32 overflow-y-auto p-3 custom-scrollbar text-xs font-mono text-emerald-300/80 whitespace-pre-wrap break-words bg-black/30">
              {missionResult}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
