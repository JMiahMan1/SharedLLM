import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Mic2, Radio, Square, Volume2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import type { WakeVoiceRetrainSession, WakeVoiceRetrainState } from '../../lib/wakeVoice';

const SAT_QUERY = ['wake-voice', 'retrain', 'satellites'] as const;
const SESSION_QUERY = (satellite: string) => ['wake-voice', 'retrain', 'session', satellite] as const;

function isActive(state: WakeVoiceRetrainState | string | undefined): boolean {
  return state === 'capturing';
}

function sessionLine(session: WakeVoiceRetrainSession | null): string {
  if (!session) return 'No retraining session yet.';
  if (session.state === 'capturing') {
    const style = session.style ? ` - ${session.style}` : '';
    return `Listening on ${session.satellite_name || 'the satellite'}${style} - ${session.takes_done} of ${session.takes_total} takes saved.`;
  }
  if (session.state === 'complete') {
    return `Done - ${session.takes_done} of ${session.takes_total} takes saved for ${session.person}. Ready for the next training run.`;
  }
  if (session.state === 'cancelled') {
    return `Stopped. ${session.takes_done} take${session.takes_done === 1 ? '' : 's'} saved${session.detail ? ` (${session.detail})` : ''}.`;
  }
  return `Session ended${session.detail ? `: ${session.detail}` : ''}. ${session.takes_done} take${session.takes_done === 1 ? '' : 's'} saved.`;
}

/**
 * Settings > Voice: a parent/admin starts a guided "say Hey Jarvis" session on a
 * voice satellite. The satellite speaks the prompts; the raw utterance audio is
 * saved locally as positive training clips (never the transcript, never the LLM).
 */
