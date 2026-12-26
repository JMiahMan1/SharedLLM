import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../services/api';
import { localDay, shiftDay } from '../../lib/healthHub';
import {
  DETAIL_RANGE_DAYS,
  DETAIL_RANGE_LABEL,
  buildDetailBuckets,
  detailStats,
  goalPerBucket,
  rangeChangeInsight,
  sampleDay,
} from '../../lib/healthDetailRanges';
import HealthRangeChart from './HealthRangeChart';
import StepRangeSelector from './StepRangeSelector';
import type { StepRange } from '../../types/api';

interface Props {
  /** Health service metric name, e.g. `water` or `sleep_duration`. */
  metric: string;
  /** The metric in plain words, e.g. "water" or "sleep". */
  noun: string;
  /** The daily target, drawn as a goal line. */
  dailyGoal?: number;
  formatValue: (value: number) => string;
  accent?: 'sky' | 'purple' | 'emerald' | 'amber';
  /** Prefix for test ids, e.g. `water-detail`. */
  testId: string;
  /** Wording for a bucket, used above the average, e.g. "day". */
  bucketNoun?: string;
}

/**
 * The day / week / month / 3-month / year history block shared by detail pages.
 *
 * It reads the health service's metric history (the same API the profile uses
 * for weight and heart rate), folds it in the browser, and shows a total, an
 * average, a best bucket, a goal line and one plain-language comparison. No
 * page has to re-implement any of that, and a metric with no history says so
 * rather than drawing a confident row of zeros.
 */
export default function HealthRangePanel({
  metric,
  noun,
  dailyGoal = 0,
  formatValue,
  accent = 'purple',
  testId,
  bucketNoun = 'day',
}: Props) {
  const [range, setRange] = useState<StepRange>('W');
  const days = DETAIL_RANGE_DAYS[range];
  const fetchDays = Math.min(365, days * 2);
  const endDay = localDay();

  const query = useQuery({
    queryKey: ['health-metric-history', metric, fetchDays],
    queryFn: () => api.getHealthMetrics(metric, fetchDays),
    staleTime: 5 * 60_000,
  });

  const samples = useMemo(() => query.data?.samples ?? [], [query.data]);
  const currentStart = shiftDay(endDay, -(days - 1));
  const previousStart = shiftDay(currentStart, -days);

  const current = useMemo(
    () => samples.filter((sample) => sampleDay(sample) >= currentStart),
    [samples, currentStart],
  );
  const previous = useMemo(
    () =>
      samples.filter((sample) => {
        const day = sampleDay(sample);
        return day >= previousStart && day < currentStart;
      }),
    [samples, previousStart, currentStart],
  );

  const buckets = useMemo(() => buildDetailBuckets(current, range, endDay), [current, range, endDay]);
  const stats = useMemo(() => detailStats(buckets), [buckets]);
  const previousTotal = useMemo(
    () => previous.reduce((total, sample) => total + Number(sample.value || 0), 0),
    [previous],
  );
  const insight = rangeChangeInsight(stats.total, previousTotal, noun, range);

  const periodLabel = DETAIL_RANGE_LABEL[range];
  const unitNoun =
    range === '3M' ? `week` : range === 'Y' ? `month` : range === 'D' ? 'hour' : bucketNoun;

  return (
    <section className="space-y-3 sm:space-y-4" data-testid={`${testId}-history`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">History</h2>
          <p className="mt-0.5 text-xs text-slate-500 capitalize">{periodLabel}</p>
        </div>
        <StepRangeSelector value={range} onChange={setRange} narrow />
      </div>

      {query.isLoading && !query.data ? (
        <div className="h-36 skeleton rounded-xl" aria-hidden />
      ) : query.isError ? (
        <p data-testid={`${testId}-history-error`} className="text-xs text-red-300">
          Could not load {noun} history.
        </p>
      ) : stats.activeBuckets === 0 ? (
        <p data-testid={`${testId}-history-empty`} className="text-xs text-slate-500">
          No {noun} recorded {periodLabel}.
        </p>
      ) : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2 sm:gap-3" data-testid={`${testId}-history-stats`}>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] px-3 py-2">
              <p className="text-xs uppercase tracking-wider text-slate-500">Total</p>
              <p data-testid={`${testId}-history-total`} className="mt-0.5 text-lg font-bold tabular-nums text-white">
                {formatValue(stats.total)}
              </p>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] px-3 py-2">
              <p className="text-xs uppercase tracking-wider text-slate-500">
                {range === 'D' ? 'Busiest hour' : `Average ${unitNoun}`}
              </p>
              <p data-testid={`${testId}-history-average`} className="mt-0.5 text-lg font-bold tabular-nums text-white">
                {range === 'D'
                  ? stats.best?.label ?? '-'
                  : stats.activeBuckets
                    ? formatValue(stats.average)
                    : '-'}
              </p>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] px-3 py-2">
              <p className="text-xs uppercase tracking-wider text-slate-500">
                {range === 'D' ? 'Peak' : `Best ${unitNoun}`}
              </p>
              <p data-testid={`${testId}-history-best`} className="mt-0.5 break-words [overflow-wrap:anywhere] text-lg font-bold tabular-nums text-white" title={stats.best?.label}>
                {stats.best ? formatValue(stats.best.value) : '-'}
              </p>
              {stats.best && (
                <p className="break-words [overflow-wrap:anywhere] text-xs text-slate-500" title={stats.best.label}>
                  {stats.best.label}
                </p>
              )}
            </div>
          </div>

          <HealthRangeChart
            buckets={buckets}
            goal={goalPerBucket(range, dailyGoal)}
            formatValue={formatValue}
            label={`${noun} by ${unitNoun}`}
            accent={accent}
          />

          {insight && (
            <p
              data-testid={`${testId}-history-insight`}
              className="rounded-lg border border-purple-500/20 bg-purple-500/10 px-3 py-2 text-xs font-medium text-purple-100"
            >
              {insight}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
