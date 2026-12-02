import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Footprints } from 'lucide-react';
import { api } from '../../services/api';
import { localDay } from '../../lib/healthHub';
import {
  dailyStepSeries,
  formatCount,
  formatMiles,
  milesFromSteps,
  stepLengthM,
  stepsSummary,
} from '../../lib/healthMetrics';
import { pedometerQueryOptions, stepsQueryKey } from '../../lib/healthQueries';
import type { StepRangeBucket } from '../../types/api';
import MetricCard from './MetricCard';
import StepHistoryChart from './StepHistoryChart';

interface Props {
  /** Tap through to the existing detail view. Omit in edit mode. */
  onOpen?: () => void;
}

/**
 * The dashboard Steps card.
 *
 * Today's count, the seven-day average, the best day and an estimated distance,
 * plus the shared step chart as a sparkline. The arithmetic comes from
 * lib/healthMetrics, the same helpers the Health page and the dashboard widget
 * use, so the three surfaces cannot disagree about the same day.
 */
export default function StepsCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);

  const stepsQuery = useQuery({
    queryKey: stepsQueryKey(),
    queryFn: () => api.getDailySteps(undefined, 7),
    ...pedometerQueryOptions,
  });
  const profileQuery = useQuery({
    queryKey: ['health-profile'],
    queryFn: () => api.getHealthProfile(),
    staleTime: 5 * 60_000,
    retry: false,
  });

  const data = stepsQuery.data ?? null;
  const summary = useMemo(() => stepsSummary(data), [data]);
  const series = useMemo(
    () => dailyStepSeries(data?.daily_steps, 7, day),
    [data, day],
  );

  // A day absent from daily_steps is missing data, not a zero-step day. The
  // shared chart draws those differently, which is why the distinction is kept.
  const buckets = useMemo<StepRangeBucket[]>(() => {
    const recorded = data?.daily_steps ?? {};
    return series.map((point) => {
      const hasReading = Object.prototype.hasOwnProperty.call(recorded, point.date);
      return {
        label: point.weekday,
        start: point.date,
        end: point.date,
        steps: point.steps,
        days_missing: hasReading ? 0 : 1,
        days_recorded: hasReading ? 1 : 0,
        complete: hasReading,
      };
    });
  }, [series, data]);

  const recorded = useMemo(() => series.filter((point) => point.steps > 0), [series]);
  const weekAvg = recorded.length
    ? Math.round(recorded.reduce((sum, point) => sum + point.steps, 0) / recorded.length)
    : null;
  const weekBest = recorded.length ? Math.max(...recorded.map((point) => point.steps)) : null;

  const stepM = stepLengthM(profileQuery.data?.height_cm, profileQuery.data?.sex);
  const todayMiles = data == null ? null : milesFromSteps(summary.today, stepM);

  if (stepsQuery.isPending) {
    return <div className="h-44 skeleton rounded-2xl" data-testid="steps-card" aria-hidden />;
  }

  const caption = stepsQuery.isError
    ? 'Steps could not be loaded.'
    : summary.hasData
      ? summary.reachedGoal
        ? `Goal reached, ${formatCount(summary.today - summary.goal)} above ${formatCount(summary.goal)}`
        : `of ${formatCount(summary.goal)} goal, ${formatCount(summary.remaining)} to go`
      : 'Nothing recorded yet. Walk a little and this fills in.';

  return (
    <MetricCard
      testId="steps-card"
      title="Steps"
      icon={Footprints}
      value={summary.hasData ? formatCount(summary.today) : 'No data'}
      unit={summary.hasData ? 'steps' : undefined}
      caption={caption}
      onOpen={onOpen}
      openLabel="Open step history"
    >
      {summary.hasData && <StepHistoryChart buckets={buckets} className="w-full" />}

      {summary.hasData && (
        <dl className="grid grid-cols-3 gap-2" data-testid="steps-tiles">
          {[
            { key: 'avg', label: '7-day avg', value: weekAvg == null ? 'No data' : formatCount(weekAvg) },
            {
              key: 'best',
              label: 'Best day',
              value: weekBest == null ? 'No data' : formatCount(weekBest),
            },
            {
              key: 'miles',
              label: 'Miles today (est.)',
              value: todayMiles == null ? 'No data' : formatMiles(todayMiles),
            },
          ].map((tile) => (
            <div
              key={tile.key}
              className="rounded-lg border border-white/5 bg-white/[0.03] p-2"
              data-testid={`steps-tile-${tile.key}`}
            >
              <dt className="text-[10px] leading-tight text-slate-500">{tile.label}</dt>
              <dd className="mt-0.5 text-sm font-semibold tabular-nums text-white">{tile.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </MetricCard>
  );
}
