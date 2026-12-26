import { useMemo, useState } from 'react';
import { ChefHat, Clock, Flame, Loader2, RotateCcw, Search, Scissors, Utensils } from 'lucide-react';
import type { CookbookRecipe } from '../../types/api';
import { MEAL_LABELS, PROTEIN_LABELS, formatCookTime } from '../../lib/recipeDoc';
import { sortRecipes, type RecipeSort } from '../../lib/recipeSort';
import RecipePhoto from './RecipePhoto';
import StarRating from './StarRating';

const SORTS: [RecipeSort, string][] = [
  ['top', 'Top rated'],
  ['made', 'Most made'],
  ['staples', 'Uses most staples'],
  ['quick', 'Quickest'],
  ['new', 'Newest'],
  ['az', 'A to Z'],
];

const QUICK = [
  ['quick', 'Under 30 min'],
  ['staples', 'Pantry staples'],
  ['favorites', '4★ and up'],
  ['untried', 'Never made'],
  ['mine', 'Added by me'],
] as const;
type Quick = (typeof QUICK)[number][0];

function Chip({ active, onClick, children, testId }: { active: boolean; onClick: () => void; children: React.ReactNode; testId?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      data-testid={testId}
      className={`min-h-9 shrink-0 rounded-full border px-3 text-xs transition-colors pointer-coarse:min-h-11 ${
        active
          ? 'border-purple-400/60 bg-purple-500/25 text-white'
          : 'border-white/10 bg-white/5 text-slate-300 hover:border-white/20 hover:text-white'
      }`}
    >
      {children}
    </button>
  );
}

function RecipeTile({
  recipe,
  onOpen,
  gardenMatchPaths,
}: {
  recipe: CookbookRecipe;
  onOpen: () => void;
  gardenMatchPaths?: Set<string>;
}) {
  const time = formatCookTime(recipe.total_minutes);
  const matchesGarden = Boolean(gardenMatchPaths?.has(recipe.path));
  return (
    <button
      type="button"
      onClick={onOpen}
      data-testid={`recipe-tile-${recipe.path}`}
      className="group flex flex-col overflow-hidden rounded-2xl border border-white/5 bg-white/[0.03] text-left shadow-lg shadow-black/20 transition hover:-translate-y-0.5 hover:border-purple-400/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-purple-400"
    >
      {/* The words are in the flow: a long name or enlarged text makes the card taller instead of being cut. */}
      <div className="relative flex aspect-[4/5] w-full flex-col sm:aspect-[4/4.4]">
        <div className="absolute inset-0 overflow-hidden" aria-hidden>
          <RecipePhoto
            path={recipe.image ? recipe.path : null}
            file={recipe.image}
            meal={recipe.meal}
            className="h-full w-full transition-transform duration-500 group-hover:scale-105"
          />
        </div>
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/85 via-black/25 to-transparent" aria-hidden />
        <div className="relative flex flex-wrap items-start justify-between gap-1 p-2">
          {recipe.made > 0 && (
            <span className="rounded-full bg-black/55 px-2 py-0.5 text-xs font-semibold text-white backdrop-blur">
              Made {recipe.made}×
            </span>
          )}
          {recipe.ratings > 0 && (
            <span className="ml-auto flex items-center gap-0.5 rounded-full bg-black/55 px-2 py-0.5 text-xs font-semibold text-amber-200 backdrop-blur">
              ★ {recipe.rating?.toFixed(1)}
            </span>
          )}
          {matchesGarden && (
            <span className="ml-auto flex items-center gap-0.5 rounded-full bg-emerald-500/90 px-2 py-0.5 text-xs font-semibold text-white backdrop-blur">
              <Scissors size={10} className="mr-0.5" />
              Fresh from garden
            </span>
          )}
        </div>
        <div className="relative mt-auto p-3 pt-8">
          <span className="block text-base font-semibold [overflow-wrap:anywhere] leading-tight text-white drop-shadow">{recipe.title}</span>
          <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-white/75">
            {time ? (
              <span className="flex items-center gap-1">
                <Clock size={11} aria-hidden /> {time}
              </span>
            ) : null}
            {recipe.proteins[0] && recipe.proteins[0] !== 'vegetarian' ? <span>{PROTEIN_LABELS[recipe.proteins[0]] ?? recipe.proteins[0]}</span> : null}
            {recipe.proteins[0] === 'vegetarian' ? <span>Meatless</span> : null}
            {recipe.calories ? (
              <span className="flex items-center gap-0.5">
                <Flame size={10} aria-hidden /> {recipe.calories}
              </span>
            ) : null}
          </span>
        </div>
      </div>
      <span className="flex items-center justify-between gap-2 px-3 py-2 text-xs text-slate-400">
        <span>{MEAL_LABELS[recipe.meal] ?? recipe.meal}</span>
        {recipe.ratings > 0 ? <StarRating value={recipe.rating} size={11} /> : <span className="text-slate-500">Not rated</span>}
      </span>
    </button>
  );
}

