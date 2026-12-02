import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailHeader from './DetailHeader';
import DetailHistory from './DetailHistory';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';
import { formatMinutes } from '../../lib/healthHub';

/**
 * Fasting detail page: the running fast, recent fasts and quick-start presets.
 * Adults only - `allowed: false` hides the controls for minors.
 */
export default function FastingDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();

  const [customHours, setCustomHours] = useState('');

  const stateQuery = useQuery({
    queryKey: ['health-fasting'],
    queryFn: () => api.getHealthFasting(),
    staleTime: 5 * 60_000,
  });

  const startMutation = useMutation({
    mutationFn: (hours: number) => api.startHealthFast({ target_hours: hours }),
    onSuccess: async () => {
      await stateQuery.refetch();
      setCustomHours('');
    },
  });
  const stopMutation = useMutation({
    mutationFn: () => api.stopHealthFast(),
    onSuccess: async () => {
      await stateQuery.refetch();
    },
  });
  const adjustMutation = useMutation({
    mutationFn: (startedAt: string) => api.adjustHealthFast(startedAt),
    onSuccess: async () => {
      await stateQuery.refetch();
    },
  });

  const state = stateQuery.data ?? null;
  const allowed = state?.allowed ?? false;
  const active = state?.active ?? null;
  const recent = state?.recent ?? [];
  const presets = state?.presets ?? [];
  // The API gives the last seven days of finished fasts, so the chart is a
  // week. The running fast is included as today's bar.
  const fastPoints = [
    ...recent.map((fast) => ({ day: fast.started_at.slice(0, 10), value: fast.elapsed_minutes / 60 })),
    ...(active ? [{ day: active.started_at.slice(0, 10), value: active.elapsed_minutes / 60 }] : []),
  ];
  const targetHours = active?.target_hours ?? presets[0] ?? 16;

  return (
    <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="fasting-detail">
      <DetailHeader title="Fasting" rangeLabel="Today" onBack={() => navigate(-1)} />

      <div className="space-y-4 sm:space-y-5">
        {!allowed && (
          <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-center" data-testid="fasting-detail-not-allowed">
            <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Fasting not available</p>
            <p className="text-sm text-slate-300 mt-0.5">
              Fasting is only available for adult profiles.
            </p>
          </section>
        )}

        {allowed && (
          <>
            {/* Big value: elapsed time of the running fast. */}
            <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="fasting-detail-value">
              <div className="flex items-start justify-between gap-3 sm:gap-4">
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">
                    {active ? 'Fast in progress' : 'No fast running'}
                  </p>
                  <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                    {active ? formatMinutes(active.elapsed_minutes) : '-'}
                  </p>
                  {active && (
                    <p className="mt-1 text-[11px] text-slate-500">
                      {active.target_hours != null
                        ? formatCount(active.percent ?? 0) + '% to ' + formatCount(active.target_hours) + 'h'
                        : formatCount(active.remaining_minutes ?? 0) + ' minutes remaining'}
                    </p>
                  )}
                </div>
                <div className="shrink-0 text-right hidden sm:block">
                  <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Status</p>
                  <p className="text-sm font-medium text-white">
                    {active ? (active.reached ? 'Target reached' : 'Running') : 'Idle'}
                  </p>
                </div>
              </div>
            </section>

            {/* The last week of fasts, one bar a day, against the preset goal. */}
            <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5">
              <DetailHistory
                points={fastPoints}
                testId="fasting-detail"
                noun="fasting"
                formatValue={(value) => `${value.toFixed(1)}h`}
                goal={targetHours}
                accent="purple"
                bucketNoun="day"
                ranges={['W']}
                initialRange="W"
              />
              <p className="mt-2 text-[10px] text-slate-500">
                The last seven days of fasts. A running fast counts as today so far.
              </p>
            </section>

            {active ? (
              <>
                <section className="space-y-3" data-testid="fasting-detail-controls">
                  <div className="flex items-center justify-between gap-3">
                    <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Manage fast</h2>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => stopMutation.mutate()}
                      disabled={stopMutation.isPending}
                      data-testid="fasting-stop"
                      className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                    >
                      {stopMutation.isPending ? 'Stopping...' : 'Stop fast'}
                    </button>
                    <div className="flex flex-col gap-1.5">
                      <input
                        type="number"
                        min={1}
                        step={1}
                        value={customHours}
                        onChange={(e) => setCustomHours(e.target.value)}
                        aria-label="How many hours ago the fast started"
                        placeholder="hours ago"
                        disabled={adjustMutation.isPending}
                        className="glass-input px-3 py-2 text-sm w-32 h-9 pointer-coarse:h-11 disabled:opacity-50"
                      />
                      <button
                        type="button"
                        onClick={() => adjustMutation.mutate(new Date(Date.now() - Number(customHours) * 3_600_000).toISOString())}
                        disabled={adjustMutation.isPending || !customHours}
                        data-testid="fasting-adjust"
                        className="glass-button px-4 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                      >
                        Correct start
                      </button>
                    </div>
                  </div>
                  {adjustMutation.isPending && (
                    <p className="text-[11px] text-slate-500 mt-1" role="status">
                      Adjusting fast...
                    </p>
                  )}
                </section>
              </>
            ) : (
              <section className="space-y-3" data-testid="fasting-detail-controls">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Start a fast</h2>
                </div>
                <div className="flex flex-wrap gap-2" data-testid="fasting-presets">
                  {presets.map((hours) => (
                    <button
                      key={hours}
                      type="button"
                      onClick={() => startMutation.mutate(hours)}
                      disabled={startMutation.isPending}
                      data-testid={`fasting-preset-${hours}h`}
                      className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                    >
                      {startMutation.isPending ? <span className="text-slate-400">{hours}h</span> : `${hours}h`}
                    </button>
                  ))}
                  <div className="flex flex-col gap-1.5">
                    <input
                      type="number"
                      min={1}
                      step={1}
                      value={customHours}
                      onChange={(e) => setCustomHours(e.target.value)}
                      aria-label="Custom fast target in hours"
                      placeholder="hours"
                      disabled={startMutation.isPending}
                      className="glass-input px-3 py-2 text-sm w-32 h-9 pointer-coarse:h-11 disabled:opacity-50"
                    />
                    <button
                      type="button"
                      onClick={() => startMutation.mutate(Number(customHours))}
                      disabled={startMutation.isPending || !customHours}
                      data-testid="fasting-start-custom"
                      className="glass-button px-4 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                    >
                      Start
                    </button>
                  </div>
                </div>
                {startMutation.isPending && (
                  <p className="text-[11px] text-slate-500 mt-1" role="status">
                    Starting fast...
                  </p>
                )}
              </section>
            )}

            {/* Recent fasts. */}
            <section className="space-y-3" data-testid="fasting-detail-recent">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Recent fasts</h2>
              </div>
              {recent.length === 0 ? (
                <p data-testid="fasting-detail-no-recent" className="text-xs text-slate-500">
                  No recent fasts.
                </p>
              ) : (
                <div className="space-y-2" role="list" aria-label="Recent fasts">
                  {recent.map((fast) => (
                    <article
                      key={fast.id}
                      data-testid="fasting-detail-recent-fast"
                      className="flex items-start justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium text-white truncate" title={fast.kind_name ?? fast.kind ?? 'Fast'}>
                          {fast.kind_name ?? fast.kind ?? 'Fast'}
                        </p>
                        <p className="text-[10px] text-slate-500 truncate">
                          Started {fast.started_at.slice(0, 16)}
                        </p>
                      </div>
                      <p className="text-sm font-bold text-white tabular-nums text-right">
                        {formatMinutes(fast.elapsed_minutes)}
                      </p>
                    </article>
                  ))}
                </div>
              )}
            </section>
          </>
        )}

        <EventTimeline userId={user?.username ?? undefined} days={30} />
      </div>
    </section>
  );
}
