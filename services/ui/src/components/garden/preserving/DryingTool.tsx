import { useState, useEffect } from 'react';
import { Flame, ArrowLeft, Copy, AlertTriangle, Sun } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import { usePreservationAltitude, usePreservationUnits } from './usePreservationStorage';
import type { DehydrationGuideResult } from '../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass = 'w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-11 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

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
  const [error, setError] = useState<string | null>(null);

  // Debounced calculation
  useEffect(() => {
    executeDebounced(dehydrationGuide, { food_type: foodType }).then((data) => {
      if (data) {
        setResult(data);
        setError(null);
      }
    });
  }, [foodType, executeDebounced, dehydrationGuide]);

  const handleFoodTypeChange = (newType: typeof foodType) => {
    setFoodType(newType);
    setResult(null);
    setError(null);
  };

  return (
    <section className={cardClass} aria-labelledby="drying-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="drying-heading" className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <Flame size={20} /> Drying
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-h-11 min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        Meat and poultry must reach safe internal temperature before dehydrating (USDA FSIS). Herbs: 95–115°F.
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

        {result && (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Dehydration guide result">
            <div className="flex flex-wrap items-center gap-2 mb-3">
              <span className="font-semibold text-white">{result.food_type.charAt(0).toUpperCase() + result.food_type.slice(1)}</span>
            </div>

            {/* Hero: Temperature */}
            <div className="text-center mb-4">
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Temperature</div>
              {result.temp_min_f != null && result.temp_max_f != null ? (
                <div className="text-4xl sm:text-5xl font-bold text-emerald-300">
                  {result.temp_min_f === result.temp_max_f
                    ? `${result.temp_min_f}°F`
                    : `${result.temp_min_f}–${result.temp_max_f}°F`}
                </div>
              ) : (
                <div className="text-lg font-medium text-slate-300">Follow the NCHFP page for specific food</div>
              )}
            </div>

            {/* Time range */}
            <div className="text-center mb-4">
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Time range</div>
              {result.time_min_hours != null && result.time_max_hours != null ? (
                <div className="text-2xl font-bold text-white">
                  {result.time_min_hours === result.time_max_hours
                    ? `${result.time_min_hours} hours`
                    : `${result.time_min_hours}–${result.time_max_hours} hours`}
                </div>
              ) : (
                <div className="text-lg font-medium text-slate-300">Follow the NCHFP page for specific food</div>
              )}
            </div>

            {/* Condition / doneness test */}
            <div className="rounded-lg border border-white/10 bg-white/5 p-3 mb-4">
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">How to tell when it's done</div>
              <p className="text-sm text-slate-200">{result.condition}</p>
            </div>

            {/* Safety pre-heat step for meat/poultry */}
            {result.preheat_step && (
              <div className="rounded-xl border-2 border-amber-500/50 bg-amber-500/10 p-4 mb-4" role="alert">
                <div className="flex items-start gap-2">
                  <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
                  <div className="text-sm text-amber-200">
                    <strong>Critical safety step:</strong> {result.preheat_step}
                  </div>
                </div>
              </div>
            )}

            {/* Source */}
            <div className="text-xs text-slate-400 mb-4">
              Source: {result.source}
            </div>

            {/* Copy button */}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => copyToClipboard(
                  `${result.food_type}: ${result.temp_min_f != null && result.temp_max_f != null
                    ? `${result.temp_min_f === result.temp_max_f ? result.temp_min_f : `${result.temp_min_f}–${result.temp_max_f}`}°F`
                    : 'temp: follow page'}, ` +
                  `${result.time_min_hours != null && result.time_max_hours != null
                    ? `${result.time_min_hours === result.time_max_hours ? result.time_min_hours : `${result.time_min_hours}–${result.time_max_hours}`}h`
                    : 'time: follow page'}, ` +
                  `${result.condition}${result.preheat_step ? ` | ${result.preheat_step}` : ''} | ${result.source}`
                )}
                className={`${buttonClass} flex-1 min-w-[140px]`}
              >
                <Copy size={12} className="mr-1" /> Copy details
              </button>
            </div>
          </div>
        )}

        {!result && (
          <div className="text-center text-slate-500 py-8">
            Select a food type above to see the temperature and time guide.
          </div>
        )}
      </div>
    </section>
  );
}