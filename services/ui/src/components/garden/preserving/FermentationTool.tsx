import { useState, useEffect } from 'react';
import { Waves, ArrowLeft, Copy } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import { usePreservationUnits, parseWeightToGrams, formatWeight } from './usePreservationStorage';
import type { BrineCalculatorResult } from '../../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass = 'w-full px-3 py-2 min-h-14 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm';
const labelClass = 'flex flex-col gap-1 text-[10px] text-slate-400';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-14 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

const fractions: Record<string, string> = {
  '0.125': '1/8', '0.25': '1/4', '0.333': '1/3', '0.375': '3/8',
  '0.5': '1/2', '0.625': '5/8', '0.667': '2/3', '0.75': '3/4', '0.875': '7/8',
};

function formatKitchenMeasure(value: number | null, unit: 'cup' | 'tbsp'): string {
  if (value == null || value <= 0) return '';
  const whole = Math.floor(value);
  const remainder = value - whole;
  const fracKey = Object.keys(fractions).find(k => Math.abs(parseFloat(k) - remainder) < 0.02);
  const fracStr = fracKey ? fractions[fracKey] : remainder.toFixed(3).replace(/^0/, '');
  if (whole > 0 && fracStr) return `${whole} ${fracStr} ${unit}${value > 1 ? 's' : ''}`;
  if (whole > 0) return `${whole} ${unit}${value > 1 ? 's' : ''}`;
  return `${fracStr} ${unit}`;
}

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
}

