import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CircleDot } from 'lucide-react';
import { api } from '../../services/api';
import { localDay } from '../../lib/healthHub';
import { stepsSummary } from '../../lib/healthMetrics';
import { pedometerQueryOptions, stepsQueryKey } from '../../lib/healthQueries';
import ActivityRings, { type RingInput } from './ActivityRings';
import MetricCard from './MetricCard';

interface Props {
  /** Tap through to the existing detail view. Omit in edit mode. */
  onOpen?: () => void;
}

/**
 * The dashboard Rings card.
 *
 * Reuses ActivityRings rather than drawing a second ring component. Each ring
 * is a real goal the person can act on: steps today, active minutes this week,
 * and water today. A ring whose goal is not set is left out instead of being
 * drawn as a confident zero out of zero.
 */
export default function RingsCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);

  const stepsQuery = useQuery({
    queryKey: stepsQueryKey(),
    queryFn: () => api.getDailySteps(undefined, 7),
    ...pedometerQueryOptions,
  });
  const activeQuery = useQuery({
    queryKey: ['health-active-minutes', day],
    queryFn: () => api.getHealthActiveMinutes(day),
    staleTime: 120_000,
  });
  const summaryQuery = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });

  const pending = stepsQuery.isPending || activeQuery.isPending || summaryQuery.isPending;

  const rings = useMemo<RingInput[]>(() => {
    const out: RingInput[] = [];
    if (stepsQuery.data) {
      const summary = stepsSummary(stepsQuery.data);
      if (summary.hasData) {
        out.push({
          id: 'steps',
          label: 'Steps',
          actual: summary.today,
          goal: summary.goal,
          unit: 'steps',
        });
      }
    }
    const active = activeQuery.data;
    if (active?.target_minutes && active.target_minutes > 0) {
      out.push({
        id: 'active',
        label: 'Active',
        actual: active.total_minutes ?? 0,
        goal: active.target_minutes,
        unit: 'min',
      });
    }
    const water = summaryQuery.data?.water;
    if (water?.goal_ml && water.goal_ml > 0) {
      out.push({
        id: 'water',
        label: 'Water',
        actual: water.ml ?? 0,
        goal: water.goal_ml,
        unit: 'ml',
      });
    }
    return out;
  }, [stepsQuery.data, activeQuery.data, summaryQuery.data]);

  if (pending) {
    return <div className="h-44 skeleton rounded-2xl" data-testid="rings-card" aria-hidden />;
  }

  const failed = stepsQuery.isError && activeQuery.isError && summaryQuery.isError;
  const stepsMissing = stepsQuery.isSuccess && !stepsSummary(stepsQuery.data).hasData;

  return (
    <MetricCard
      testId="rings-card"
      title="Rings"
      icon={CircleDot}
      caption={
        failed
          ? 'Rings could not be loaded.'
          : rings.length
            ? 'Goal progress today'
            : 'No goals to compare yet.'
      }
      onOpen={onOpen}
      openLabel="Open activity rings"
    >
      {rings.length > 0 && (
        <div className="flex w-full flex-1 items-center justify-center">
          <ActivityRings
            rings={rings}
            size={88}
            showThinNote={false}
            baselineMinDays={null}
            fit
          />
        </div>
      )}
      {stepsMissing && (
        <p className="text-[11px] text-slate-400" data-testid="rings-steps-missing">
          No step data recorded yet. Active minutes may come from heart rate or a device.
        </p>
      )}
    </MetricCard>
  );
}
