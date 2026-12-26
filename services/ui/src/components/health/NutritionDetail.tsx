import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailPage from './DetailPage';
import DetailHistory from './DetailHistory';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';
import { nutritionProgress } from '../../lib/healthHub';
import { DETAIL_RANGE_TITLE } from '../../lib/healthDetailRanges';
import type { StepRange } from '../../types/api';

/**
 * Nutrition detail page: today's calories and macros against the target, plus
 * the day's logged food entries.
 */
export default function NutritionDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [range, setRange] = useState<StepRange>('W');
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const summaryQuery = useQuery({
    queryKey: ['health-summary'],
    queryFn: () => api.getHealthSummary(),
    staleTime: 5 * 60_000,
  });
  const entriesQuery = useQuery({
    queryKey: ['food-entries'],
    queryFn: () => api.getFoodEntries(new Date().toISOString().slice(0, 10)),
    staleTime: 5 * 60_000,
    enabled: !!currentUsername,
  });
  // Two years, so the year chart can compare with the year before it.
  const historyQuery = useQuery({
    queryKey: ['nutrition-history', 730],
    queryFn: () => api.getNutritionHistory(730),
    staleTime: 5 * 60_000,
    enabled: !!currentUsername,
  });

  const summary = summaryQuery.data ?? null;
  const nutrition = summary?.nutrition;
  const entries = entriesQuery.data?.entries ?? [];
  const historyPoints = useMemo(
    () => (historyQuery.data?.days ?? []).map((day) => ({ day: day.day, value: day.calories })),
    [historyQuery.data],
  );

  const logged = nutrition?.logged ?? false;
  const totals = nutrition?.totals ?? { calories: 0, protein_g: 0, carbs_g: 0, fat_g: 0, fiber_g: 0 };
  const target = nutrition?.target;
  const calorieGoal =
    target?.min != null && target.max != null ? (target.min + target.max) / 2 : 0;

  const progress = useMemo(() => nutritionProgress(totals.calories, target), [totals.calories, target]);

  return (
    <DetailPage
      title="Nutrition"
      rangeLabel={DETAIL_RANGE_TITLE[range]}
      onBack={() => navigate(-1)}
      testId="nutrition-detail"
      aside={<EventTimeline userId={currentUsername} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        {/* Big value: calories today. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="nutrition-detail-value">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Calories today</p>
              <p className="text-4xl sm:text-5xl font-bold leading-none tabular-nums text-white mt-0.5">
                {formatCount(totals.calories)}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {progress.available
                  ? progress.over
                    ? `${formatCount(Math.max(0, Math.round(totals.calories - (target?.max ?? 0))))} kcal over the top of the range`
                    : `${formatCount(progress.remaining ?? 0)} kcal left today`
                  : 'Nothing logged yet'}
              </p>
              {logged && (
                <p className="mt-1 text-xs text-slate-400">
                  {entriesQuery.data?.entries.length ?? 0} entr{entriesQuery.data?.entries.length === 1 ? 'y' : 'ies'} logged
                </p>
              )}
              {target?.min != null && target?.max != null && (
                <p className="mt-1 text-xs text-slate-500 sm:hidden">
                  Target {formatCount(target.min)}-{formatCount(target.max)} kcal
                </p>
              )}
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Target</p>
              <p className="text-sm font-medium text-white">
                {target?.min != null && target?.max != null ? `${formatCount(target.min)}-${formatCount(target.max)} kcal` : 'Set up your profile'}
              </p>
            </div>
          </div>
        </section>

        {/* Macro progress bars. */}
        <section className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4" data-testid="nutrition-detail-macros">
          <MacroCard label="Protein" value={totals.protein_g} target={target?.protein_g ?? null} unit="g" accent="bg-emerald-400" />
          <MacroCard label="Carbs" value={totals.carbs_g} target={target?.carbs_g ?? null} unit="g" accent="bg-sky-400" />
          <MacroCard label="Fat" value={totals.fat_g} target={target?.fat_g ?? null} unit="g" accent="bg-amber-400" />
          <MacroCard label="Fiber" value={totals.fiber_g} target={null} unit="g" accent="bg-purple-400" />
        </section>

        {/* Day, week, month and year calorie history with the target guide. */}
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5">
          <DetailHistory
            points={historyPoints}
            testId="nutrition-detail"
            noun="calories"
            formatValue={(value) => `${formatCount(Math.round(value))} kcal`}
            goal={calorieGoal}
            accent="emerald"
            ranges={['D', 'W', 'M', '3M', 'Y']}
            range={range}
            onRangeChange={setRange}
            loading={historyQuery.isLoading && !historyQuery.data}
            error={historyQuery.isError}
          />
        </section>

        {/* Food entries list. */}
        <section className="space-y-3" data-testid="nutrition-detail-entries">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Food today</h2>
            <Link
              to="/fitness?tab=nutrition"
              className="glass-button inline-flex min-h-11 items-center gap-1.5 px-3 text-xs font-semibold"
            >
              <Plus size={13} aria-hidden />
              Add a meal
            </Link>
          </div>

          {entriesQuery.isLoading && !entriesQuery.data ? (
            <div className="h-32 skeleton rounded-xl" aria-hidden />
          ) : entries.length === 0 ? (
            <p data-testid="nutrition-detail-no-entries" className="text-xs text-slate-500">
              No food logged today. Add a meal from the Nutrition tab.
            </p>
          ) : (
            <div className="space-y-2" role="list" aria-label="Food entries">
              {entries.map((entry) => (
                <article
                  key={entry.id}
                  data-testid="nutrition-detail-entry"
                  className="flex items-start justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white break-words [overflow-wrap:anywhere]" title={entry.name}>
                      {entry.name}
                    </p>
                    <p className="text-xs text-slate-500 break-words [overflow-wrap:anywhere]" title={`${entry.meal} - ${entry.servings} serving(s)`}>
                      {entry.meal.charAt(0).toUpperCase() + entry.meal.slice(1)} - {entry.servings} serving(s)
                    </p>
                  </div>
                  <p className="text-sm font-bold text-white tabular-nums text-right">
                    {formatCount(entry.calories)} kcal
                  </p>
                </article>
              ))}
            </div>
          )}
        </section>
      </div>
    </DetailPage>
  );
}

function MacroCard({
  label,
  value,
  target,
  unit,
  accent,
}: {
  label: string;
  value: number;
  target: number | null;
  unit: string;
  accent: string;
}) {
  const pct = target != null && target > 0 ? Math.min(100, Math.round((Math.max(0, value) / target) * 100)) : null;
  return (
    <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
      <p className="text-xs uppercase tracking-wider text-slate-400 font-semibold">{label}</p>
      <p className="text-2xl font-bold text-white mt-0.5 tabular-nums">
        {formatCount(value)}{unit}
      </p>
      {pct != null ? (
        <>
          <p className="mt-1 text-xs text-slate-500">{pct}% of target</p>
          <div className="mt-1 w-full h-2 bg-white/10 rounded-full overflow-hidden">
            <div className={`h-full ${accent}`} style={{ width: `${pct}%` }} />
          </div>
        </>
      ) : null}
    </div>
  );
}