export default function WakeVoiceRetrainPanel() {
  const queryClient = useQueryClient();
  const family = useQuery({ queryKey: ['family'], queryFn: () => api.getFamily(), staleTime: 60_000, retry: false });
  const sats = useQuery({
    queryKey: SAT_QUERY,
    queryFn: () => api.getWakeVoiceRetrainSatellites(),
    staleTime: 10_000,
    refetchInterval: 10_000,
    retry: false,
  });
  const people = useMemo(() => (family.data ?? []).filter((member) => member && member.username), [family.data]);
  const satellites = sats.data ?? [];
  const [person, setPerson] = useState('');
  const [satellite, setSatellite] = useState('');
  const selectedPerson = person || people[0]?.username || '';
  const eligible = satellites.filter((s) => s.eligible);
  const selectedSatellite = satellite || eligible[0]?.entry_id || satellites[0]?.entry_id || '';
  const current = satellites.find((s) => s.entry_id === selectedSatellite) ?? null;

  const sessionQuery = useQuery({
    queryKey: SESSION_QUERY(selectedSatellite),
    queryFn: () => api.getWakeVoiceRetrainSession(selectedSatellite),
    enabled: Boolean(selectedSatellite),
    refetchInterval: (query) => (isActive(query.state.data?.state) ? 2000 : false),
    retry: false,
  });
  const session = sessionQuery.data ?? current?.session ?? null;
  const active = isActive(session?.state);

  // Toast once per terminal transition (complete/failed/cancelled).
  const lastState = useRef<string>('');
  useEffect(() => {
    const key = session ? `${session.session_id}:${session.state}:${session.takes_done}` : '';
    if (!session || key === lastState.current) return;
    if (session.state === 'complete') {
      toast.success(`Wake word takes saved (${session.takes_done}). Ready for training.`);
      void queryClient.invalidateQueries({ queryKey: ['wake-voice', 'summary'] });
    } else if (session.state === 'failed') {
      toast.error(`Retraining session ended: ${session.detail || 'something went wrong'}`);
    } else if (session.state === 'cancelled') {
      toast('Retraining session stopped.');
    }
    lastState.current = key;
  }, [session, queryClient]);

  const start = useMutation({
    mutationFn: () => api.startWakeVoiceRetrain(selectedSatellite, selectedPerson),
    onSuccess: async () => {
      toast.success('Retraining session started. Listen to the satellite for prompts.');
      await queryClient.invalidateQueries({ queryKey: SAT_QUERY });
      await queryClient.invalidateQueries({ queryKey: SESSION_QUERY(selectedSatellite) });
    },
    onError: (err) => toast.error(`Could not start the session: ${errorText(err, 'no reason given')}`),
  });

  const cancel = useMutation({
    mutationFn: () => api.cancelWakeVoiceRetrain(selectedSatellite),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: SAT_QUERY });
      await queryClient.invalidateQueries({ queryKey: SESSION_QUERY(selectedSatellite) });
    },
    onError: (err) => toast.error(`Could not stop the session: ${errorText(err, 'no reason given')}`),
  });

  const canStart = Boolean(selectedSatellite && selectedPerson && current?.eligible && !active && !start.isPending);

  return (
    <section className="glass-panel space-y-3 rounded-2xl p-4" aria-labelledby="wake-voice-retrain-heading" data-testid="wake-voice-retrain">
      <div className="px-1">
        <h2 id="wake-voice-retrain-heading" className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
          <Radio size={16} className="text-purple-400" />
          Retrain with a voice satellite
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          The satellite talks you through a few &quot;Hey Jarvis&quot; takes and saves the raw audio on this household
          server for training. No transcript, no chat command, and nothing leaves this network. Only do this with the
          person named below.
        </p>
      </div>

      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-slate-400">
          Person
          <select
            className="glass-input mt-1 min-h-11 w-full px-3 text-base sm:text-sm"
            value={selectedPerson}
            onChange={(event) => setPerson(event.target.value)}
            disabled={!people.length || active}
            data-testid="wake-voice-retrain-person"
          >
            {!people.length && <option value="">No family members loaded</option>}
            {people.map((member) => (
              <option key={member.username} value={member.username}>
                {member.display_name || member.username}{member.is_minor ? ' (child)' : ''}
              </option>
            ))}
          </select>
        </label>

        <label className="text-xs text-slate-400">
          Voice satellite
          <select
            className="glass-input mt-1 min-h-11 w-full px-3 text-base sm:text-sm"
            value={selectedSatellite}
            onChange={(event) => setSatellite(event.target.value)}
            disabled={!satellites.length || active}
            data-testid="wake-voice-retrain-satellite"
          >
            {!satellites.length && <option value="">No voice satellites found</option>}
            {satellites.map((sat) => (
              <option key={sat.entry_id} value={sat.entry_id} disabled={!sat.eligible && sat.entry_id !== selectedSatellite}>
                {sat.title || sat.name}{sat.area ? ` (${sat.area})` : ''}{sat.eligible ? '' : ' - not ready'}
              </option>
            ))}
          </select>
        </label>
      </div>

      {current && !current.eligible && !active && (
        <p className="text-xs text-amber-300" data-testid="wake-voice-retrain-ineligible">
          This satellite can&apos;t run a session right now: {current.reason || 'not ready'}.
        </p>
      )}

      {!satellites.length && !sats.isLoading && (
        <p className="text-xs text-slate-400" data-testid="wake-voice-retrain-empty">
          No voice satellite is available. You can still record takes with the browser recorder above.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => start.mutate()}
          disabled={!canStart}
          className="glass-btn-primary min-h-11 px-4 text-sm disabled:opacity-50"
          data-testid="wake-voice-retrain-start"
        >
          <Mic2 size={14} className="mr-2 inline" />
          {active ? 'Session running...' : 'Start retraining session'}
        </button>
        {active && (
          <button
            type="button"
            onClick={() => cancel.mutate()}
            disabled={cancel.isPending}
            className="flex min-h-11 items-center gap-2 rounded-lg bg-white/10 px-4 text-sm text-slate-200"
            data-testid="wake-voice-retrain-cancel"
          >
            <Square size={14} /> Stop
          </button>
        )}
        {session && (
          <span className="text-xs text-slate-400" data-testid="wake-voice-retrain-progress">
            {session.takes_done} / {session.takes_total} takes
          </span>
        )}
      </div>

      <div className="rounded-xl bg-white/5 p-3 text-sm text-slate-200" data-testid="wake-voice-retrain-status" aria-live="polite">
        <div className="flex items-start gap-2">
          <Volume2 size={16} className="mt-0.5 shrink-0 text-purple-300" />
          <p>{sessionLine(session)}</p>
        </div>
        {session?.state === 'complete' && (
          <p className="mt-2 text-xs text-emerald-300">Clips are saved and ready for the next training run (training is a separate step).</p>
        )}
      </div>
    </section>
  );
}
