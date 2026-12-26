import { useMemo, useState } from 'react';
import {
  DETAIL_RANGE_DAYS,
  DETAIL_RANGE_LABEL,
  buildPointBuckets,
  detailStats,
  goalPerBucket,
  rangeChangeInsight,
  type DayPoint,
} from '../../lib/healthDetailRanges';
import { localDay, shiftDay } from '../../lib/healthHub';
import HealthRangeChart from './HealthRangeChart';
import StepRangeSelector from './StepRangeSelector';
import type { StepRange } from '../../types/api';

interface Props {
  /**
   * At least twice the selected range, oldest first or not: the panel slices
   * the current window and the one before it for the comparison sentence.
   */
  points: DayPoint[];
  /** Prefix for test ids, e.g. `sleep-detail`. */
  testId: string;
  /** The metric in plain words, e.g. "sleep" or "calories". */
  noun: string;
  formatValue: (value: number) => string;
  /** The target for one day. Drawn as a goal line. */
  goal?: number;
  accent?: 'sky' | 'purple' | 'emerald' | 'amber';
  /** Sum a bucket, or keep it in the metric's own per-day unit. */
  mode?: 'sum' | 'average';
  /** Wording for one bucket above the average, e.g. "night". */
  bucketNoun?: string;
  /** Ranges with real data. Defaults to all five. */
  ranges?: StepRange[];
  /** The range shown first. */
  initialRange?: StepRange;
  /** Controlled selected range. Omit to let the panel own it. */
  range?: StepRange;
  /** Called when the person picks another range. */
  onRangeChange?: (range: StepRange) => void;
  loading?: boolean;
  error?: boolean;
}

/**
 * The day / week / month history block for the detail pages.
 *
 * It takes a plain series of day totals, folds it into the selected bucket,
 * and shows the total, the average, the best bucket, the goal line and one
 * plain-language comparison with the window before. A metric with no history
 * says so rather than drawing a confident row of zeros.
 */
export default function DetailHistory({
  points,
  testId,
  noun,
  formatValue,
  goal = 0,
  accent = 'purple',
  mode = 'sum',
  bucketNoun = 'day',
  ranges,
  initialRange = 'W',
  range: controlledRange,
  onRangeChange,
  loading = false,
  error = false,
}: Props) {
  const [ownRange, setOwnRange] = useState<StepRange>(initialRange);
  const range = controlledRange ?? ownRange;
  const setRange = (next: StepRange) => {
    setOwnRange(next);
    onRangeChange?.(next);
  };
  const days = DETAIL_RANGE_DAYS[range];
  const endDay = useMemo(() => localDay(), []);
  const currentStart = shiftDay(endDay, -(days - 1));
  const previousStart = shiftDay(currentStart, -days);

  const current = useMemo(
    () => points.filter((point) => point.day.slice(0, 10) >= currentStart && point.day.slice(0, 10) <= endDay),
    [points, currentStart, endDay],
  );
  const previous = useMemo(
    () =>
      points.filter((point) => {
        const day = point.day.slice(0, 10);
        return day >= previousStart && day < currentStart;
      }),
    [points, previousStart, currentStart],
  );

  const buckets = useMemo(() => buildPointBuckets(current, range, endDay, mode), [current, range, endDay, mode]);
  const stats = useMemo(() => detailStats(buckets), [buckets]);
  const previousTotal = useMemo(
    () => previous.reduce((total, point) => total + (Number.isFinite(point.value) ? point.value : 0), 0),
    [previous],
  );
  const insight = rangeChangeInsight(stats.total, previousTotal, noun, range);

  const periodLabel = DETAIL_RANGE_LABEL[range];
  const unitNoun = range === 'D' ? 'hour' : range === '3M' ? 'week' : range === 'Y' ? 'month' : bucketNoun;
  const goalLine = mode === 'average' ? goal : goalPerBucket(range, goal);

  return (
    <section className="space-y-3 sm:space-y-4" data-testid={`${testId}-history`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">History</h2>
          <p className="mt-0.5 text-xs capitalize text-slate-500">{periodLabel}</p>
        </div>
        <StepRangeSelector value={range} onChange={setRange} narrow only={ranges} />
      </div>

      {loading ? (
        <div className="h-36 skeleton rounded-xl" aria-hidden />
      ) : error ? (
        <p data-testid={`${testId}-history-error`} className="text-xs text-red-300">
          Could not load {noun} history.
        </p>
      ) : stats.activeBuckets === 0 ? (
        <p data-testid={`${testId}-history-empty`} className="text-xs text-slate-500">
          No {noun} recorded {periodLabel}.
        </p>
      ) : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-1.5 sm:gap-3" data-testid={`${testId}-history-stats`}>
            <div className="min-w-0 rounded-xl border border-white/5 bg-white/[0.02] px-2 py-2 sm:px-3">
              <p className="text-xs uppercase tracking-wider text-slate-500">Total</p>
              <p
                data-testid={`${testId}-history-total`}
                className="mt-0.5 text-sm font-bold tabular-nums text-white sm:text-lg"
              >
                {formatValue(stats.total)}
              </p>
            </div>
            <div className="min-w-0 rounded-xl border border-white/5 bg-white/[0.02] px-2 py-2 sm:px-3">
              <p className="text-xs uppercase tracking-wider text-slate-500">
                {range === 'D' ? 'Busiest hour' : `Average ${unitNoun}`}
              </p>
              <p
                data-testid={`${testId}-history-average`}
                className="mt-0.5 text-sm font-bold tabular-nums text-white sm:text-lg"
              >
                {range === 'D'
                  ? stats.best?.label ?? '-'
                  : stats.activeBuckets
                    ? formatValue(Math.round(stats.average))
                    : '-'}
              </p>
            </div>
            <div className="min-w-0 rounded-xl border border-white/5 bg-white/[0.02] px-2 py-2 sm:px-3">
              <p className="text-xs uppercase tracking-wider text-slate-500">
                {range === 'D' ? 'Peak' : `Best ${unitNoun}`}
              </p>
              <p
                data-testid={`${testId}-history-best`}
                className="mt-0.5 break-words [overflow-wrap:anywhere] text-sm font-bold tabular-nums text-white sm:text-lg"
                title={stats.best?.label}
              >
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
            goal={goalLine}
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
