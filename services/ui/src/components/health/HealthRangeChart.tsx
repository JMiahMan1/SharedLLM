import type { DetailBucket } from '../../lib/healthDetailRanges';

interface Props {
  buckets: DetailBucket[];
  /** Goal for one bucket, drawn as a dashed line. 0 hides the line. */
  goal?: number;
  formatValue: (value: number) => string;
  /** What the chart draws, for its accessible name. */
  label: string;
  accent?: 'sky' | 'purple' | 'emerald' | 'amber';
  className?: string;
}

const ACCENTS: Record<NonNullable<Props['accent']>, string> = {
  sky: 'from-sky-500/70 to-sky-400',
  purple: 'from-purple-500/70 to-purple-400',
  emerald: 'from-emerald-500/70 to-emerald-400',
  amber: 'from-amber-500/70 to-amber-400',
};

const GOAL_LINE = 'rgba(226, 232, 240, 0.45)';

/**
 * A range chart with a goal line.
 *
 * The bars are the history; the dashed line is the target for one bucket, so
 * "am I meeting this" is answered without arithmetic. A single bucket is not a
 * trend, so the caller shows the number itself instead.
 */
export default function HealthRangeChart({
  buckets,
  goal = 0,
  formatValue,
  label,
  accent = 'purple',
  className = '',
}: Props) {
  if (buckets.length < 2) return null;
  const peak = Math.max(goal, ...buckets.map((b) => b.value), 1);
  const goalPercent = goal > 0 ? Math.min(100, Math.round((goal / peak) * 100)) : null;
  const todayKey = buckets[buckets.length - 1]?.key;
  // Keep the axis labels under their bars instead of stretching them across a
  // wide desktop card, while still filling the width on a phone.
  const plotStyle =
    buckets.length >= 5 ? { maxWidth: `${Math.min(720, buckets.length * 66)}px` } : undefined;

  return (
    <figure data-testid="health-range-chart" className={className}>
      <div className="mx-auto w-full" style={plotStyle}>
        {goalPercent !== null && (
          <div className="mb-1.5 flex justify-end">
            <span
              data-testid="health-range-goal-label"
              className="whitespace-nowrap rounded bg-white/5 px-1.5 py-0.5 text-xs font-semibold uppercase tracking-wider text-slate-400"
            >
              Goal {formatValue(goal)}
            </span>
          </div>
        )}
        <div className="relative">
          {goalPercent !== null && (
            <div
              data-testid="health-range-goal-line"
              className="pointer-events-none absolute inset-x-0 border-t border-dashed"
              style={{ bottom: `${goalPercent}%`, borderColor: GOAL_LINE }}
              aria-hidden
            />
          )}
          <div
            className="flex h-24 items-end justify-center gap-[2px] sm:h-32"
            role="group"
            aria-label={`${label}, ${buckets.length} buckets`}
          >
            {buckets.map((bucket) => {
              const height = Math.max(2, Math.round((bucket.value / peak) * 100));
              const isLast = bucket.key === todayKey;
              return (
                <div
                  key={bucket.key}
                  data-testid={`health-range-bar-${bucket.key}`}
                  className="flex h-full min-w-[3px] max-w-[64px] flex-1 flex-col justify-end"
                  title={`${bucket.label}: ${formatValue(bucket.value)}`}
                >
                  <div
                    className={`w-full rounded-sm bg-gradient-to-t ${ACCENTS[accent]} ${
                      isLast ? 'border border-dashed border-white/25' : ''
                    }`}
                    style={{ height: `${bucket.value > 0 ? height : 2}%`, opacity: bucket.value > 0 ? 1 : 0.35 }}
                  />
                </div>
              );
            })}
          </div>
        </div>

        <figcaption className="mt-2 flex items-center justify-between gap-2 text-xs text-slate-500">
          <span className="shrink-0">{buckets[0]?.label}</span>
          <span className="min-w-0 break-words [overflow-wrap:anywhere] text-center text-slate-400">{label}</span>
          <span className="shrink-0">{buckets[buckets.length - 1]?.label}</span>
        </figcaption>

        <ul className="sr-only">
          {buckets.map((bucket) => (
            <li key={`sr-${bucket.key}`}>
              {bucket.label}: {formatValue(bucket.value)}
            </li>
          ))}
        </ul>
      </div>
    </figure>
  );
}
