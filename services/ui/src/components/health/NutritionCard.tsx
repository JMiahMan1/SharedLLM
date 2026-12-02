import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Utensils } from 'lucide-react';
import { api } from '../../services/api';
import {
  calorieSummary,
  localDay,
  nutritionProgress,
  targetLabel,
} from '../../lib/healthHub';
import { isKidMode } from '../../lib/healthSwitches';
import MetricCard from './MetricCard';

interface Props {
  onOpen?: () => void;
}

/**
 * The dashboard Food card: calories against the person's range, the three
 * macros, and the night's meal logging one tap away on the Nutrition tab.
 */
export default function NutritionCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);
  const { data: summary, isLoading, isError } = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });

  if (isLoading) return <div className="h-40 skeleton rounded-2xl" data-testid="nutrition-card" aria-hidden />;

  const nutrition = summary?.nutrition;
  const kid = isKidMode(summary?.profile);
  const progress = nutritionProgress(nutrition?.totals.calories ?? 0, nutrition?.target);
  const logged = Boolean(nutrition?.logged);

  return (
    <MetricCard
      testId="nutrition-card"
      title="Food"
      icon={Utensils}
      value={
        isError || !nutrition
          ? 'No data'
          : kid
            ? logged
              ? `${nutrition.entries_count} ${nutrition.entries_count === 1 ? 'thing' : 'things'}`
              : 'Nothing logged'
            : logged
              ? `${Math.round(nutrition.totals.calories).toLocaleString()} kcal`
              : 'Nothing logged'
      }
      unit={!kid && nutrition ? 'today' : undefined}
      caption={
        isError
          ? 'Food could not be loaded.'
          : nutrition
            ? kid
              ? 'Meals and snacks logged today'
              : logged
                ? `${targetLabel(nutrition.target)}: ${calorieSummary(nutrition)}`
                : 'Log a meal to see the day against your range.'
            : 'No food logged today.'
      }
      onOpen={onOpen}
      openLabel="Open nutrition and meal logging"
    >
      {nutrition && (
        <>
          <div className="h-2 overflow-hidden rounded-full bg-white/[0.06]" aria-hidden>
            <div
              className={`h-full rounded-full ${progress.over ? 'bg-amber-500' : 'bg-emerald-500'}`}
              style={{ width: `${progress.percent ?? 0}%` }}
            />
          </div>
          <dl className="grid grid-cols-3 gap-2" data-testid="nutrition-macros">
            {[
              { key: 'protein', label: 'Protein', value: nutrition.totals.protein_g },
              { key: 'carbs', label: 'Carbs', value: nutrition.totals.carbs_g },
              { key: 'fat', label: 'Fat', value: nutrition.totals.fat_g },
            ].map((macro) => (
              <div key={macro.key} className="rounded-lg border border-white/5 bg-white/[0.03] p-2">
                <dt className="text-[10px] text-slate-500">{macro.label}</dt>
                <dd className="text-sm font-semibold tabular-nums text-white">{Math.round(macro.value)}g</dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </MetricCard>
  );
}
