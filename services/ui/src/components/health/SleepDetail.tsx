import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Pencil } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailPage from './DetailPage';
import DetailHistory from './DetailHistory';
import EventTimeline from './EventTimeline';
import { DETAIL_RANGE_TITLE } from '../../lib/healthDetailRanges';
import { healthSourceName } from '../../lib/healthSource';
import { formatDayLabel, formatMinutes, sleepWindowLabel } from '../../lib/healthHub';
import type { StepRange } from '../../types/api';

/**
 * Sleep detail page: last night's duration, score and window, plus the recent
 * nights history. Sleep is a measurement rather than an event, so the timeline
 * shows nights logged rather than workouts.
 */
export default function SleepDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [range, setRange] = useState<StepRange>('W');

  const summaryQuery = useQuery({
    queryKey: ['health-summary'],
    queryFn: () => api.getHealthSummary(),
    staleTime: 5 * 60_000,
  });
  // The summary only carries two weeks of nights. A year is what the range
  // selector can show, and the sleep endpoint already accepts it.
  const nightsQuery = useQuery({
    queryKey: ['health-sleep-history', 365],
    queryFn: () => api.getSleep(365),
    staleTime: 5 * 60_000,
  });

  const summary = summaryQuery.data ?? null;
  const sleep = summary?.sleep ?? null;
  const lastNight = sleep?.last_night ?? null;

  const score = sleep?.score;
  const needMinutes = sleep?.need_minutes ?? 0;

  const points = useMemo(
    () =>
      (nightsQuery.data?.sessions ?? []).map((night) => ({
        day: night.night,
        value: night.duration_minutes,
      })),
    [nightsQuery.data],
  );

  const recent = useMemo(() => {
    const history = sleep?.history ?? [];
    const sorted = history.slice().sort((a, b) => (a.night < b.night ? 1 : a.night > b.night ? -1 : 0));
    return sorted.slice(0, 7);
  }, [sleep?.history]);

  return (
    <DetailPage
      title="Sleep"
      rangeLabel={DETAIL_RANGE_TITLE[range]}
      onBack={() => navigate(-1)}
      testId="sleep-detail"
      aside={<EventTimeline userId={user?.username ?? undefined} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        {/* Big value: last night's duration. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="sleep-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Last night</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {lastNight ? formatMinutes(lastNight.duration_minutes) : '-'}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {lastNight ? `${formatMinutes(needMinutes)} sleep need` : 'No night recorded yet'}
              </p>
              {score && (
                <p className="mt-1 text-xs text-slate-400">
                  Sleep score {score.score}{score.label ? ` - ${score.label}` : ''}
                </p>
              )}
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Window</p>
              <p className="text-sm font-medium text-white">
                {lastNight ? sleepWindowLabel(lastNight.bedtime, lastNight.wake_time) ?? 'Times not recorded' : '-'}
              </p>
            </div>
          </div>
        </section>

        {/* Sleep score, quality and source in one compact strip. */}
        <section
          className="glass-panel grid grid-cols-3 divide-x divide-white/5 rounded-2xl border border-white/5 p-3 sm:p-4"
          data-testid="sleep-detail-stats"
        >
          <div className="min-w-0 px-1.5 text-center sm:px-3">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-400 sm:text-xs">Score</p>
            <p className="mt-0.5 text-xl font-bold text-white sm:text-2xl">{score ? score.score : '-'}</p>
          </div>
          <div className="min-w-0 px-1.5 text-center sm:px-3">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-400 sm:text-xs">Quality</p>
            <p className="mt-0.5 text-xl font-bold text-white sm:text-2xl">
              {lastNight ? lastNight.quality : '-'}
            </p>
          </div>
          <div className="min-w-0 px-1.5 text-center sm:px-3">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-400 sm:text-xs">Source</p>
            <p className="mt-0.5 break-words [overflow-wrap:anywhere] text-xs font-bold leading-tight text-white sm:text-sm">
              {lastNight ? healthSourceName(lastNight.source) : '-'}
            </p>
          </div>
        </section>

        {/* Day, week, month and year history with the sleep-need goal line. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5">
          <DetailHistory
            points={points}
            testId="sleep-detail"
            noun="sleep"
            formatValue={formatMinutes}
            goal={needMinutes}
            accent="purple"
            mode="average"
            bucketNoun="night"
            ranges={['D', 'W', 'M', '3M', 'Y']}
            range={range}
            onRangeChange={setRange}
            loading={nightsQuery.isLoading && !nightsQuery.data}
            error={nightsQuery.isError}
          />
        </section>

        {/* Recent nights history as a short bar chart of durations. */}
        <section className="space-y-3" data-testid="sleep-detail-recent">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">
              Recent nights
            </h2>
            <Link
              to="/fitness?tab=sleep"
              className="glass-button inline-flex min-h-11 items-center gap-1.5 px-3 text-xs font-semibold pointer-coarse:min-h-11"
            >
              <Pencil size={13} aria-hidden />
              Log or edit a night
            </Link>
          </div>

          {summaryQuery.isLoading && !summary ? (
            <div className="h-32 skeleton rounded-xl" aria-hidden />
          ) : recent.length === 0 ? (
            <p data-testid="sleep-detail-no-nights" className="text-xs text-slate-500">
              No nights recorded yet. Log a night from the Sleep tab.
            </p>
          ) : (
            <>
              <div className="space-y-2" role="list" aria-label="Recent sleep nights">
                {recent.map((night) => (
                  <article
                    key={night.night}
                    data-testid="sleep-detail-night"
                    className="flex items-center justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-white break-words [overflow-wrap:anywhere]" title={formatDayLabel(night.night)}>
                        {formatDayLabel(night.night)}
                      </p>
                      <p className="text-xs text-slate-500 break-words [overflow-wrap:anywhere]" title={sleepWindowLabel(night.bedtime, night.wake_time) ?? 'Times not recorded'}>
                        {sleepWindowLabel(night.bedtime, night.wake_time) ?? 'Times not recorded'}
                      </p>
                    </div>
                    <div className="flex items-end gap-1">
                      <div
                        className="w-24 h-12 flex flex-col justify-end items-center"
                        aria-hidden
                      >
                        <div
                          className="w-full rounded-sm bg-white/10"
                          style={{ height: `${Math.max(4, Math.round((night.duration_minutes / 480) * 100))}%` }}
                        />
                      </div>
                      <p className="text-xs font-bold text-white tabular-nums min-w-[48px] text-right">
                        {formatMinutes(night.duration_minutes)}
                      </p>
                    </div>
                  </article>
                ))}
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Bars are scaled against an 8-hour night; a shorter bar is less sleep, not a missing night.
              </p>
            </>
          )}
        </section>
      </div>
    </DetailPage>
  );
}
