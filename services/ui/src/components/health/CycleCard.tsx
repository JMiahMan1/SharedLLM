import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Droplets, Lock } from 'lucide-react';
import { api } from '../../services/api';
import { formatDayLabel, localDay } from '../../lib/healthHub';
import MetricCard from './MetricCard';

interface Props {
  onOpen?: () => void;
}

/**
 * The cycle card appears only for someone who has turned cycle tracking on.
 * It shows the estimated phase and next period, and opens the dedicated cycle
 * calendar where the private period log, symptoms and sharing live.
 */
export default function CycleCard({ onOpen }: Props) {
  const today = useMemo(() => localDay(), []);
  const { data, isLoading } = useQuery({
    queryKey: ['health-cycle', today],
    queryFn: () => api.getHealthCycle(today),
    staleTime: 60_000,
  });

  if (isLoading) return <div className="h-32 skeleton rounded-2xl" data-testid="cycle-card" aria-hidden />;
  if (!data?.applicable || !data.enabled || !data.summary) return null;

  const summary = data.summary;
  const next = summary.next_period_start ? formatDayLabel(summary.next_period_start) : null;

  return (
    <MetricCard
      testId="cycle-card"
      title="Cycle"
      icon={Droplets}
      value={summary.phase_label || summary.phase}
      caption={
        summary.cycle_day !== null
          ? `Cycle day ${summary.cycle_day}${next ? `, next period ${next}` : ''}`
          : next
            ? `Next period ${next}`
            : 'A calendar estimate from your logged periods.'
      }
    >
      <p className="text-xs leading-relaxed text-slate-400">{summary.detail}</p>
      {summary.irregular && (
        <p className="text-[10px] text-amber-300/90">
          Your logged cycles vary widely; treat dates as a loose estimate.
        </p>
      )}
      <p className="flex items-center gap-1 text-[10px] text-slate-500">
        <Lock size={10} /> Private. Only you, plus anyone you explicitly share with.
      </p>
      {onOpen && (
        <button
          type="button"
          onClick={onOpen}
          className="flex min-h-11 w-full items-center justify-between rounded-xl border border-white/10 bg-white/[0.03] px-3 text-xs font-semibold text-slate-300 hover:text-white"
        >
          Open cycle calendar
          <ChevronRight size={14} />
        </button>
      )}
    </MetricCard>
  );
}
