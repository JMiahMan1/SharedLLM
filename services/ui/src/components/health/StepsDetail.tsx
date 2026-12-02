import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import StepRangeSelector from './StepRangeSelector';
import StepHistoryChart from './StepHistoryChart';
import StepHourChart from './StepHourChart';
import EventTimeline from './EventTimeline';
import DetailHeader from './DetailHeader';
import { heroInsight } from '../../lib/healthRanges';
import { goalPerBucket } from '../../lib/healthDetailRanges';
import { formatCount, formatMiles, milesFromSteps, hourOfDay } from '../../lib/healthMetrics';
import type { StepRange } from '../../types/api';

/**
 * Steps detail page: today's steps plus the day / week / month / 3-month /
 * year history chart, weekly average, best day and miles walked.
 */
export default function StepsDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const [range, setRange] = useState<StepRange>('W');

  const stepsQuery = useQuery({
    queryKey: ['daily-steps', currentUsername, 7],
    queryFn: () => api.getDailySteps(currentUsername, 7),
    enabled: !!currentUsername,
    staleTime: 5 * 60_000,
  });
  const rangeQuery = useQuery({
    queryKey: ['step-ranges', currentUsername, range],
    queryFn: () => api.getStepRanges(currentUsername, range),
    enabled: !!currentUsername,
    staleTime: 5 * 60_000,
  });

  const steps = stepsQuery.data ?? null;
  const rangeData = rangeQuery.data ?? null;

  const today = steps?.today ?? 0;
  const goal = steps?.goal ?? 10000;
  const miles = milesFromSteps(today);
  const insight = useMemo(() => heroInsight(rangeData, today, goal), [rangeData, today, goal]);

  return (
    <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="steps-detail">
      <DetailHeader title="Steps" rangeLabel={range === 'D' ? 'Day' : range === 'W' ? 'Week' : range === 'M' ? 'Month' : range === '3M' ? '3 Months' : 'Year'} onBack={() => navigate(-1)} />

      <div className="space-y-4 sm:space-y-5">
        {/* Big value: steps today with goal context. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="steps-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Steps today</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {formatCount(today)}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                of {formatCount(goal)} goal {today >= goal ? '(reached)' : ''}
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                {formatMiles(miles)} miles walked today
              </p>
            </div>
          </div>
        </section>

        {/* Range selector + chart. */}
        <section className="space-y-3 sm:space-y-4" data-testid="steps-detail-history">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-1.5 text-[11px] text-slate-400 uppercase tracking-wider font-semibold">
              <span data-testid="steps-detail-chart-title">Step history</span>
            </div>
            <StepRangeSelector value={range} onChange={setRange} narrow />
          </div>

          {rangeQuery.isLoading && !rangeData ? (
            <div className="h-32 skeleton rounded-xl" aria-hidden />
          ) : rangeQuery.isError ? (
            <p data-testid="steps-detail-history-error" className="text-xs text-red-300">
              Could not load step history.
            </p>
          ) : !rangeData ? null : (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-4 text-center">
                <div>
                  <p className="text-[10px] uppercase tracking-wider text-slate-500">Total</p>
                  <p data-testid="steps-detail-total" className="text-lg font-bold text-white tabular-nums">
                    {formatCount(rangeData.total)}
                  </p>
                </div>
                {range === 'D' ? (
                  <div>
                    <p className="text-[10px] uppercase tracking-wider text-slate-500">Busiest hour</p>
                    <p data-testid="steps-detail-peak-hour" className="text-lg font-bold text-white tabular-nums">
                      {rangeData.peak ? hourOfDay(rangeData.peak.hour) : 'No data'}
                    </p>
                  </div>
                ) : (
                  <>
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">Daily avg</p>
                      <p data-testid="steps-detail-average" className="text-lg font-bold text-white tabular-nums">
                        {formatCount(Math.round(rangeData.daily_average))}
                      </p>
                    </div>
                    <div>
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">Best</p>
                      <p className="text-lg font-bold text-white tabular-nums">
                        {rangeData.best ? formatCount(rangeData.best.steps) : 'No data'}
                      </p>
                    </div>
                  </>
                )}
                <div>
                  <p className="text-[10px] uppercase tracking-wider text-slate-500">Miles</p>
                  <p data-testid="steps-detail-miles" className="text-lg font-bold text-white tabular-nums">
                    {formatMiles(milesFromSteps(rangeData.total))}
                  </p>
                </div>
              </div>

              {insight && (
                <div data-testid="steps-detail-insight" className="text-xs text-purple-200 bg-purple-500/10 border border-purple-500/20 rounded-lg p-2.5">
                  <p className="font-semibold">{insight.headline}</p>
                  {insight.detail && <p className="mt-0.5 text-purple-200/70">{insight.detail}</p>}
                </div>
              )}

              <StepHistoryChart
                buckets={rangeData.buckets}
                partial={range === 'D' ? today : 0}
                goal={range === 'D' ? 0 : goalPerBucket(range, goal)}
              />

              {range === 'D' && rangeData.hourly && rangeData.hourly.length ? (
                <>
                  <h4 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">
                    By the hour
                  </h4>
                  <StepHourChart hours={rangeData.hourly} />
                </>
              ) : null}

              {!rangeData.thin && rangeData.baseline ? (
                <p className="text-[10px] text-slate-500">
                  Your usual day is about {formatCount(rangeData.baseline)} steps (median of your history).
                </p>
              ) : null}
            </div>
          )}
        </section>

        {/* Events that happened in this window. */}
        <EventTimeline userId={currentUsername} days={range === 'D' ? 1 : range === 'W' ? 7 : 30} />
      </div>
    </section>
  );
}
