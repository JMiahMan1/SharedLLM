import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, Sparkles, Sun } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import {
  CHECKIN_WORDS,
  SORE_WORDS,
  confidenceLabel,
  localDay,
  scoreTone,
} from '../../lib/healthHub';
import type { HealthCheckin } from '../../types/api';
import MetricCard from './MetricCard';
import CheckinScaleRow from './CheckinScaleRow';

interface Props {
  showReadiness?: boolean;
  showCheckin?: boolean;
}

/**
 * Readiness and the morning check-in, together on one card.
 *
 * Readiness interprets the evidence the family already has. The check-in is the
 * fallback when there is no wearable, so the two stay in one place instead of
 * making the person hunt for the question that feeds the score.
 */
export default function ReadinessCard({ showReadiness = true, showCheckin = true }: Props) {
  const day = useMemo(() => localDay(), []);
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<{
    energy?: number | null;
    mood?: number | null;
    soreness?: number | null;
  }>({});

  const { data: summary, isLoading, isError, refetch } = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });

  const checkin: HealthCheckin | null = summary?.checkin ?? null;
  const energy = draft.energy !== undefined ? draft.energy : (checkin?.energy ?? null);
  const mood = draft.mood !== undefined ? draft.mood : (checkin?.mood ?? null);
  const soreness = draft.soreness !== undefined ? draft.soreness : (checkin?.soreness ?? null);

  const saveCheckin = useMutation({
    mutationFn: () =>
      api.saveCheckin(day, {
        ...(energy !== null ? { energy } : {}),
        ...(mood !== null ? { mood } : {}),
        ...(soreness !== null ? { soreness } : {}),
      }),
    onSuccess: () => {
      toast.success('Check-in saved');
      setDraft({});
      void queryClient.invalidateQueries({ queryKey: ['health-summary', day] });
      void queryClient.invalidateQueries({ queryKey: ['health-checkins'] });
    },
    onError: (error: Error) => toast.error(error.message || 'Could not save the check-in'),
  });

  if (isLoading) return <div className="h-44 skeleton rounded-2xl" data-testid="readiness-card" aria-hidden />;

  const readiness = summary?.readiness ?? null;
  const tone = scoreTone(readiness?.score);

  return (
    <MetricCard
      testId="readiness-card"
      title={showReadiness ? 'Readiness' : 'Morning check-in'}
      icon={Sun}
      value={showReadiness ? (readiness ? readiness.score : 'No score') : undefined}
      unit={showReadiness && readiness ? 'of 100' : undefined}
      caption={
        showReadiness
          ? readiness
            ? `${readiness.label}: ${readiness.detail}`
            : 'Log last night sleep or answer the check-in below. A score appears as soon as there is something real to interpret.'
          : undefined
      }
    >
      {showReadiness && readiness && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className={`text-sm font-semibold capitalize ${tone.text}`}>{readiness.label}</span>
          <span className="text-[10px] uppercase tracking-wider text-slate-500">
            {readiness.confidence} confidence
          </span>
          {confidenceLabel(readiness) && (
            <span className="w-full text-[11px] text-slate-500">{confidenceLabel(readiness)}</span>
          )}
          {readiness.missing.length > 0 && (
            <span className="w-full text-[11px] text-slate-500">Missing: {readiness.missing.join(', ')}.</span>
          )}
        </div>
      )}

      {showReadiness && !readiness && isError && (
        <div className="flex items-center gap-2">
          <p className="text-xs text-amber-300">Readiness could not be loaded.</p>
          <button type="button" onClick={() => void refetch()} className="glass-button min-h-11 px-3 text-xs">
            Try again
          </button>
        </div>
      )}

      {showCheckin && (
        <div className="space-y-2 border-t border-white/5 pt-3" data-testid="checkin-card">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Morning check-in</p>
            {checkin && <span className="text-[10px] text-emerald-300">Saved today</span>}
          </div>
          <p className="text-[11px] text-slate-500">Two taps is enough. With no watch, this is the signal readiness uses.</p>
          <CheckinScaleRow
            label="Energy"
            value={energy}
            onChange={(value) => setDraft((d) => ({ ...d, energy: value }))}
            words={CHECKIN_WORDS}
            testId="checkin-energy"
          />
          <CheckinScaleRow
            label="Mood"
            value={mood}
            onChange={(value) => setDraft((d) => ({ ...d, mood: value }))}
            words={CHECKIN_WORDS}
            testId="checkin-mood"
          />
          <CheckinScaleRow
            label="Soreness"
            value={soreness}
            onChange={(value) => setDraft((d) => ({ ...d, soreness: value }))}
            words={SORE_WORDS}
            testId="checkin-soreness"
          />
          <button
            type="button"
            onClick={() => saveCheckin.mutate()}
            disabled={saveCheckin.isPending || (energy === null && mood === null && soreness === null)}
            data-testid="save-checkin"
            className="glass-button flex min-h-11 w-full items-center justify-center gap-2 text-xs font-semibold disabled:opacity-50"
          >
            {saveCheckin.isPending ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}
            {checkin ? 'Update check-in' : 'Save check-in'}
          </button>
        </div>
      )}
    </MetricCard>
  );
}
