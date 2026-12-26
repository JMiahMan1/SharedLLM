import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronRight, Droplets } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { localDay } from '../../lib/healthHub';
import MetricCard from './MetricCard';

interface Props {
  onOpen?: () => void;
}

/** The dashboard Water card, with the quick-add buttons kept one tap away. */
export default function WaterCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState('');
  const { data: summary, isLoading, isError } = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });

  const addWater = useMutation({
    mutationFn: (ml: number) =>
      api.addHealthMetrics([
        {
          metric: 'water',
          value: ml,
          unit: 'ml',
          recorded_at: new Date().toISOString(),
          source: 'manual',
        },
      ]),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['health-summary', day] });
    },
    onError: (error: Error) => toast.error(error.message || 'Could not log water'),
  });

  if (isLoading) return <div className="h-40 skeleton rounded-2xl" data-testid="water-card" aria-hidden />;

  const water = summary?.water;
  const logged = Boolean(water?.logged);

  return (
    <MetricCard
      testId="water-card"
      title="Water"
      icon={Droplets}
      value={water ? `${(water.ml ?? 0).toLocaleString()} ml` : 'Nothing logged'}
      caption={
        isError
          ? 'Water could not be loaded.'
          : water?.goal_ml
            ? `${logged ? 'of' : 'Goal'} ${water.goal_ml.toLocaleString()} ml`
            : 'Set a goal in Health.'
      }
      onOpen={undefined}
    >
      <div className="h-2 overflow-hidden rounded-full bg-white/[0.06]" aria-hidden>
        <div className="h-full rounded-full bg-sky-500" style={{ width: `${water?.percent ?? 0}%` }} />
      </div>
      <div className="flex flex-wrap gap-2">
        {[250, 500].map((ml) => (
          <button
            key={ml}
            type="button"
            onClick={() => addWater.mutate(ml)}
            disabled={addWater.isPending}
            data-testid={`add-water-${ml}`}
            className="min-h-11 rounded-xl border border-white/10 bg-white/[0.03] px-3 text-xs font-semibold text-slate-300 hover:text-white disabled:opacity-50"
          >
            +{ml} ml
          </button>
        ))}
        <div className="flex min-w-[8.5em] flex-1 gap-1">
          <input
            type="number"
            min={1}
            max={5000}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="Custom water amount in millilitres"
            placeholder="ml"
            className="glass-input h-11 w-full min-w-0 px-2 text-base"
          />
          <button
            type="button"
            onClick={() => {
              const ml = Number(draft);
              if (!Number.isFinite(ml) || ml <= 0) {
                toast.error('Enter an amount in millilitres');
                return;
              }
              addWater.mutate(ml);
              setDraft('');
            }}
            disabled={addWater.isPending}
            className="glass-button min-h-11 px-3 text-xs"
          >
            Add
          </button>
        </div>
      </div>
      {onOpen && (
        <button
          type="button"
          onClick={onOpen}
          className="flex min-h-11 w-full items-center justify-between rounded-xl border border-white/10 bg-white/[0.03] px-3 text-xs font-semibold text-slate-300 hover:text-white"
        >
          Open food and water
          <ChevronRight size={14} />
        </button>
      )}
    </MetricCard>
  );
}
