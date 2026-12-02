import { useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { ShieldCheck } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailHeader from './DetailHeader';
import DetailHistory from './DetailHistory';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';
import { formatMinutes } from '../../lib/healthHub';

/**
 * Screen time detail page: the daily limit, time used and remaining, whether
 * the phone is locked now, and the week's top apps and per-day minutes.
 */
export default function ScreenTimeDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const statusQuery = useQuery({
    queryKey: ['screen-time-status', currentUsername],
    queryFn: () => api.getScreenTimeStatus(currentUsername ?? ''),
    enabled: !!currentUsername,
    staleTime: 5 * 60_000,
  });

  const askMutation = useMutation({
    mutationFn: (minutes: number) => api.askForScreenTime(minutes),
  });

  const status = statusQuery.data ?? null;
  const week = status?.week;
  const weekPoints = useMemo(
    () => (week?.days ?? []).map((day) => ({ day: day.day, value: day.minutes })),
    [week],
  );

  if (!status) {
    return (
      <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="screen-time-detail">
        <DetailHeader title="Screen time" rangeLabel="Today" onBack={() => navigate(-1)} />
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-center" data-testid="screen-time-detail-none">
          <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">No screen-time rules</p>
          <p className="text-sm text-slate-300 mt-0.5">
            Screen time is not set up for this account.
          </p>
        </section>
      </section>
    );
  }

  return (
    <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="screen-time-detail">
      <DetailHeader title="Screen time" rangeLabel="Today" onBack={() => navigate(-1)} />

      <div className="space-y-4 sm:space-y-5">
        {/* Big value: minutes used vs limit. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="screen-time-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Screen time today</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {formatCount(status.used_min ?? 0)}min
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                {status.limit_min != null
                  ? formatCount(status.remaining_min ?? 0) + 'min left of ' + formatCount(status.limit_min) + 'min limit'
                  : 'No daily limit set'}
              </p>
              {status.locked && (
                <p className="mt-1 text-xs font-bold text-rose-300">
                  Phone is locked: {status.reason ?? 'limit reached'}
                </p>
              )}
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Status</p>
              <p className="text-sm font-medium text-white">
                {status.locked ? 'Locked' : status.paused ? 'Paused' : 'OK'}
              </p>
            </div>
          </div>
        </section>

        {/* Controls: ask for more time / ask a parent. */}
        <section className="space-y-3" data-testid="screen-time-detail-controls">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">More time</h2>
          </div>
          <div className="flex flex-wrap gap-2">
            {[15, 30, 60].map((minutes) => (
              <button
                key={minutes}
                type="button"
                onClick={() => askMutation.mutate(minutes)}
                disabled={askMutation.isPending}
                data-testid={`screen-time-ask-${minutes}`}
                className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
              >
                Ask for {minutes} min
              </button>
            ))}
          </div>
          {askMutation.isSuccess && (
            <p className="mt-1 text-[10px] text-emerald-300" role="status">Asked. A parent can approve it from Guardian.</p>
          )}
          <p className="mt-1 text-[10px] text-slate-500">
            A parent can approve extra minutes from the Guardian page.
          </p>
          <Link
            to="/guardian"
            className="glass-button inline-flex min-h-11 items-center gap-1.5 px-3 text-xs font-semibold"
          >
            <ShieldCheck size={13} aria-hidden />
            Parent controls and earn time
          </Link>
        </section>

        {/* Week: top apps and per-day minutes. */}
        {week && (
          <>
            <section className="space-y-3" data-testid="screen-time-detail-week">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">This week</h2>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-4">
                <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
                  <p className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">Total</p>
                  <p className="text-2xl font-bold text-white mt-0.5 tabular-nums">
                    {formatCount(week.total_min)}min
                  </p>
                  <p className="mt-1 text-[10px] text-slate-500">
                    {formatCount(week.daily_avg_min)}min/day average over {week.days_reported} day{week.days_reported === 1 ? '' : 's'}
                  </p>
                </div>
                <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
                  <p className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">Top apps</p>
                  {week.top_apps && week.top_apps.length > 0 ? (
                    <ul className="mt-1 space-y-1">
                      {week.top_apps.map((app) => (
                        <li key={app.package} className="flex items-center justify-between text-[10px] text-slate-300">
                          <span className="truncate" title={app.package}>{app.package}</span>
                          <span className="font-bold text-white">{formatMinutes(app.minutes)}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-1 text-[10px] text-slate-500">No apps reported yet.</p>
                  )}
                </div>
              </div>
            </section>

            <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="screen-time-detail-days">
              <DetailHistory
                points={weekPoints}
                testId="screen-time-detail"
                noun="screen time"
                formatValue={(value) => `${formatCount(value)} min`}
                goal={status.limit_min ?? 0}
                accent="sky"
                ranges={['W']}
                initialRange="W"
              />
            </section>
          </>
        )}

        {status.blocked_apps && status.blocked_apps.length > 0 && (
          <section className="space-y-3" data-testid="screen-time-detail-blocked">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Blocked apps</h2>
            </div>
            <ul className="space-y-1 text-[10px] text-slate-300">
              {status.blocked_apps.map((pkg) => (
                <li key={pkg} className="flex items-center justify-between">
                  <span className="truncate" title={pkg}>{pkg}</span>
                  {status.app_minutes_left && status.app_minutes_left[pkg] != null && (
                    <span className="font-bold text-white">{formatMinutes(status.app_minutes_left[pkg])} left</span>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}

        <EventTimeline userId={currentUsername} days={30} />
      </div>
    </section>
  );
}
