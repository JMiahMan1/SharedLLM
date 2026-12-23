import { useState, useEffect } from 'react';
import { Flame, ArrowLeft, Copy, AlertTriangle, Sun } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import type { DehydrationGuideResult } from '../../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-14 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';

const FOOD_TYPES = [
  { key: 'herbs', label: 'Herbs', icon: Sun },
  { key: 'fruits', label: 'Fruits', icon: Sun },
  { key: 'vegetables', label: 'Vegetables', icon: Sun },
  { key: 'meat', label: 'Meat (jerky)', icon: Flame },
  { key: 'poultry', label: 'Poultry (jerky)', icon: Flame },
] as const;

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
}

export function DryingTool({ onBack }: { onBack: () => void }) {
  const { dehydrationGuide, executeDebounced } = usePreservationApi();

  const [foodType, setFoodType] = useState<'herbs' | 'fruits' | 'vegetables' | 'meat' | 'poultry'>('herbs');
  const [result, setResult] = useState<DehydrationGuideResult | null>(null);
  const [resultFor, setResultFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Debounced calculation
  useEffect(() => {
    let cancelled = false;
    executeDebounced(dehydrationGuide, { food_type: foodType }).then((data) => {
      if (cancelled) return;
      if (data) {
        setResult(data);
        setResultFor(foodType);
        setError(null);
      }
    });
    return () => { cancelled = true; };
  }, [foodType, executeDebounced, dehydrationGuide]);

  const handleFoodTypeChange = (newType: typeof foodType) => {
    setFoodType(newType);
    setError(null);
  };

  const displayResult = resultFor === foodType ? result : null;

  return (
    <section className={cardClass} aria-labelledby="drying-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="drying-heading" tabIndex={-1} className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <Flame size={20} /> Drying
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-h-11 min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        Meat and poultry must reach a safe internal temperature before drying. Herbs dry at lower heat (95–115°F).
      </p>

      {error && (
        <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-3 text-sm" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      <div className="space-y-4">
        <h3 className="text-sm font-medium text-slate-300">What are you drying?</h3>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-3" role="listbox" aria-label="Choose a food type">
          {FOOD_TYPES.map((f) => (
            <button
              key={f.key}
              type="button"
              role="option"
              aria-selected={foodType === f.key}
              onClick={() => handleFoodTypeChange(f.key)}
              className={`relative p-4 rounded-xl border-2 text-left transition-all min-h-[100px] flex flex-col items-center justify-center gap-2 ${
                foodType === f.key
                  ? 'border-purple-500 bg-purple-500/10'
                  : 'border-white/10 bg-white/5 hover:border-purple-500/50 hover:bg-white/10'
              }`}
            >
              <f.icon size={28} className={foodType === f.key ? 'text-purple-400' : 'text-slate-400'} />
              <span className="font-medium text-sm text-white">{f.label}</span>
            </button>
          ))}
        </div>

        {displayResult && (
          <div className="space-y-4" role="region" aria-live="polite" aria-label="Drying result">
            <div className="rounded-xl border-2 border-purple-500/50 bg-purple-500/10 p-6 text-center">
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Drying temperature</div>
              {displayResult.temp_min_f != null && displayResult.temp_max_f != null ? (
                <div className="text-4xl sm:text-5xl font-bold text-white">
                  {displayResult.temp_min_f === displayResult.temp_max_f
                    ? `${displayResult.temp_min_f}°F`
                    : `${displayResult.temp_min_f}–${displayResult.temp_max_f}°F`}
                </div>
              ) : (
                <div className="text-lg font-medium text-slate-300">See the source link for the exact temperature</div>
              )}
              <div className="text-sm text-slate-300 mt-2">
                {displayResult.time_min_hours != null && displayResult.time_max_hours != null
                  ? (displayResult.time_min_hours === displayResult.time_max_hours
                      ? `${displayResult.time_min_hours} hours`
                      : `${displayResult.time_min_hours}–${displayResult.time_max_hours} hours`)
                  : 'Time depends on the food — see the source link'}
              </div>
            </div>

            <div className="rounded-xl border border-white/10 bg-white/5 p-4">
              <h4 className="text-sm font-semibold text-slate-200 mb-3">What to do</h4>
              <ol className="space-y-2 text-sm text-slate-300">
                <li>Prepare the {displayResult.food_type}: wash, trim, and cut into even pieces.</li>
                <li>Dry at {displayResult.temp_min_f != null && displayResult.temp_max_f != null
                  ? (displayResult.temp_min_f === displayResult.temp_max_f ? `${displayResult.temp_min_f}°F` : `${displayResult.temp_min_f}–${displayResult.temp_max_f}°F`)
                  : 'the temperature shown in the source'} until done.</li>
                <li>Check for doneness: {displayResult.condition}</li>
              </ol>
            </div>

            {/* Safety pre-heat step for meat/poultry */}
            {displayResult.preheat_step && (
              <div className="rounded-xl border-2 border-amber-500/50 bg-amber-500/10 p-4" role="alert">
                <div className="flex items-start gap-2">
                  <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
                  <div className="text-sm text-amber-200">
                    <strong>Safety step before drying:</strong> {displayResult.preheat_step}
                  </div>
                </div>
              </div>
            )}

            <div className="text-[11px] text-slate-500">
              Source: {displayResult.source}
            </div>

            {/* Copy button */}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => copyToClipboard(
                  `${displayResult.food_type}: ${displayResult.temp_min_f != null && displayResult.temp_max_f != null
                    ? `${displayResult.temp_min_f === displayResult.temp_max_f ? displayResult.temp_min_f : `${displayResult.temp_min_f}–${displayResult.temp_max_f}`}°F`
                    : 'temp: follow page'}, ` +
                  `${displayResult.time_min_hours != null && displayResult.time_max_hours != null
                    ? `${displayResult.time_min_hours === displayResult.time_max_hours ? displayResult.time_min_hours : `${displayResult.time_min_hours}–${displayResult.time_max_hours}`}h`
                    : 'time: follow page'}, ` +
                  `${displayResult.condition}${displayResult.preheat_step ? ` | ${displayResult.preheat_step}` : ''} | ${displayResult.source}`
                )}
                className={`${buttonClass} flex-1 min-w-[140px]`}
              >
                <Copy size={12} className="mr-1" /> Copy details
              </button>
            </div>
          </div>
        )}

        {!displayResult && (
          <div className="text-center text-slate-500 py-8">
            Select a food type above to see the temperature and time guide.
          </div>
        )}
      </div>
    </section>
  );
}