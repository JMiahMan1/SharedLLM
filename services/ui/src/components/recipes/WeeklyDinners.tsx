import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { CalendarDays, Eraser, Loader2, Sparkles, Utensils } from 'lucide-react';
import { api } from '../../services/api';
import type { WeekSuggestion } from '../../types/api';
import { PLAN_DAYS, type PlanDay, type WeeklyPlan } from '../../lib/mealPlan';
import { showUndoToast } from '../../lib/undoToast';
import { useDebounce } from '../../hooks/useDebounce';
import { PHONE_QUERY, useMediaQuery } from '../../hooks/useMediaQuery';
import {
  NO_TARGETS,
  clearWeeklyTargets,
  readTarget,
  readWeeklyTargets,
  writeWeeklyTargets,
} from '../../lib/weeklyTargets';
import BottomSheet from '../ui/BottomSheet';

/** How long typing has to stop before the cookbook is asked again. */
export const TARGET_DEBOUNCE_MS = 500;

const MENU_ITEM_SELECTOR = '[role="menuitem"]';

/** "Lighter option" reads on the card as "Lighter". */
function shortTag(mealType: string): string {
  const text = mealType.toLowerCase();
  if (text.includes('light')) return 'Lighter';
  if (text.includes('heart')) return 'Heartier';
  return 'Balanced';
}

function tagColour(tag: string): string {
  if (tag === 'Lighter') return 'border-emerald-400/30 bg-emerald-400/10 text-emerald-200';
  if (tag === 'Heartier') return 'border-amber-400/30 bg-amber-400/10 text-amber-200';
  return 'border-sky-400/30 bg-sky-400/10 text-sky-200';
}

/** One of the three quiet numbers under the calories. */
function Macro({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="flex flex-1 flex-col items-center gap-0.5">
      <span className="text-[10px] uppercase tracking-wide text-slate-500">{label}</span>
      <span className="text-xs font-medium tabular-nums text-slate-300">{value == null ? '—' : `${Math.round(value)} g`}</span>
    </div>
  );
}

/**
 * The seven days, each showing what is already planned there.
 *
 * Arrow keys, Home and End walk the list, Escape closes it, and closing puts
 * focus back on the "Plan this meal" button it came from.
 */