/**
 * The family cookbook as a shelf of cards: search, then narrow by the kind of
 * meal, the main protein and a few quick filters, sorted by what the family
 * likes, makes most, or can cook from the pantry.
 */
export default function RecipeBrowser({
  recipes,
  me,
  loading,
  error,
  onRetry,
  onOpen,
  freshInGarden = false,
  gardenMatchPaths: gardenMatchPathsProp = new Set<string>(),
}: {
  recipes: CookbookRecipe[];
  me: string;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onOpen: (recipe: CookbookRecipe) => void;
  freshInGarden?: boolean;
  gardenMatchPaths?: Set<string>;
}) {
  const [query, setQuery] = useState('');
  const [meal, setMeal] = useState<string | null>(null);
  const [protein, setProtein] = useState<string | null>(null);
  const [quick, setQuick] = useState<Set<Quick>>(new Set());
  const [sort, setSort] = useState<RecipeSort>('top');

  const meals = useMemo(() => Object.keys(MEAL_LABELS).filter((key) => recipes.some((r) => r.meal === key)), [recipes]);
  const proteins = useMemo(
    () => Object.keys(PROTEIN_LABELS).filter((key) => recipes.some((r) => r.proteins.includes(key))),
    [recipes],
  );

  const gardenMatchPaths = gardenMatchPathsProp;

  const visible = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const filtered = recipes.filter((recipe) => {
      if (meal && recipe.meal !== meal) return false;
      if (protein && !recipe.proteins.includes(protein)) return false;
      if (quick.has('quick') && !(recipe.total_minutes && recipe.total_minutes <= 30)) return false;
      if (quick.has('staples') && recipe.staples.length < 3) return false;
      if (quick.has('favorites') && !((recipe.rating ?? 0) >= 4)) return false;
      if (quick.has('untried') && recipe.made > 0) return false;
      if (quick.has('mine') && recipe.owner !== me) return false;
      if (freshInGarden && gardenMatchPaths.size > 0) {
        if (!gardenMatchPaths.has(recipe.path)) return false;
      }
      if (words.length) {
        const hay = [recipe.title, ...recipe.tags, ...recipe.staples, recipe.meal, ...recipe.proteins, recipe.owner_label]
          .join(' ')
          .toLowerCase();
        if (!words.every((word) => hay.includes(word))) return false;
      }
      return true;
    });
    return sortRecipes(filtered, sort);
  }, [recipes, query, meal, protein, quick, sort, me, freshInGarden, gardenMatchPaths]);

  const toggleQuick = (key: Quick) =>
    setQuick((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const filtering = Boolean(query.trim() || meal || protein || quick.size);
  const reset = () => {
    setQuery('');
    setMeal(null);
    setProtein(null);
    setQuick(new Set());
  };

  return (
    <div className="space-y-3" data-testid="recipe-browser">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <label className="relative min-w-0 sm:flex-1">
          <Search size={15} className="pointer-events-none absolute left-3 top-1/2 z-10 -translate-y-1/2 text-slate-500" aria-hidden />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search the cookbook"
            aria-label="Search the cookbook"
            type="search"
            className="glass-input min-h-11 w-full py-2 pl-9 pr-3 text-base"
          />
        </label>
        <select
          value={sort}
          onChange={(event) => setSort(event.target.value as RecipeSort)}
          aria-label="Sort recipes"
          className="glass-input min-h-11 w-full sm:w-56 px-2 text-base sm:px-3"
        >
          {SORTS.map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </div>

      {meals.length > 1 && (
        <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1" role="group" aria-label="Kind of meal">
          <Chip active={!meal} onClick={() => setMeal(null)}>
            <ChefHat size={12} className="mr-1 inline" aria-hidden />
            All meals
          </Chip>
          {meals.map((key) => (
            <Chip key={key} active={meal === key} onClick={() => setMeal(meal === key ? null : key)} testId={`meal-chip-${key}`}>
              {MEAL_LABELS[key]}
            </Chip>
          ))}
        </div>
      )}
      <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1">
      {proteins.length > 1 && (
        <div className="flex shrink-0 gap-1.5" role="group" aria-label="Main protein">
          <Chip active={!protein} onClick={() => setProtein(null)}>
            <Utensils size={12} className="mr-1 inline" aria-hidden />
            Any protein
          </Chip>
          {proteins.map((key) => (
            <Chip key={key} active={protein === key} onClick={() => setProtein(protein === key ? null : key)} testId={`protein-chip-${key}`}>
              {PROTEIN_LABELS[key]}
            </Chip>
          ))}
        </div>
      )}
      {proteins.length > 1 && <span className="my-1.5 w-px shrink-0 bg-white/10" aria-hidden />}
      <div className="flex shrink-0 gap-1.5" role="group" aria-label="Quick filters">
        {QUICK.map(([key, label]) => (
          <Chip key={key} active={quick.has(key)} onClick={() => toggleQuick(key)} testId={`quick-chip-${key}`}>
            {label}
          </Chip>
        ))}
        {filtering && (
          <button type="button" onClick={reset} className="flex min-h-9 shrink-0 items-center gap-1 px-2 text-xs text-slate-400 hover:text-white">
            <RotateCcw size={12} aria-hidden /> Clear
          </button>
        )}
      </div>
      </div>

      {loading && (
        <p className="flex items-center gap-2 py-10 text-sm text-slate-400">
          <Loader2 size={16} className="animate-spin" /> Opening the cookbook...
        </p>
      )}
      {error && (
        <div className="rounded-2xl border border-amber-500/20 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          {error}{' '}
          <button type="button" onClick={onRetry} className="font-semibold underline">
            Try again
          </button>
        </div>
      )}
      {!loading && !error && recipes.length === 0 && (
        <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-10 text-center text-sm text-slate-400">
          The cookbook is empty. Add the first recipe with "Add a recipe".
        </p>
      )}
      {!loading && recipes.length > 0 && (
        <p className="text-xs text-slate-500" aria-live="polite">
          {visible.length === recipes.length ? `${recipes.length} recipes` : `${visible.length} of ${recipes.length} recipes`}
        </p>
      )}
      {!loading && recipes.length > 0 && visible.length === 0 && (
        <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-8 text-center text-sm text-slate-400">
          Nothing matches.{' '}
          <button type="button" onClick={reset} className="font-semibold text-purple-300 underline">
            Clear the filters
          </button>
        </p>
      )}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(8.5em,1fr))] gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5">
        {visible.map((recipe) => (
          <RecipeTile
            key={recipe.path}
            recipe={recipe}
            onOpen={() => onOpen(recipe)}
            gardenMatchPaths={gardenMatchPaths}
          />
        ))}
      </div>
    </div>
  );
}
