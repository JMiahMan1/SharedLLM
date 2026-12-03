import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailPage from './DetailPage';
import HealthRangePanel from './HealthRangePanel';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';

/**
 * Water detail page: today's water against the goal, with quick +250 ml /
 * +500 ml and custom-amount logging buttons.
 */
export default function WaterDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const [customAmount, setCustomAmount] = useState('');

  const summaryQuery = useQuery({
    queryKey: ['health-summary'],
    queryFn: () => api.getHealthSummary(),
    staleTime: 5 * 60_000,
  });

  const addMutation = useMutation({
    mutationFn: (ml: number) =>
      api.addHealthMetrics([
        { metric: 'water', value: ml, unit: 'ml', source: 'manual' },
      ]),
    onSuccess: async () => {
      await summaryQuery.refetch();
      setCustomAmount('');
    },
  });

  const summary = summaryQuery.data ?? null;
  const water = summary?.water;
  const ml = water?.ml ?? 0;
  const goal = water?.goal_ml ?? 2400;
  const percent = water?.percent ?? (goal > 0 ? Math.round((ml / goal) * 100) : 0);

  const addWater = (amount: number) => {
    if (!amount || amount < 1) return;
    addMutation.mutate(amount);
  };

  return (
    <DetailPage
      title="Water"
      rangeLabel="Today"
      onBack={() => navigate(-1)}
      testId="water-detail"
      aside={<EventTimeline userId={currentUsername} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        {/* Big value: water today vs goal. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="water-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Water today</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {formatCount(ml)} ml
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                {ml >= goal ? 'Goal reached' : formatCount(Math.max(0, goal - ml)) + ' ml to goal'} ({percent}%)
              </p>
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Logged</p>
              <p className="text-sm font-medium text-white">{water?.logged ? 'Yes' : 'Not yet'}</p>
            </div>
          </div>
          <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-white/10">
            <div className="h-full rounded-full bg-gradient-to-r from-sky-500 to-sky-400" style={{ width: `${Math.min(100, percent)}%` }} />
          </div>
        </section>

        {/* Quick-add buttons and a custom amount input. */}
        <section className="space-y-3" data-testid="water-detail-add">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Add water</h2>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <button
              type="button"
              onClick={() => addWater(250)}
              disabled={addMutation.isPending}
              data-testid="add-water-250"
              className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
            >
              {addMutation.isPending ? <span className="text-slate-400">+250 ml</span> : '+250 ml'}
            </button>
            <button
              type="button"
              onClick={() => addWater(500)}
              disabled={addMutation.isPending}
              data-testid="add-water-500"
              className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
            >
              {addMutation.isPending ? <span className="text-slate-400">+500 ml</span> : '+500 ml'}
            </button>
            <div className="col-span-2 flex flex-row gap-2 sm:col-span-1 sm:flex-col">
              <input
                type="number"
                min={1}
                step={250}
                value={customAmount}
                onChange={(e) => setCustomAmount(e.target.value)}
                aria-label="Custom water amount in ml"
                placeholder="ml"
                disabled={addMutation.isPending}
                className="glass-input h-11 min-w-0 flex-1 px-3 py-2 text-sm pointer-coarse:h-11 disabled:opacity-50"
              />
              <button
                type="button"
                onClick={() => addWater(Number(customAmount))}
                disabled={addMutation.isPending || !customAmount}
                data-testid="add-water-custom"
                className="glass-button px-4 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
              >
                Add
              </button>
            </div>
          </div>
          {addMutation.isPending && (
            <p className="text-[11px] text-slate-500" role="status">
              Logging water...
            </p>
          )}
        </section>

        {/* Day, week, month and year water history with the daily goal line. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5">
          <HealthRangePanel
            metric="water"
            noun="water"
            dailyGoal={goal}
            formatValue={(value) => `${formatCount(Math.round(value))} ml`}
            accent="sky"
            testId="water-detail"
          />
        </section>
      </div>
    </DetailPage>
  );
}
