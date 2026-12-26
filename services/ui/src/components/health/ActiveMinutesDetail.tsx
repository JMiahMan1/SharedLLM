import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailPage from './DetailPage';
import DetailHistory from './DetailHistory';
import EventTimeline from './EventTimeline';
import { formatDayLabel } from '../../lib/healthHub';

function shortDayLabel(day: string): string {
  const parsed = new Date(`${day}T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return day;
  return parsed.toLocaleDateString(undefined, { weekday: 'short' });
}
import { formatCount } from '../../lib/healthMetrics';
import { DETAIL_RANGE_TITLE, sampleDay } from '../../lib/healthDetailRanges';
import type { StepRange } from '../../types/api';

/**
 * Active minutes detail page: this week's active minutes against the target,
 * with a per-day bar chart and the sources each day's minutes came from.
 */
export default function ActiveMinutesDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;
  const [range, setRange] = useState<StepRange>('M');

  const query = useQuery({
    queryKey: ['health-active-minutes'],
    queryFn: () => api.getHealthActiveMinutes(),
    staleTime: 5 * 60_000,
  });
  // Longer ranges read the device's own active-minute readings. The weekly
  // figure above can also estimate from steps, workouts and heart rate; the
  // chart says where it is using the directly measured series.
  const historyQuery = useQuery({
    queryKey: ['health-active-minutes-history', 365],
    queryFn: () => api.getHealthMetrics('active_minutes', 365),
    staleTime: 5 * 60_000,
  });

  const data = query.data ?? null;
  const days = useMemo(() => data?.days ?? [], [data]);
  const total = data?.total_minutes ?? 0;
  const target = data?.target_minutes ?? 150;
  const percent = data?.percent ?? 0;
  const historyPoints = useMemo(
    () =>
      (historyQuery.data?.samples ?? []).map((sample) => ({
        day: sampleDay(sample),
        value: sample.value,
      })),
    [historyQuery.data],
  );

  const peak = useMemo(() => Math.max(1, ...days.map((d) => d.minutes ?? 0)), [days]);

  return (
    <DetailPage
      title="Active minutes"
      rangeLabel={DETAIL_RANGE_TITLE[range]}
      onBack={() => navigate(-1)}
      testId="active-minutes-detail"
      aside={<EventTimeline userId={currentUsername} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        {/* Big value: minutes this week vs target. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="active-minutes-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Active minutes this week</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {formatCount(total)}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                of {formatCount(target)} weekly target ({percent}%)
              </p>
              {data?.notes && data.notes.length > 0 && (
                <p className="mt-1 text-xs text-slate-400">{data.notes.join(' ')}</p>
              )}
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Week</p>
              <p className="text-sm font-medium text-white break-words [overflow-wrap:anywhere]" title={`${data?.week_start ?? '-'} to ${data?.week_end ?? '-'}`}>
                {data?.week_start ?? '-'} - {data?.week_end ?? '-'}
              </p>
            </div>
          </div>
          <div className="mt-3 min-h-2 w-full overflow-hidden rounded-full bg-white/10">
            <div className="h-full rounded-full bg-gradient-to-r from-amber-500 to-amber-400" style={{ width: `${Math.min(100, percent)}%` }} />
          </div>
        </section>

        {/* Per-day bars. */}
        <section className="space-y-3" data-testid="active-minutes-detail-days">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">
              Each day this week
            </h2>
          </div>

          {query.isLoading && !data ? (
            <div className="min-h-32 skeleton rounded-xl" aria-hidden />
          ) : days.length === 0 ? (
            <p data-testid="active-minutes-detail-no-days" className="text-xs text-slate-500">
              No active minutes recorded this week yet.
            </p>
          ) : (
            <>
              <div className="grid grid-cols-7 gap-2" role="list" aria-label="Active minutes by day">
                {days.map((day) => {
                  const minutes = day.minutes ?? 0;
                  const height = peak > 0 ? Math.max(4, Math.round((minutes / peak) * 100)) : 0;
                  return (
                    <div
                      key={day.day}
                      data-testid="active-minutes-detail-day"
                      className="flex flex-col items-center gap-1.5"
                    >
                      <div className="flex flex-col justify-end h-20 min-h-20 w-full">
                        <div
                          className="w-full rounded-sm bg-gradient-to-t from-purple-500/70 to-purple-400"
                          style={{ height: `${height}%` }}
                          title={formatDayLabel(day.day) + ': ' + formatCount(minutes) + ' minutes'}
                        />
                      </div>
                      <p className="text-xs text-slate-500 break-words [overflow-wrap:anywhere]" title={formatDayLabel(day.day)}>
                        {shortDayLabel(day.day)}
                      </p>
                      <p className="text-xs font-bold text-white tabular-nums">{formatCount(minutes)}</p>
                      {day.sources && day.sources.length > 0 && (
                        <p className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]" title={day.sources.join(', ')}>
                          {day.sources.join(', ')}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Sources are steps, workouts, heart rate and device totals.
              </p>
            </>
          )}
        </section>

        {/* Longer ranges from the device's own readings, with the daily share
            of the weekly target as a guide. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5">
          <DetailHistory
            points={historyPoints}
            testId="active-minutes-detail"
            noun="active minutes"
            formatValue={(value) => `${formatCount(value)} min`}
            goal={Math.round(target / 7)}
            accent="amber"
            bucketNoun="day"
            ranges={['M', '3M', 'Y']}
            range={range}
            onRangeChange={setRange}
            loading={historyQuery.isLoading && !historyQuery.data}
            error={historyQuery.isError}
          />
          <p className="mt-2 text-xs text-slate-500">
            Months and longer use minutes your devices recorded directly. This week above can also count steps,
            workouts and heart rate.
          </p>
        </section>

        {data?.sources && data.sources.length > 0 && (
          <p className="text-xs text-slate-500">
            Recorded from: {data.sources.join(', ')}.
          </p>
        )}

        </div>
    </DetailPage>
  );
}