function DayList({
  plan,
  onPick,
  onDismiss,
  testIdPrefix,
}: {
  plan: WeeklyPlan;
  onPick: (day: PlanDay) => void;
  onDismiss: () => void;
  testIdPrefix: string;
}) {
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    listRef.current?.querySelector<HTMLButtonElement>(MENU_ITEM_SELECTOR)?.focus();

    const handleKeys = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onDismiss();
        return;
      }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
      const items = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>(MENU_ITEM_SELECTOR) ?? []);
      if (items.length === 0) return;
      event.preventDefault();
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      let next = 0;
      if (event.key === 'End') next = items.length - 1;
      else if (event.key === 'ArrowDown') next = current < 0 ? 0 : (current + 1) % items.length;
      else if (event.key === 'ArrowUp') next = current < 0 ? items.length - 1 : (current - 1 + items.length) % items.length;
      items[next]?.focus();
    };

    document.addEventListener('keydown', handleKeys);
    return () => document.removeEventListener('keydown', handleKeys);
  }, [onDismiss]);

  return (
    <div ref={listRef} role="menu" aria-label="Choose a day" className="p-1">
      {PLAN_DAYS.map((day) => {
        const planned = plan[day].title;
        return (
          <button
            key={day}
            type="button"
            role="menuitem"
            data-testid={`${testIdPrefix}-${day}`}
            onClick={() => onPick(day)}
            className="flex min-h-11 w-full items-center justify-between gap-3 rounded-xl px-3 text-left text-xs text-slate-200 hover:bg-white/10 focus-visible:bg-white/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-purple-400"
          >
            <span className="w-8 shrink-0 font-semibold text-slate-100">{day}</span>
            <span className={`min-w-0 flex-1 truncate text-right ${planned ? 'text-slate-400' : 'text-slate-600'}`}>
              {planned ?? 'No dinner yet'}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function Tags({ suggestion }: { suggestion: WeekSuggestion }) {
  const tag = shortTag(suggestion.meal_type);
  return (
    <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium ${tagColour(tag)}`}>{tag}</span>
  );
}

/**
 * The weekly dinners panel: dishes that suit this week's targets, each one a
 * tap away from its recipe and one day away from the plan.
 *
 * Typing a target waits for a pause and keeps the current list visible while
 * the new one loads, so the panel never flashes back to a spinner; the two
 * targets are remembered per account on this device.
 */
export default function WeeklyDinners({
  asUser,
  plan,
  onSave,
  onOpenRecipe,
  onClose,
}: {
  asUser?: 'admin';
  plan: WeeklyPlan;
  /** Writes the whole week plan at once, so a fill or an undo is one save. */
  onSave: (next: WeeklyPlan) => Promise<boolean> | boolean;
  /** Opens the recipe of a dish that was tapped. */
  onOpenRecipe: (suggestion: WeekSuggestion) => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const account = asUser ?? 'me';
  const phone = useMediaQuery(PHONE_QUERY);

  const [targets, setTargets] = useState(() => readWeeklyTargets(account));
  const [openMenuFor, setOpenMenuFor] = useState<string | null>(null);
  const triggerRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  // A different account may be sending as Admin: re-read that account's targets.
  // Resetting during render (not an effect) avoids a cascading render.
  const [prevAccount, setPrevAccount] = useState(account);
  if (account !== prevAccount) {
    setPrevAccount(account);
    setTargets(readWeeklyTargets(account));
  }

  const caloriesReading = readTarget(targets.calories, 'kcal');
  const proteinReading = readTarget(targets.protein, 'g');

  const debouncedCalories = useDebounce(targets.calories, TARGET_DEBOUNCE_MS);
  const debouncedProtein = useDebounce(targets.protein, TARGET_DEBOUNCE_MS);
  const asked = useMemo(
    () => ({ calories: readTarget(debouncedCalories, 'kcal').value, protein: readTarget(debouncedProtein, 'g').value }),
    [debouncedCalories, debouncedProtein],
  );

  const weekQuery = useQuery({
    queryKey: ['recipe-week-suggestions', account, asked.calories, asked.protein],
    queryFn: () =>
      api.cookbookWeekSuggestions({
        as_user: asUser,
        calorie_target: asked.calories ?? undefined,
        protein_target: asked.protein ?? undefined,
      }),
    staleTime: 60_000,
    retry: false,
    // The old list stays on screen while the new one loads.
    placeholderData: keepPreviousData,
  });

  const suggestions = useMemo(() => weekQuery.data?.suggestions ?? [], [weekQuery.data]);
  const allPlanned = weekQuery.data?.all_planned === true;
  const hasTarget = targets.calories.trim() !== '' || targets.protein.trim() !== '';

  const updateTargets = (next: { calories?: string; protein?: string }) => {
    setTargets((current) => {
      const merged = { ...current, ...next };
      writeWeeklyTargets(account, merged);
      return merged;
    });
  };

  const clearTargets = () => {
    clearWeeklyTargets(account);
    setTargets(NO_TARGETS);
  };

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['recipe-week-suggestions'] });
  }, [queryClient]);

  const emptyDays = PLAN_DAYS.filter((day) => !plan[day].title);

  /** Put a dish on a day, remembering the dinner it replaces for Undo. */
  const planOn = useCallback(
    async (suggestion: WeekSuggestion, day: PlanDay) => {
      const before = plan[day].title;
      const saved = await onSave({ ...plan, [day]: { title: suggestion.title, cooked: false } });
      setOpenMenuFor(null);
      if (!saved) return;
      refresh();
      showUndoToast(`${suggestion.title} is ${day}'s dinner`, () => {
        void onSave({ ...plan, [day]: { title: before, cooked: false } });
        refresh();
      });
    },
    [onSave, plan, refresh],
  );

  /** Give the empty days the suggestions in order, never a planned dinner. */
  const fillEmptyDays = useCallback(async () => {
    if (emptyDays.length === 0) {
      toast('Every day this week already has a dinner');
      return;
    }
    const picked = emptyDays.slice(0, suggestions.length).map((day, index) => [day, suggestions[index]] as const);
    if (picked.length === 0) {
      toast('No suggestions to place yet');
      return;
    }
    const next: WeeklyPlan = { ...plan };
    for (const [day, suggestion] of picked) next[day] = { title: suggestion.title, cooked: false };
    const saved = await onSave(next);
    if (!saved) return;
    refresh();
    showUndoToast(
      `Filled ${picked.length === 1 ? 'one day' : `${picked.length} days`} with suggestions`,
      () => {
        void onSave(plan);
        refresh();
      },
    );
  }, [emptyDays, onSave, plan, refresh, suggestions]);

  const dismissMenu = (dishKey: string) => {
    setOpenMenuFor(null);
    triggerRefs.current[dishKey]?.focus();
  };

  const showSkeletons = weekQuery.isLoading;
  const updating = weekQuery.isFetching && !weekQuery.isLoading;

  return (
    <section
      className="glass-panel space-y-4 rounded-3xl p-4"
      aria-label="Weekly dinners"
      data-testid="recipe-weekly-suggestions"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <CalendarDays size={15} className="text-purple-300" />
            Weekly dinners
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            {hasTarget ? 'Dishes closest to your targets this week' : 'Dishes across the cookbook, light to heartier'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {updating && (
            <span className="flex items-center gap-1 text-[11px] text-slate-400" data-testid="recipe-weekly-updating">
              <Loader2 size={11} className="animate-spin" aria-hidden />
              Updating
            </span>
          )}
          <button type="button" onClick={onClose} className="glass-button min-h-11 px-3 text-[11px]">
            Close
          </button>
        </div>
      </div>

      <div className="flex items-end gap-2">
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-[11px] text-slate-400">
          <span className="truncate">Calories</span>
          <span className="relative block">
            <input
              type="text"
              inputMode="numeric"
              autoComplete="off"
              value={targets.calories}
              onChange={(event) => updateTargets({ calories: event.target.value })}
              placeholder="Any"
              aria-label="Calories per serving"
              aria-invalid={caloriesReading.hint ? true : undefined}
              aria-describedby={caloriesReading.hint ? 'recipe-weekly-calorie-hint' : undefined}
              data-testid="recipe-weekly-calorie-target"
              className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 pl-3 pr-12 text-sm text-slate-100 placeholder:text-slate-600"
            />
            <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-[11px] text-slate-500">
              kcal
            </span>
          </span>
        </label>
        <label className="flex min-w-0 flex-1 flex-col gap-1 text-[11px] text-slate-400">
          <span className="truncate">Protein</span>
          <span className="relative block">
            <input
              type="text"
              inputMode="numeric"
              autoComplete="off"
              value={targets.protein}
              onChange={(event) => updateTargets({ protein: event.target.value })}
              placeholder="Any"
              aria-label="Protein per serving (g)"
              aria-invalid={proteinReading.hint ? true : undefined}
              aria-describedby={proteinReading.hint ? 'recipe-weekly-protein-hint' : undefined}
              data-testid="recipe-weekly-protein-target"
              className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 pl-3 pr-12 text-sm text-slate-100 placeholder:text-slate-600"
            />
            <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-[11px] text-slate-500">
              g
            </span>
          </span>
        </label>
        {(hasTarget || targets.calories !== '' || targets.protein !== '') && (
          <button
            type="button"
            onClick={clearTargets}
            className="glass-button min-h-11 px-3 text-[11px]"
            data-testid="recipe-weekly-clear-targets"
          >
            <Eraser size={12} />
            Clear
          </button>
        )}
      </div>

      {caloriesReading.hint && (
        <p id="recipe-weekly-calorie-hint" className="-mt-2 text-[11px] text-amber-300" data-testid="recipe-weekly-calorie-hint">
          {caloriesReading.hint}
        </p>
      )}
      {proteinReading.hint && (
        <p id="recipe-weekly-protein-hint" className="-mt-2 text-[11px] text-amber-300" data-testid="recipe-weekly-protein-hint">
          {proteinReading.hint}
        </p>
      )}

      {!showSkeletons && !weekQuery.isError && suggestions.length > 0 && emptyDays.length > 0 && (
        <button
          type="button"
          onClick={() => void fillEmptyDays()}
          className="glass-button min-h-11 px-3 text-xs"
          data-testid="recipe-weekly-fill"
        >
          <Sparkles size={13} />
          Fill my empty days
        </button>
      )}

      {showSkeletons ? (
        <div className="grid gap-3 md:grid-cols-2 min-[1180px]:grid-cols-3" aria-hidden data-testid="recipe-weekly-loading">
          {[0, 1, 2].map((n) => (
            <div key={n} className="h-44 animate-pulse rounded-2xl border border-white/10 bg-white/[0.04]" />
          ))}
        </div>
      ) : weekQuery.isError ? (
        <div className="rounded-2xl border border-rose-400/25 bg-rose-500/10 p-4 text-center" data-testid="recipe-weekly-error">
          <p className="text-xs text-rose-200">Could not load the week's dishes.</p>
          <p className="mt-1 text-[11px] text-rose-300/80">Check the connection, then try again.</p>
          <button type="button" onClick={() => void weekQuery.refetch()} className="glass-button mt-3 min-h-11 px-3 text-xs">
            Try again
          </button>
        </div>
      ) : suggestions.length === 0 ? (
        <div className="rounded-2xl border border-white/10 bg-black/20 p-4 text-center" data-testid="recipe-weekly-empty">
          {allPlanned ? (
            <>
              <p className="text-xs text-slate-300">Every dish that suits these targets is already on this week's plan.</p>
              <p className="mt-1 text-[11px] text-slate-500">
                Clear a day on the This week tab, or clear the targets to see lighter and heartier dishes.
              </p>
            </>
          ) : (
            <>
              <p className="text-xs text-slate-300">No recipe states its nutrition yet.</p>
              <p className="mt-1 text-[11px] text-slate-500">
                Add calories and protein to a recipe, or clear the targets above to browse everything.
              </p>
            </>
          )}
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 min-[1180px]:grid-cols-3">
          {suggestions.map((suggestion: WeekSuggestion, index) => {
            const key = String(index);
            const open = openMenuFor === key;
            return (
              <article
                key={`${suggestion.path}-${index}`}
                className="flex h-full flex-col gap-3 rounded-2xl border border-white/10 bg-black/20 p-3 transition hover:border-purple-400/40"
                data-testid={`recipe-weekly-dish-${index}`}
              >
                <button
                  type="button"
                  onClick={() => onOpenRecipe(suggestion)}
                  className="flex flex-1 flex-col gap-2 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-purple-400"
                >
                  <span className="flex items-start justify-between gap-2">
                    <span className="text-sm font-semibold leading-snug text-slate-100">{suggestion.title}</span>
                    <Tags suggestion={suggestion} />
                  </span>
                  <span className="flex items-baseline gap-1">
                    <span className="text-2xl font-semibold tabular-nums text-slate-50">{suggestion.calories}</span>
                    <span className="text-[11px] text-slate-500"> kcal</span>
                  </span>
                  <span className="flex items-center divide-x divide-white/5 rounded-lg bg-white/[0.03] py-1.5">
                    <Macro label="Protein" value={suggestion.protein_g} />
                    <Macro label="Carbs" value={suggestion.carbs_g} />
                    <Macro label="Fat" value={suggestion.fat_g} />
                  </span>
                </button>
                <div className="relative">
                  <button
                    type="button"
                    ref={(node) => {
                      triggerRefs.current[key] = node;
                    }}
                    onClick={() => setOpenMenuFor(open ? null : key)}
                    aria-expanded={open}
                    aria-haspopup="menu"
                    data-testid={`recipe-weekly-plan-${index}`}
                    className="glass-button min-h-11 w-full px-2 text-xs"
                  >
                    <Utensils size={12} />
                    Plan this meal
                  </button>
                  {open && !phone && (
                    <div className="glass-menu absolute left-0 z-30 mt-1 w-56 overflow-y-auto" style={{ maxHeight: 'min(60vh, 320px)' }}>
                      <DayList
                        plan={plan}
                        testIdPrefix={`recipe-weekly-plan-day-${index}`}
                        onPick={(day) => void planOn(suggestion, day)}
                        onDismiss={() => dismissMenu(key)}
                      />
                    </div>
                  )}
                </div>
                {open && phone && (
                  <BottomSheet open title="Which day?" onClose={() => dismissMenu(key)} testId="recipe-weekly-day-sheet">
                    <DayList
                      plan={plan}
                      testIdPrefix={`recipe-weekly-plan-day-${index}`}
                      onPick={(day) => void planOn(suggestion, day)}
                      onDismiss={() => dismissMenu(key)}
                    />
                  </BottomSheet>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
