import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { CalendarPlus } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailHeader from './DetailHeader';
import EventTimeline from './EventTimeline';
import HealthRangeChart from './HealthRangeChart';
import type { DetailBucket } from '../../lib/healthDetailRanges';
import { formatDayLabel } from '../../lib/healthHub';
import { formatCount } from '../../lib/healthMetrics';

/**
 * Cycle detail page: the current cycle phase, days until the next period, and
 * the logged periods and daily logs. Hidden entirely when cycle tracking is
 * not applicable or not enabled for this profile.
 */
export default function CycleDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();

  const query = useQuery({
    queryKey: ['health-cycle'],
    queryFn: () => api.getHealthCycle(),
    staleTime: 5 * 60_000,
  });

  const state = query.data ?? null;
  const applicable = state?.applicable ?? false;
  const enabled = state?.enabled ?? false;
  const summary = state?.summary ?? null;
  const periods = state?.periods ?? [];
  const logs = state?.logs ?? [];

  // The gap between consecutive period starts is the cycle length. The API
  // returns periods newest first, so walk pairs and reverse for the chart.
  const cycleBuckets: DetailBucket[] = [];
  for (let i = 0; i < periods.length - 1; i += 1) {
    const later = new Date(`${periods[i].start_day}T12:00:00`);
    const earlier = new Date(`${periods[i + 1].start_day}T12:00:00`);
    const length = Math.round((later.getTime() - earlier.getTime()) / 86_400_000);
    if (Number.isFinite(length) && length > 0) {
      cycleBuckets.push({ key: periods[i].start_day, label: periods[i].start_day.slice(5), value: length });
    }
  }
  const recentCycles = cycleBuckets.slice(0, 6).reverse();

  if (!applicable) {
    return (
      <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="cycle-detail">
        <DetailHeader title="Cycle" rangeLabel="Today" onBack={() => navigate(-1)} />
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-center" data-testid="cycle-detail-not-applicable">
          <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Cycle tracking not available</p>
          <p className="text-sm text-slate-300 mt-0.5">
            Cycle tracking is not available for this profile.
          </p>
        </section>
      </section>
    );
  }

  if (!enabled || !summary) {
    return (
      <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="cycle-detail">
        <DetailHeader title="Cycle" rangeLabel="Today" onBack={() => navigate(-1)} />
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-center" data-testid="cycle-detail-not-enabled">
          <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Cycle tracking not enabled</p>
          <p className="text-sm text-slate-300 mt-0.5">
            Turn on cycle tracking in Health settings to see your cycle here.
          </p>
        </section>
      </section>
    );
  }

  return (
    <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="cycle-detail">
      <DetailHeader title="Cycle" rangeLabel="Today" onBack={() => navigate(-1)} />

      <div className="space-y-4 sm:space-y-5">
        {/* Big value: cycle day and phase. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Cycle phase</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none text-white mt-0.5">
                {summary.phase_label}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Cycle day {summary.cycle_day ?? '-'} {summary.detail ? '- ' + summary.detail : ''}
              </p>
              {summary.next_period_start && (
                <p className="mt-1 text-[11px] text-slate-400">
                  Next period: {formatDayLabel(summary.next_period_start)}
                  {summary.days_until_next_period != null
                    ? ` (${formatCount(summary.days_until_next_period)} days)`
                    : ''}
                </p>
              )}
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Cycle length</p>
              <p className="text-sm font-medium text-white">
                {summary.cycle_length_used != null ? formatCount(summary.cycle_length_used) + ' days' : '-'}
              </p>
            </div>
          </div>
        </section>

        {/* Cycle length across the last few logged periods. */}
        {recentCycles.length >= 2 && (
          <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-detail-lengths">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Cycle length</h2>
            <p className="mt-0.5 text-[10px] text-slate-500">Days between the last {recentCycles.length} period starts.</p>
            <div className="mt-3">
              <HealthRangeChart
                buckets={recentCycles}
                goal={summary.cycle_length_used ?? 0}
                formatValue={(value) => `${formatCount(value)} days`}
                label="cycle length"
                accent="purple"
              />
            </div>
          </section>
        )}

        {/* Periods history. */}
        <section className="space-y-3" data-testid="cycle-detail-periods">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Logged periods</h2>
            <Link
              to="/fitness?tab=health"
              className="glass-button inline-flex min-h-11 items-center gap-1.5 px-3 text-xs font-semibold"
            >
              <CalendarPlus size={13} aria-hidden />
              Log a period or symptom
            </Link>
          </div>
          {periods.length === 0 ? (
            <p data-testid="cycle-detail-no-periods" className="text-xs text-slate-500">
              No periods logged yet. Add a period from the Health tab.
            </p>
          ) : (
            <div className="space-y-2" role="list" aria-label="Periods">
              {periods.map((period) => (
                <article
                  key={period.id}
                  data-testid="cycle-detail-period"
                  className="flex items-start justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white truncate">
                      {period.start_day} - {period.end_day ?? 'ongoing'}
                    </p>
                    <p className="text-[10px] text-slate-500 truncate" title={period.flow}>
                      {period.flow.charAt(0).toUpperCase() + period.flow.slice(1)} flow
                    </p>
                    {period.note && <p className="text-[10px] text-slate-400 mt-0.5">{period.note}</p>}
                  </div>
                  <p className="text-[10px] text-slate-400 text-right">
                    {period.source}
                  </p>
                </article>
              ))}
            </div>
          )}
        </section>

        {/* Recent daily logs. */}
        <section className="space-y-3" data-testid="cycle-detail-logs">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Recent logs</h2>
          </div>
          {logs.length === 0 ? (
            <p data-testid="cycle-detail-no-logs" className="text-xs text-slate-500">
              No daily logs yet.
            </p>
          ) : (
            <div className="space-y-2" role="list" aria-label="Cycle logs">
              {logs.slice(0, 7).map((log) => (
                <article
                  key={log.day}
                  data-testid="cycle-detail-log"
                  className="flex items-start justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white truncate" title={formatDayLabel(log.day)}>
                      {formatDayLabel(log.day)}
                    </p>
                    {log.symptoms && log.symptoms.length > 0 && (
                      <p className="text-[10px] text-slate-500 truncate" title={log.symptoms.join(', ')}>
                        {log.symptoms.join(', ')}
                      </p>
                    )}
                  </div>
                  <div className="text-right">
                    {log.mood != null && (
                      <p className="text-xs font-bold text-white">{log.mood}/5 mood</p>
                    )}
                    {log.energy != null && (
                      <p className="text-[10px] text-slate-400">{log.energy}/5 energy</p>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        <EventTimeline userId={user?.username ?? undefined} days={30} />
      </div>
    </section>
  );
}
