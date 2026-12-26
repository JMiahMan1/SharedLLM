import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { CalendarDays, Eraser, Loader2, Sparkles, Utensils, ChevronDown, Image } from 'lucide-react';
import { api } from '../../services/api';
import type { WeekSuggestion } from '../../types/api';
import { PLAN_DAYS, type DayPlan, type PlanDay, type WeeklyPlan } from '../../lib/mealPlan';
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
import { createPortal } from 'react-dom';

/** How long typing has to stop before the cookbook is asked again. */
export const TARGET_DEBOUNCE_MS = 500;

const MENU_ITEM_SELECTOR = '[role="menuitem"]';

/** "Lighter option" reads on the card as "Lighter". */
/** Room the seven days need below a button, with the phone and tablet bar along the bottom. */
const MENU_ROOM = 420;

function shortTag(mealType: string): string {
  const text = mealType.toLowerCase();
  if (text.includes('light')) return 'Lighter';
  if (text.includes('heart')) return 'Heartier';
  return 'Balanced';
}

function tagColour(tag: string): string {
  if (tag === 'Lighter') return '!border-emerald-400/30 !bg-emerald-400/10 !text-emerald-200';
  if (tag === 'Heartier') return '!border-amber-400/30 !bg-amber-400/10 !text-amber-200';
  return '!border-sky-400/30 !bg-sky-400/10 !text-sky-200';
}

