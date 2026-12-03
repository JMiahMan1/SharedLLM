import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Zap } from 'lucide-react';
import { api } from '../../services/api';
import { formatDayLabel, localDay } from '../../lib/healthHub';
import { activeMinutesLine, SOURCE_LABELS } from '../../lib/activeMinutes';
import MetricCard from './MetricCard';
import PlanWorkoutForm from './PlanWorkoutForm';

interface Props {
  onOpen?: () => void;
}

/**
 * Heart points and active minutes for the week, against the person's target.
 * The weekly target bar is the card's main visual; the seven day bars keep the
 * shape of the week, and the workout planner stays inside the card.
 */
export default function ActiveMinutesCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['health-active-minutes', day],
    queryFn: () => api.getHealthActiveMinutes(day),
    staleTime: 120_000,
  });

  if (isLoading) return <div className="h-44 skeleton rounded-2xl" data-testid="active-minutes-card" aria-hidden />;

  const maxDay = Math.max(1, ...(data?.days ?? []).map((entry) => entry.minutes ?? 0));

  return (
    <MetricCard
      testId="active-minutes-card"
      title="Active minutes"
      icon={Zap}
      value={data ? (data.total_minutes ?? '-') : 'No data'}
      unit={data ? 'min' : undefined}
      caption={
        isError || !data
          ? 'Active minutes could not be loaded.'
          : data.week_end
            ? `${formatDayLabel(data.week_start)} - ${formatDayLabel(data.week_end)}`
            : 'This week'
      }
    >
      {isError || !data ? (
        <button type="button" onClick={() => void refetch()} className="glass-button min-h-11 px-3 text-xs">
          Try again
        </button>
      ) : (
        <>
          <p className="text-xs text-slate-300" data-testid="active-minutes-line">
            {activeMinutesLine(data)}
          </p>
          {data.percent !== null && (
            <div>
              <div className="h-2 overflow-hidden rounded-full bg-white/[0.06]" aria-hidden>
                <div className="h-full rounded-full bg-amber-400" style={{ width: `${data.percent}%` }} />
              </div>
              <p className="mt-1 text-[10px] text-slate-500">
                {data.percent}% of {data.target_minutes} min
              </p>
            </div>
          )}
          {data.target_minutes === null && (
            <p className="text-[11px] text-slate-500">
              Set a weekly target in Health. Guidelines suggest 150 minutes a week for adults and an hour a day for children.
            </p>
          )}
          <div className="grid grid-cols-7 gap-1" aria-label="Active minutes by day">
            {data.days.map((entry) => (
              <div key={entry.day} className="flex flex-col items-center gap-1">
                <div className="flex h-10 w-full items-end overflow-hidden rounded bg-white/[0.04]">
                  {entry.minutes !== null && (
                    <div
                      className="w-full rounded bg-amber-400/80"
                      style={{ height: `${Math.round((entry.minutes / maxDay) * 100)}%` }}
                    />
                  )}
                </div>
                <span className="text-[9px] text-slate-500">
                  {new Date(`${entry.day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'narrow' })}
                </span>
              </div>
            ))}
          </div>
          {data.sources.length > 0 && (
            <p className="text-[10px] text-slate-500">
              From {data.sources.map((source) => SOURCE_LABELS[source]).join(', ')}
            </p>
          )}
        </>
      )}
      <PlanWorkoutForm />
      {onOpen && (
        <button
          type="button"
          onClick={onOpen}
          className="flex min-h-11 w-full items-center justify-between rounded-xl border border-white/10 bg-white/[0.03] px-3 text-xs font-semibold text-slate-300 hover:text-white"
        >
          Open activity and workouts
          <ChevronRight size={14} />
        </button>
      )}
    </MetricCard>
  );
}