export function FermentationTool({ onBack }: { onBack: () => void }) {
  const { brineCalculator, executeDebounced } = usePreservationApi();
  const [units] = usePreservationUnits();

  const [vegetable, setVegetable] = useState('cabbage');
  const [method, setMethod] = useState<'sauerkraut' | 'dill_pickles'>('sauerkraut');
  const [weightInput, setWeightInput] = useState('');
  const [weightGrams, setWeightGrams] = useState<number | null>(null);
  const [result, setResult] = useState<BrineCalculatorResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showWeightHelp, setShowWeightHelp] = useState(false);

  // Debounced calculation
  useEffect(() => {
    if (!weightGrams || weightGrams <= 0) {
      setResult(null);
      return;
    }
    setResult(null);
    let cancelled = false;
    executeDebounced(brineCalculator, {
      vegetable,
      brine_strength: method,
      vegetable_weight_g: weightGrams,
    }).then((data) => {
      if (cancelled) return;
      if (data) {
        setResult(data);
        setError(null);
      }
    });
    return () => { cancelled = true; };
  }, [vegetable, method, weightGrams, executeDebounced, brineCalculator]);

  const handleWeightChange = (value: string) => {
    setWeightInput(value);
    const parsed = parseWeightToGrams(value, units);
    if (parsed !== null) {
      setWeightGrams(parsed);
      setError(null);
    } else {
      setWeightGrams(null);
      setResult(null);
    }
  };

  const handleMethodChange = (newMethod: 'sauerkraut' | 'dill_pickles') => {
    setMethod(newMethod);
    setWeightInput('');
    setWeightGrams(null);
    setResult(null);
    setError(null);
  };

  const weightLabel = method === 'sauerkraut' ? 'Cabbage weight' : 'Cucumber weight';
  const weightPlaceholder = units === 'metric' ? 'e.g., 2268' : 'e.g., 5 lb or 80 oz';

  return (
    <section className={cardClass} aria-labelledby="fermentation-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="fermentation-heading" className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <Waves size={20} /> Fermentation
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-h-11 min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        {method === 'sauerkraut'
          ? 'Sauerkraut: 2.25–2.5% salt by cabbage weight (NCHFP: 3 tbsp canning salt per 5 lb cabbage).'
          : 'Dill pickles: per 4 lb cucumbers, ½ cup salt, ¼ cup vinegar (5%), 8 cups water (NCHFP).'}
      </p>

      {error && (
        <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-3 text-sm" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      <div className="space-y-4">
        <label className={labelClass} htmlFor="ferment-method">
          Method
          <select id="ferment-method" className={selectClass} value={method} onChange={(e) => handleMethodChange(e.target.value as 'sauerkraut' | 'dill_pickles')}>
            <option value="sauerkraut">Sauerkraut (cabbage weight)</option>
            <option value="dill_pickles">Dill pickles (cucumber weight)</option>
          </select>
        </label>

        <label className={labelClass} htmlFor="ferment-veg">
          Vegetable
          <input id="ferment-veg" className={inputClass} value={vegetable} onChange={(e) => setVegetable(e.target.value)} placeholder={method === 'sauerkraut' ? 'Cabbage' : 'Cucumber'} required />
        </label>

        <div className="space-y-2">
          <label className={labelClass} htmlFor="ferment-weight">
            <div className="flex items-center justify-between">
              <span>{weightLabel}</span>
              <button type="button" onClick={() => setShowWeightHelp(!showWeightHelp)} className="text-[10px] text-sky-400 hover:underline">
                {showWeightHelp ? 'Hide' : 'Show'} formats
              </button>
            </div>
            <input
              id="ferment-weight"
              type="text"
              className={inputClass}
              value={weightInput}
              onChange={(e) => handleWeightChange(e.target.value)}
              placeholder={weightPlaceholder}
              required
            />
            {showWeightHelp && (
              <div className="text-[10px] text-slate-500 space-y-1">
                <p>{units === 'metric' ? 'Enter grams (e.g., 2268)' : 'Enter pounds, ounces, or both (e.g., "5 lb", "80 oz", "5 lb 3 oz")'}</p>
                <p>1 lb = 453.6 g &nbsp;|&nbsp; 1 oz = 28.35 g</p>
              </div>
            )}
          </label>
        </div>

        {weightGrams && weightGrams > 0 && (
          <div className="text-sm text-slate-300">
            {units === 'metric'
              ? `Weight: ${weightGrams.toFixed(0)} g`
              : `Weight: ${formatWeight(weightGrams, 'imperial', 'g')}`}
          </div>
        )}

        {result && (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Brine calculation result">
            <div className="flex flex-wrap items-center gap-2 mb-3">
              <span className="font-semibold text-white capitalize">{result.vegetable}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{result.brine_strength === 'dill_pickles' ? 'Dill pickles' : 'Sauerkraut'}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{result.method === 'cabbage_weight' ? 'Cabbage weight method' : 'Dill pickle recipe'}</span>
            </div>

            <div className="space-y-2 text-sm">
              {/* Salt */}
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-slate-400 shrink-0">Salt:</span>
                {result.brine_strength === 'sauerkraut' && result.salt_tbsp != null && (
                  <span className="text-white font-medium">{formatKitchenMeasure(result.salt_tbsp, 'tbsp')}</span>
                )}
                {result.brine_strength === 'dill_pickles' && result.salt_cups != null && (
                  <span className="text-white font-medium">{formatKitchenMeasure(result.salt_cups, 'cup')}</span>
                )}
                <span className="text-slate-400">({result.salt_g.toFixed(1)} g, {result.salt_oz.toFixed(2)} oz)</span>
              </div>

              {/* Vinegar for dill pickles */}
              {result.brine_strength === 'dill_pickles' && result.vinegar_cups != null && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-400 shrink-0">Vinegar (5%):</span>
                  <span className="text-white font-medium">{formatKitchenMeasure(result.vinegar_cups, 'cup')}</span>
                  <span className="text-slate-400">({(result.vinegar_cups * 236.588).toFixed(0)} ml)</span>
                </div>
              )}

              {/* Water - only for dill pickles */}
              {result.brine_strength === 'dill_pickles' && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-400 shrink-0">Water:</span>
                  <span className="text-white font-medium">{result.water_cups.toFixed(2)} cups</span>
                  <span className="text-slate-400">({result.water_weight_g.toFixed(0)} g)</span>
                </div>
              )}

              {result.vegetable_weight_g != null && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-400 shrink-0">{method === 'sauerkraut' ? 'Cabbage' : 'Cucumbers'}:</span>
                  <span className="text-white">{result.vegetable_weight_g.toFixed(0)} g</span>
                </div>
              )}
            </div>

            <div className="text-xs text-slate-400 mt-3">
              Source: {result.source}
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => copyToClipboard(
                  `${result.vegetable} brine (${result.brine_strength}): ${result.salt_g.toFixed(1)} g salt` +
                  `${result.brine_strength === 'dill_pickles' && result.vinegar_cups ? `, ${formatKitchenMeasure(result.vinegar_cups, 'cup')} vinegar` : ''}` +
                  `${result.brine_strength === 'dill_pickles' ? `, ${result.water_cups.toFixed(2)} cups water` : ''} — ${result.source}`
                )}
                className={`${buttonClass} flex-1 min-w-[140px]`}
              >
                <Copy size={12} className="mr-1" /> Copy details
              </button>
            </div>
          </div>
        )}

        {!result && weightGrams && weightGrams > 0 && (
          <div className="text-center text-slate-500 py-4">
            Calculating…
          </div>
        )}

        {!weightGrams && (
          <div className="text-center text-slate-500 py-4">
            Enter the {weightLabel.toLowerCase()} to see the brine amounts.
          </div>
        )}
      </div>
    </section>
  );
}