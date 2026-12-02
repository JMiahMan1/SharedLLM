import { useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import ActivityRings from './ActivityRings';
import DetailHeader from './DetailHeader';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';

/**
 * Rings (activity) detail page: the three activity rings - steps, active
 * minutes and water - expanded with each metric's current value and progress.
 */
export default function RingsDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const stepsQuery = useQuery({
    queryKey: ['daily-steps', currentUsername, 7],
    queryFn: () => api.getDailySteps(currentUsername, 7),
    enabled: !!currentUsername,
    staleTime: 5 * 60_000,
  });
  const activeQuery = useQuery({
    queryKey: ['health-active-minutes'],
    queryFn: () => api.getHealthActiveMinutes(),
    staleTime: 5 * 60_000,
  });
  const summaryQuery = useQuery({
    queryKey: ['health-summary'],
    queryFn: () => api.getHealthSummary(),
    staleTime: 5 * 60_000,
  });

  const steps = stepsQuery.data ?? null;
  const active = activeQuery.data ?? null;
  const summary = summaryQuery.data ?? null;

  const today = steps?.today ?? 0;
  const goal = steps?.goal ?? 10000;
  const activeMinutes = active?.total_minutes ?? 0;
  const activeTarget = active?.target_minutes ?? 150;
  const water = summary?.water;
  const waterMl = water?.ml ?? 0;
  const waterGoal = water?.goal_ml ?? 2400;

  const rings = useMemo(
    () => [
      { id: 'steps', label: 'Steps today', actual: today, goal, unit: 'steps' },
      { id: 'active', label: 'Active minutes', actual: activeMinutes, goal: activeTarget, unit: 'min' },
      { id: 'water', label: 'Water today', actual: waterMl, goal: waterGoal, unit: 'ml' },
    ],
    [today, goal, activeMinutes, activeTarget, waterMl, waterGoal],
  );

  return (
    <section className="space-y-4 sm:space-y-5 px-1 sm:px-0 pb-12" data-testid="rings-detail">
      <DetailHeader title="Activity" rangeLabel="Today" onBack={() => navigate(-1)} />

      <div className="space-y-4 sm:space-y-5">
        {/* The three rings side by side. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="rings-detail-rings">
          <div className="flex flex-wrap items-start justify-between gap-4 sm:gap-6">
            {rings.map((ring) => (
              <div key={ring.id} className="flex flex-col items-center gap-2 min-w-[96px]">
                <ActivityRings
                  rings={[ring]}
                  baseline={null}
                  defaultGoal={ring.goal}
                  thin={false}
                  baselineMinDays={null}
                />
                <div className="flex items-baseline gap-1">
                  <span className="text-xl font-bold text-white tabular-nums">{formatCount(ring.actual)}</span>
                  <span className="text-xs font-medium text-slate-400">{ring.unit}</span>
                </div>
                <p className="text-[10px] text-slate-500 text-center">
                  of {formatCount(ring.goal)} {ring.unit}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* Per-metric progress cards. */}
        <section className="grid grid-cols-1 sm:grid-cols-3 gap-3 sm:gap-4" data-testid="rings-detail-metrics">
          <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
            <p className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">Steps today</p>
            <p className="text-2xl font-bold text-white mt-0.5 tabular-nums">{formatCount(today)}</p>
            <p className="mt-1 text-[10px] text-slate-500">
              {today >= goal ? 'Goal reached' : formatCount(Math.max(0, goal - today)) + ' to goal'}
            </p>
          </div>
          <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
            <p className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">Active minutes</p>
            <p className="text-2xl font-bold text-white mt-0.5 tabular-nums">{formatCount(activeMinutes)}</p>
            <p className="mt-1 text-[10px] text-slate-500">
              {activeMinutes >= activeTarget ? 'Weekly target reached' : formatCount(Math.max(0, activeTarget - activeMinutes)) + ' to target'}
            </p>
          </div>
          <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
            <p className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">Water today</p>
            <p className="text-2xl font-bold text-white mt-0.5 tabular-nums">{formatCount(waterMl)}ml</p>
            <p className="mt-1 text-[10px] text-slate-500">
              {waterMl >= waterGoal ? 'Goal reached' : formatCount(Math.max(0, waterGoal - waterMl)) + 'ml to goal'}
            </p>
          </div>
        </section>

        {/* Each ring opens the metric's own history. */}
        <nav className="grid grid-cols-1 gap-2 sm:grid-cols-3" aria-label="Ring histories" data-testid="rings-detail-links">
          {[
            { to: '/fitness/steps', label: 'Step history' },
            { to: '/fitness/active_minutes', label: 'Active minute history' },
            { to: '/fitness/water', label: 'Water history' },
          ].map((link) => (
            <Link
              key={link.to}
              to={link.to}
              className="glass-button inline-flex min-h-11 items-center justify-between gap-2 px-3 text-xs font-semibold"
            >
              {link.label}
              <ArrowUpRight size={13} aria-hidden />
            </Link>
          ))}
        </nav>

        <EventTimeline userId={currentUsername} days={30} />
      </div>
    </section>
  );
}