/** One of the three quiet numbers under the calories. */
function Macro({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="flex flex-1 flex-col items-center gap-0.5">
      <span className="text-[10px] uppercase tracking-wide text-slate-500">{label}</span>
      <span className="text-xs font-medium tabular-nums text-slate-400">{value == null ? '-' : `${Math.round(value)} g`}</span>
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
    <div
      ref={listRef}
      role="menu"
      aria-label="Choose a day"
      className="p-1"
    >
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
            <span className={`min-w-0 flex-1 [overflow-wrap:anywhere] text-right ${planned ? 'text-slate-400' : 'text-slate-600'}`}>
              {planned ?? 'No dinner yet'}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function DayMenuPortal({
  plan,
  onPick,
  onDismiss,
  testIdPrefix,
  triggerRect,
  openUpwards,
  isOpen,
}: {
  plan: WeeklyPlan;
  onPick: (day: PlanDay) => void;
  onDismiss: () => void;
  testIdPrefix: string;
  triggerRect?: DOMRect | null;
  openUpwards?: boolean;
  isOpen: boolean;
}) {
  const handleOutsideClick = useCallback((event: MouseEvent) => {
    const target = event.target as HTMLElement;
    if (!target.closest('[role="menu"]') && !target.closest('[aria-haspopup="menu"]')) {
      onDismiss();
    }
  }, [onDismiss]);

  useEffect(() => {
    if (!isOpen) return;
    document.addEventListener('pointerdown', handleOutsideClick);
    return () => document.removeEventListener('pointerdown', handleOutsideClick);
  }, [isOpen, handleOutsideClick]);

  if (!isOpen) return null;

  return createPortal(
    <div
      className="fixed z-[60]"
      style={{
        left: Math.max(8, Math.min(triggerRect?.left ?? 8, window.innerWidth - 232)),
        ...(openUpwards
          ? { bottom: window.innerHeight - (triggerRect?.top ?? 0) + 8 }
          : { top: (triggerRect?.bottom ?? 0) + 8 }),
      }}
    >
      <div className="glass-menu max-h-[60vh] w-56 overflow-y-auto rounded-xl border border-white/10 bg-slate-900/95 shadow-xl backdrop-blur">
        <DayList
          plan={plan}
          testIdPrefix={testIdPrefix}
          onPick={onPick}
          onDismiss={onDismiss}
        />
      </div>
    </div>,
    document.body
  );
}

function Tags({ suggestion, className }: { suggestion: WeekSuggestion; className?: string }) {
  const tag = shortTag(suggestion.meal_type);
  return (
    <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium ${tagColour(tag)} ${className ?? ''}`}>{tag}</span>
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
  plan: initialPlan,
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
  const [plan, setPlan] = useState(initialPlan);
  /** The day the week strip lights up after a fill. */
  const [justFilledDay, setJustFilledDay] = useState<string | null>(null);
  const [menuTriggerRect, setMenuTriggerRect] = useState<DOMRect | null>(null);
  const [targetsExpanded, setTargetsExpanded] = useState(false);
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
    setTargetsExpanded(false);
  };

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['recipe-week-suggestions'] });
  }, [queryClient]);

  const emptyDays = PLAN_DAYS.filter((day) => !plan[day].title);

  /**
   * The plan as it is now, not as it was when a handler was written: every
   * save and every undo is built on top of this, so a change made in between
   * is kept instead of being written back over.
   */
  const planRef = useRef(plan);
  useLayoutEffect(() => {
    planRef.current = plan;
  }, [plan]);

  /** The last plan the store accepted, used to put the screen back on a failed save. */
  const lastSavedRef = useRef(plan);

  // A change made elsewhere (the This week tab, another device) becomes the base
  // for the next save or undo, so it is never overwritten.
  useEffect(() => {
    lastSavedRef.current = initialPlan;
    const current = planRef.current;
    const same = PLAN_DAYS.every(
      (day) => current[day].title === initialPlan[day].title && current[day].cooked === initialPlan[day].cooked,
    );
    if (!same) setPlan(initialPlan);
  }, [initialPlan]);

  const save = useCallback(
    async (next: WeeklyPlan) => {
      setPlan(next);
      const saved = await onSave(next);
      if (!saved) {
        setPlan(lastSavedRef.current);
        return false;
      }
      lastSavedRef.current = next;
      return true;
    },
    [onSave],
  );

  /**
   * Put one day back after an Undo, but only for the days it still owns: a day
   * someone planned again while the toast was up keeps its new dinner, and the
   * old dinner comes back with its `cooked` value.
   */
  const undoDays = useCallback(
    async (restore: Partial<Record<PlanDay, DayPlan>>, expect: Partial<Record<PlanDay, string>>) => {
      const current = planRef.current;
      const next: WeeklyPlan = { ...current };
      for (const day of PLAN_DAYS) {
        const want = restore[day];
        if (!want) continue;
        // Only undo where the dish this action set is still the one on the day.
        if (current[day].title !== expect[day]) continue;
        next[day] = want;
      }
      if (await save(next)) {
        // Refresh after the save has finished, not next to it.
        refresh();
      }
    },
    [save, refresh],
  );

  /** Put a dish on a day, remembering the dinner it replaces for Undo. */
  const planOn = useCallback(
    async (suggestion: WeekSuggestion, day: PlanDay) => {
      setOpenMenuFor(null);
      const before = planRef.current[day];
      const nextPlan: WeeklyPlan = { ...planRef.current, [day]: { title: suggestion.title, cooked: false } };
      if (!(await save(nextPlan))) return;
      // Refresh after the save has finished, not next to it.
      refresh();
      showUndoToast(`${suggestion.title} is ${day}'s dinner`, () => {
        void undoDays({ [day]: before }, { [day]: suggestion.title });
      });
    },
    [save, refresh, undoDays],
  );

  /** Give the empty days the suggestions in order, never a planned dinner. */
  const fillEmptyDays = useCallback(async () => {
    const currentPlan = planRef.current;
    const currentEmptyDays = PLAN_DAYS.filter((day) => !currentPlan[day].title);
    if (currentEmptyDays.length === 0) {
      toast('Every day this week already has a dinner');
      return;
    }
    const currentSuggestions = suggestions;
    const picked = currentEmptyDays.slice(0, currentSuggestions.length).map((day, index) => [day, currentSuggestions[index]] as const);
    if (picked.length === 0) {
      toast('No suggestions to place yet');
      return;
    }
    const nextPlan: WeeklyPlan = { ...currentPlan };
    const beforeMap: Partial<Record<PlanDay, DayPlan>> = {};
    const placedMap: Partial<Record<PlanDay, string>> = {};
    for (const [day, suggestion] of picked) {
      beforeMap[day] = currentPlan[day];
      placedMap[day] = suggestion.title;
      nextPlan[day] = { title: suggestion.title, cooked: false };
    }
    if (!(await save(nextPlan))) return;
    // Refresh after the save has finished, not next to it.
    refresh();
    setJustFilledDay(picked[0][0]);
    window.setTimeout(() => setJustFilledDay(null), 2000);
    showUndoToast(
      `Filled ${picked.length === 1 ? 'one day' : `${picked.length} days`} with suggestions`,
      () => {
        void undoDays(beforeMap, placedMap);
      },
    );
  }, [save, refresh, undoDays, suggestions]);

  // On a phone the page's own header fills half the screen: bring the dishes up.
  const panelRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (phone) panelRef.current?.scrollIntoView?.({ block: 'start' });
  }, [phone]);

  const dismissMenu = (dishKey: string) => {
    setOpenMenuFor(null);
    triggerRefs.current[dishKey]?.focus();
  };

  const showSkeletons = weekQuery.isLoading;
  const targetsClosed = !hasTarget && !targetsExpanded && targets.calories === '' && targets.protein === '';
  const updating = weekQuery.isFetching && !weekQuery.isLoading;

  const handlePlanButtonClick = (key: string) => {
    const trigger = triggerRefs.current[key];
    if (trigger) {
      setMenuTriggerRect(trigger.getBoundingClientRect());
    }
    setOpenMenuFor((prev) => (prev === key ? null : key));
  };

  // Week strip data
  const weekStripDays = PLAN_DAYS.map((day) => ({
    day,
    title: plan[day].title,
    cooked: plan[day].cooked,
    isEmpty: !plan[day].title,
  }));

  const prefersReducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');

  return (
    <section
      ref={panelRef}
      className="glass-panel scroll-mt-20 space-y-3 rounded-3xl p-3 sm:space-y-4 sm:p-4"
      aria-label="Weekly dinner suggestions"
      data-testid="recipe-weekly-suggestions"
    >
      <div className="flex items-center justify-between gap-2">
        <div>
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

      {/* Week strip at top */}
      <div
        className="grid grid-cols-7 gap-1 sm:gap-2"
        role="group"
        aria-label="This week's plan"
        data-testid="recipe-weekly-week-strip"
      >
        {weekStripDays.map(({ day, title, cooked, isEmpty }) => (
          <div
            key={day}
            role="img"
            className={`relative flex min-w-0 flex-col items-center gap-1 rounded-xl px-2 py-1.5 text-[10px] transition ${
              isEmpty
                ? 'bg-white/5 text-slate-500 border border-white/10'
                : cooked
                ? 'bg-emerald-500/20 text-emerald-200 border border-emerald-400/30'
                : 'bg-purple-500/20 text-purple-200 border border-purple-400/30'
            }${justFilledDay === day && !prefersReducedMotion ? ' animate-pulse' : ''}`}
            data-testid={`week-strip-${day}`}
            aria-label={`${day}: ${title ?? 'No dinner'}${cooked ? ' (cooked)' : ''}`}
          >
            <span className="font-semibold text-slate-100">{day}</span>
            <span className={`w-full text-center [overflow-wrap:anywhere] ${isEmpty ? 'text-slate-500' : 'text-slate-300'}`}>
              {title ?? '-'}
            </span>
            {justFilledDay === day && !prefersReducedMotion && (
              <span className="absolute -top-1 -right-1 h-2 w-2 rounded-full bg-emerald-400 animate-pulse" aria-hidden />
            )}
          </div>
        ))}
      </div>

      {/* Targets and the fill button share one row until the targets are opened */}
      <div className={targetsClosed ? 'flex gap-2' : 'space-y-2'}>
        {/* Targets row - expanded when has targets or user opened it */}
        {(hasTarget || targetsExpanded) && (
          <div className="flex items-end gap-2">
            <label className="flex min-w-0 gap-2 items-center text-[11px] text-slate-400">
              <span className="[overflow-wrap:anywhere]">Calories</span>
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
                  className="min-h-11 rounded-xl border border-white/10 bg-black/30 pl-3 pr-12 text-sm text-slate-100 placeholder:text-slate-600"
                />
                <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-[11px] text-slate-500">
                  kcal
                </span>
              </span>
            </label>
            <label className="flex min-w-0 gap-2 items-center text-[11px] text-slate-400">
              <span className="[overflow-wrap:anywhere]">Protein</span>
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
                  className="min-h-11 rounded-xl border border-white/10 bg-black/30 pl-3 pr-12 text-sm text-slate-100 placeholder:text-slate-600"
                />
                <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-[11px] text-slate-500">
                  g
                </span>
              </span>
            </label>
            <button
              type="button"
              onClick={clearTargets}
              className="glass-button min-h-11 px-3 text-[11px]"
              data-testid="recipe-weekly-clear-targets"
            >
              <Eraser size={12} />
              Clear
            </button>
          </div>
        )}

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

        {/* Collapsed targets row when empty and not expanded */}
        {targetsClosed && (
          <button
            type="button"
            onClick={() => setTargetsExpanded(true)}
            className="flex items-center gap-2 min-w-0 flex-1 min-h-11 px-3 rounded-xl border border-white/10 bg-black/20 text-sm text-slate-400 hover:border-white/20 hover:text-slate-300"
            data-testid="recipe-weekly-targets-collapsed"
          >
            <CalendarDays size={14} className="text-slate-500" />
            <span className="flex-1 text-left">Targets</span>
            <ChevronDown size={14} className="text-slate-500" />
          </button>
        )}

        {/* Fill button - strong action */}
        {!showSkeletons && !weekQuery.isError && suggestions.length > 0 && emptyDays.length > 0 && (
          <button
            type="button"
            onClick={() => void fillEmptyDays()}
            className={`glass-button min-h-11 ${targetsClosed ? 'flex-[2]' : 'w-full'} px-3 text-xs bg-purple-500/20 border-purple-400/30 text-purple-200 hover:bg-purple-500/30 hover:border-purple-400/50 font-semibold`}
            data-testid="recipe-weekly-fill"
          >
            <Sparkles size={13} className="mr-1" />
            Fill my empty days
          </button>
        )}
      </div>

      {/* Loading / Error / Empty / Content */}
      {showSkeletons ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3" aria-hidden data-testid="recipe-weekly-loading">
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
        <div
          className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3"
          role="list"
          aria-label="Weekly dinner suggestions"
          data-testid="recipe-weekly-grid"
          style={{
            gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
          }}
        >
          {suggestions.map((suggestion: WeekSuggestion, index) => {
            const key = String(index);
            const open = openMenuFor === key;

            return (
              <article
                key={`${suggestion.path}-${index}`}
                className="grid grid-cols-1 gap-2 rounded-2xl border border-white/10 bg-black/20 p-3"
                role="listitem"
                data-testid={`recipe-weekly-dish-${index}`}
              >
                {/* Recipe image */}
                <button
                  type="button"
                  onClick={() => onOpenRecipe(suggestion)}
                  className="relative aspect-[2/1] rounded-xl text-left sm:aspect-[4/3] overflow-hidden border border-white/10 bg-black/20 focus-visible:outline focus-visible:outline-2 focus-visible:outline-purple-400"
                  aria-label={`View recipe: ${suggestion.title}`}
                >
                  {suggestion.image ? (
                    <img
                      src={suggestion.image}
                      alt=""
                      className="w-full h-full object-cover"
                      aria-hidden="true"
                    />
                  ) : (
                    <div className="absolute inset-0 flex items-center justify-center bg-gradient-to-br from-purple-500/30 to-indigo-600/20">
                      <Image size={32} className="text-white/30" aria-hidden />
                    </div>
                  )}
                  <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/20 to-transparent" aria-hidden />
                  <div className="absolute inset-x-0 bottom-0 p-3">
                    <span className="line-clamp-2 text-sm font-semibold leading-tight text-white drop-shadow">{suggestion.title}</span>
                  </div>
                  <Tags suggestion={suggestion} className="absolute left-3 top-3 backdrop-blur-md" />
                </button>

                <div className="mt-2 flex items-baseline gap-1">
                  <span className="text-2xl font-semibold tabular-nums text-slate-50">{suggestion.calories}</span>
                  <span className="text-[11px] text-slate-500"> kcal</span>
                </div>
                <div className="flex items-center divide-x divide-white/5 rounded-lg bg-white/[0.03] py-1.5">
                  <Macro label="Protein" value={suggestion.protein_g} />
                  <Macro label="Carbs" value={suggestion.carbs_g} />
                  <Macro label="Fat" value={suggestion.fat_g} />
                </div>
                <button
                  type="button"
                  ref={(node) => {
                    triggerRefs.current[key] = node;
                  }}
                  onClick={() => handlePlanButtonClick(key)}
                  aria-expanded={open}
                  aria-haspopup="menu"
                  data-testid={`recipe-weekly-plan-${index}`}
                  className="mt-3 glass-button w-full min-h-11 px-2 text-xs text-slate-300 hover:text-slate-100 hover:bg-white/10"
                >
                  <Utensils size={12} className="mr-1" />
                  Plan this meal
                </button>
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

      {/* Day menu portal for desktop/tablet - rendered via portal for stacking above other content */}
      {!phone && openMenuFor && (
        <DayMenuPortal
          plan={plan}
          testIdPrefix={`recipe-weekly-plan-day-${openMenuFor}`}
          onPick={(day) => void planOn(suggestions[Number(openMenuFor)], day)}
          onDismiss={() => dismissMenu(openMenuFor)}
          triggerRect={menuTriggerRect}
          openUpwards={menuTriggerRect ? menuTriggerRect.bottom + MENU_ROOM > window.innerHeight : false}
          isOpen={true}
        />
      )}
    </section>
  );
}