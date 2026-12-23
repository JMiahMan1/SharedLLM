import { useState, useEffect, useRef } from 'react';
import { ChefHat, ArrowLeft, Copy, AlertTriangle, CheckCircle, Timer, RotateCw } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import { usePreservationAltitude } from './usePreservationStorage';
import type { CanningAltitudeAdjustedResult, CanningRuleOfThumbResult, CanningChecklistResult, ChecklistStepResult } from '../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass = 'w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm';
const labelClass = 'flex flex-col gap-1 text-[10px] text-slate-400';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-11 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

type Step = 'food' | 'jar-altitude' | 'result';

const CANNING_FOODS = [
  // Water bath
  { key: 'tomato_crushed', label: 'Tomato, crushed (hot)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: true },
  { key: 'tomato_whole_halved_packed_in_water', label: 'Tomato, whole/halved in water', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: true },
  { key: 'tomato_sauce', label: 'Tomato sauce', method: 'water_bath_canning' as const, headspace: 0.25, needsAcid: true },
  { key: 'apple_sauce', label: 'Applesauce', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'peaches_halved_sliced', label: 'Peaches, halved/sliced (hot)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'peaches_raw_halved_sliced', label: 'Peaches, halved/sliced (raw)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'pears_halved', label: 'Pears, halved', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'sliced_apples_hot', label: 'Apples, sliced (hot)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'whole_berries_hot', label: 'Whole berries (hot)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  { key: 'whole_berries_raw', label: 'Whole berries (raw)', method: 'water_bath_canning' as const, headspace: 0.5, needsAcid: false },
  // Pressure
  { key: 'green_beans', label: 'Green beans', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'carrots', label: 'Carrots', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'corn_whole_kernel', label: 'Corn, whole kernel', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'potatoes', label: 'Potatoes, white (hot)', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'meat_poultry_strips_cubes', label: 'Meat/poultry strips or cubes', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'broth_stock', label: 'Meat stock', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
  { key: 'chicken_turkey_stock', label: 'Chicken/turkey stock', method: 'pressure_canning' as const, headspace: 1.0, needsAcid: false },
];

const PRESSURE_FOODS = CANNING_FOODS.filter(f => f.method === 'pressure_canning');
const WATER_BATH_FOODS = CANNING_FOODS.filter(f => f.method === 'water_bath_canning');

const RULE_OF_THUMB_KINDS = [
  { key: 'jam', label: 'Jam' },
  { key: 'jelly', label: 'Jelly' },
  { key: 'fruit_preserve', label: 'Fruit preserve' },
  { key: 'vinegar_pickles', label: 'Vinegar pickles' },
];

function methodLabel(method: string): string {
  return method === 'water_bath_canning' ? 'Water-bath canning' : 'Pressure canning';
}

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
}

export function CanningTool({ onBack }: { onBack: () => void }) {
  const { canningAltitudeAdjusted, canningRuleOfThumb, canningAcidification, canningChecklist, executeDebounced } = usePreservationApi();
  const [storedAltitude, setStoredAltitude] = usePreservationAltitude();

  const [step, setStep] = useState<Step>('food');
  const [method, setMethod] = useState<'water_bath_canning' | 'pressure_canning'>('water_bath_canning');
  const [food, setFood] = useState<string>('');
  const [jarSize, setJarSize] = useState<'pint' | 'quart'>('pint');
  const [altitude, setAltitude] = useState(storedAltitude);
  const [gaugeType, setGaugeType] = useState<'dial' | 'weighted'>('dial');
  const [ruleOfThumbKind, setRuleOfThumbKind] = useState('jam');
  const [ruleOfThumbSeaLevelTime, setRuleOfThumbSeaLevelTime] = useState(10);

  const [altitudeResult, setAltitudeResult] = useState<CanningAltitudeAdjustedResult | null>(null);
  const [ruleOfThumbResult, setRuleOfThumbResult] = useState<CanningRuleOfThumbResult | null>(null);
  const [checklistResult, setChecklistResult] = useState<CanningChecklistResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const lastAltitudeRequestRef = useRef<{ food: string; method: string; jarSize: string; altitude: number; gaugeType: string } | null>(null);
  const lastRuleOfThumbRequestRef = useRef<{ kind: string; seaLevelTime: number; altitude: number } | null>(null);

  // Initialize food on mount based on method
  useEffect(() => {
    if (!food) {
      const foods = method === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;
      if (foods.length > 0) {
        setFood(foods[0].key);
      }
    }
  }, []);

  // Sync altitude with storage (one-way: storage -> state)
  useEffect(() => {
    setAltitude(storedAltitude);
  }, [storedAltitude]);

  // Reset food when method changes
  useEffect(() => {
    const foods = method === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;
    setFood(foods[0]?.key || '');
    setAltitudeResult(null);
    setRuleOfThumbResult(null);
    setChecklistResult(null);
    setError(null);
  }, [method]);

  // Persist altitude to storage when changed by user
  useEffect(() => {
    if (altitude !== storedAltitude) {
      setStoredAltitude(altitude);
    }
  }, [altitude, storedAltitude, setStoredAltitude]);

  const filteredFoods = method === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;

  // Debounced altitude-adjusted calculation
  useEffect(() => {
    if (step !== 'result' || !food) return;
    const key = { food, method, jarSize, altitude, gaugeType };
    if (lastAltitudeRequestRef.current &&
        lastAltitudeRequestRef.current.food === key.food &&
        lastAltitudeRequestRef.current.method === key.method &&
        lastAltitudeRequestRef.current.jarSize === key.jarSize &&
        lastAltitudeRequestRef.current.altitude === key.altitude &&
        lastAltitudeRequestRef.current.gaugeType === key.gaugeType) {
      return;
    }
    lastAltitudeRequestRef.current = key;

    if (method === 'pressure_canning' && !PRESSURE_FOODS.find(f => f.key === food)) {
      setError('This food is not in the USDA pressure-canning table. Pressure canning is for low-acid foods only.');
      return;
    }

    executeDebounced(canningAltitudeAdjusted, {
      food,
      method,
      jar_size: jarSize,
      altitude_ft: altitude,
      gauge_type: method === 'pressure_canning' ? gaugeType : undefined,
    }).then((data) => {
      if (data) {
        setAltitudeResult(data);
        setError(null);
        // Also fetch acidification if needed
        if (data.acidification_needed) {
          executeDebounced(canningAcidification, { food, jar_size: jarSize, batch_jars: 1 });
        }
      }
    });
  }, [step, food, method, jarSize, altitude, gaugeType, executeDebounced, canningAltitudeAdjusted, canningAcidification]);

  // Debounced rule of thumb calculation
  useEffect(() => {
    if (step !== 'result' || !ruleOfThumbKind) return;
    const key = { kind: ruleOfThumbKind, seaLevelTime: ruleOfThumbSeaLevelTime, altitude };
    if (lastRuleOfThumbRequestRef.current &&
        lastRuleOfThumbRequestRef.current.kind === key.kind &&
        lastRuleOfThumbRequestRef.current.seaLevelTime === key.seaLevelTime &&
        lastRuleOfThumbRequestRef.current.altitude === key.altitude) {
      return;
    }
    lastRuleOfThumbRequestRef.current = key;

    executeDebounced(canningRuleOfThumb, {
      kind: ruleOfThumbKind,
      sea_level_time_min: ruleOfThumbSeaLevelTime,
      altitude_ft: altitude,
    }).then((data) => {
      if (data) {
        setRuleOfThumbResult(data);
        setError(null);
      }
    });
  }, [step, ruleOfThumbKind, ruleOfThumbSeaLevelTime, altitude, executeDebounced, canningRuleOfThumb]);

  const handleFoodSelect = (newFood: string) => {
    setFood(newFood);
    setStep('jar-altitude');
    setAltitudeResult(null);
    setRuleOfThumbResult(null);
    setChecklistResult(null);
    setError(null);
  };

  const handleMethodChange = (newMethod: 'water_bath_canning' | 'pressure_canning') => {
    setMethod(newMethod);
    const foods = newMethod === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;
    if (foods.length > 0) {
      setFood(foods[0].key);
    }
    setStep('food');
    setAltitudeResult(null);
    setRuleOfThumbResult(null);
    setChecklistResult(null);
    setError(null);
  };

  const handleContinueToResult = () => {
    if (!food) return;
    setStep('result');
  };

  const handleBackToFood = () => {
    setStep('food');
  };

  const handleBackToJarAltitude = () => {
    setStep('jar-altitude');
  };

  const handleStartChecklist = () => {
    if (!altitudeResult) return;
    executeDebounced(canningChecklist, {
      method: altitudeResult.method,
      food: altitudeResult.food,
      jar_size: altitudeResult.jar_size,
      altitude_ft: altitudeResult.altitude_ft,
      gauge_type: altitudeResult.gauge_type || undefined,
    }).then((data) => {
      if (data) setChecklistResult(data);
    });
  };

  const renderFoodCards = () => (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" role="listbox" aria-label="Choose a food">
      {filteredFoods.map((f) => (
        <button
          key={f.key}
          type="button"
          role="option"
          aria-selected={food === f.key}
          onClick={() => handleFoodSelect(f.key)}
          className={`relative p-3 rounded-xl border-2 text-left transition-all min-h-[100px] ${
            food === f.key
              ? 'border-purple-500 bg-purple-500/10'
              : 'border-white/10 bg-white/5 hover:border-purple-500/50 hover:bg-white/10'
          }`}
        >
          <div className="font-medium text-sm text-white">{f.label}</div>
          <div className="text-[10px] text-slate-400 mt-1">{methodLabel(f.method)}</div>
          <div className="text-[10px] text-slate-500 mt-1">Headspace: {f.headspace} in</div>
          {f.needsAcid && (
            <div className="text-[10px] text-amber-300 mt-1 flex items-center gap-1">
              <AlertTriangle size={10} /> Acid needed
            </div>
          )}
        </button>
      ))}
    </div>
  );

  const renderJarAltitude = () => (
    <div className="space-y-4">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <label className={labelClass} htmlFor="canning-jar">
          Jar size
          <select id="canning-jar" className={selectClass} value={jarSize} onChange={(e) => setJarSize(e.target.value as 'pint' | 'quart')}>
            <option value="pint">Pint</option>
            <option value="quart">Quart</option>
          </select>
        </label>
        <label className={labelClass} htmlFor="canning-altitude">
          Altitude (feet)
          <input id="canning-altitude" type="number" min="0" max="10000" step="100" className={inputClass} value={altitude} onChange={(e) => setAltitude(Number(e.target.value))} />
        </label>
        {method === 'pressure_canning' && (
          <label className={labelClass} htmlFor="canning-gauge">
            Pressure gauge
            <select id="canning-gauge" className={selectClass} value={gaugeType} onChange={(e) => setGaugeType(e.target.value as 'dial' | 'weighted')}>
              <option value="dial">Dial gauge</option>
              <option value="weighted">Weighted gauge</option>
            </select>
          </label>
        )}
        <label className={labelClass} htmlFor="canning-method-switch">
          Method
          <select id="canning-method-switch" className={selectClass} value={method} onChange={(e) => handleMethodChange(e.target.value as 'water_bath_canning' | 'pressure_canning')}>
            <option value="water_bath_canning">Water-bath canning</option>
            <option value="pressure_canning">Pressure canning</option>
          </select>
        </label>
      </div>
      <div className="flex gap-3">
        <button type="button" onClick={handleBackToFood} className={`${buttonClass} flex-1`}>
          <ArrowLeft size={14} className="mr-1" /> Back
        </button>
        <button type="button" onClick={handleContinueToResult} className={`${buttonClass} flex-1 !bg-purple-600 !text-white`}>
          Show processing time <RotateCw size={14} className="ml-1" />
        </button>
      </div>
    </div>
  );

  const renderResult = () => {
    const result = altitudeResult || ruleOfThumbResult;
    if (!result) return null;

    const foodInfo = CANNING_FOODS.find(f => f.key === result.food);
    const isRuleOfThumb = !!ruleOfThumbResult;

    return (
      <div className="space-y-4" role="region" aria-live="polite" aria-label="Canning result">
        {/* Hero answer */}
        <div className="rounded-xl border-2 border-purple-500/50 bg-purple-500/10 p-6 text-center">
          <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">
            {isRuleOfThumb ? 'Rule-of-thumb adjusted time' : 'Processing time'}
          </div>
          <div className="text-4xl sm:text-5xl font-bold text-white">
            {result.adjusted_processing_min} minutes
          </div>
          <div className="text-sm text-slate-300 mt-2">
            {foodInfo?.label || result.food} · {result.jar_size || 'jar size not specified'} · {result.altitude_ft} ft
            {result.pressure_psi && <span> · {result.pressure_psi} psi ({result.gauge_type} gauge)</span>}
          </div>
        </div>

        {/* What to do */}
        <div className="rounded-xl border border-white/10 bg-white/5 p-4">
          <h4 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
            <Timer size={14} /> What to do
          </h4>
          <ol className="space-y-2 text-sm text-slate-300">
            <li>Prepare jars and lids (wash in hot soapy water).</li>
            <li>Prepare the food: wash, peel, chop as your recipe requires.</li>
            <li>Heat the food to the temperature your recipe specifies.</li>
            <li>Fill jars, leaving {result.headspace_inches ?? foodInfo?.headspace ?? 0.5} inch headspace.</li>
            {result.acidification_needed && (
              <li>Add acid: {result.acid_type} — {result.acid_amount}.</li>
            )}
            <li>Wipe rims, apply lids and bands (finger-tight).</li>
            <li>
              Process in {methodLabel(result.method)} at {result.altitude_ft} ft altitude
              {result.pressure_psi ? ` at ${result.pressure_psi} psi` : ''} for {result.adjusted_processing_min} minutes.
            </li>
            <li>Remove jars, cool undisturbed 12–24 hours. Check seals: press center of lid — should not flex.</li>
          </ol>
        </div>

        {/* Safety notes */}
        {isRuleOfThumb && (
          <div className="rounded-xl border-2 border-amber-500/50 bg-amber-500/10 p-4">
            <div className="flex items-start gap-2">
              <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="text-sm text-amber-200">
                <strong>Rule of thumb, not a published time.</strong> This is an estimate for a high-acid recipe not in the USDA tables.
                Use a tested recipe when possible. Jar size and headspace: follow your recipe.
              </div>
            </div>
          </div>
        )}

        {result.acidification_needed && !isRuleOfThumb && (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
            <div className="flex items-start gap-2">
              <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="text-sm text-amber-200">
                <strong>Acidification required:</strong> {result.acid_type} — {result.acid_amount}.
                This food must be acidified for water-bath canning safety.
              </div>
            </div>
          </div>
        )}

        {/* Source */}
        <div className="text-[11px] text-slate-500">
          Source: {result.source}
        </div>

        {/* Actions */}
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            onClick={() => copyToClipboard(
              `${methodLabel(result.method)} ${foodInfo?.label || result.food}, ${result.jar_size || ''}, ${result.altitude_ft} ft: ${result.adjusted_processing_min} min${result.acidification_needed ? ` | Acid: ${result.acid_amount}` : ''}`
            )}
            className={`${buttonClass} flex-1 min-w-[140px]`}
          >
            <Copy size={12} className="mr-1" /> Copy details
          </button>
          {!isRuleOfThumb && !checklistResult && (
            <button
              type="button"
              onClick={handleStartChecklist}
              className={`${buttonClass} flex-1 min-w-[140px] !bg-emerald-600 !text-white`}
            >
              <CheckCircle size={12} className="mr-1" /> Start the checklist
            </button>
          )}
          <button
            type="button"
            onClick={handleBackToJarAltitude}
            className={`${buttonClass} flex-1 min-w-[140px]`}
          >
            <ArrowLeft size={14} className="mr-1" /> Change inputs
          </button>
        </div>

        {/* Checklist */}
        {checklistResult && (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Canning checklist">
            <h4 className="text-sm font-semibold text-emerald-200 mb-3 flex items-center gap-2">
              <CheckCircle size={14} /> Step-by-step checklist
            </h4>
            <ol className="space-y-3">
              {checklistResult.steps.map((step: ChecklistStepResult) => (
                <li key={step.step_number} className="flex items-start gap-3 p-3 rounded-lg bg-white/5 border border-white/10">
                  <span className="flex-shrink-0 w-8 h-8 rounded-full bg-emerald-600 text-white text-xs font-bold flex items-center justify-center">
                    {step.step_number}
                  </span>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm text-slate-200">{step.instruction}</p>
                    <div className="mt-1 flex items-center gap-2 text-xs">
                      {step.timer_minutes && (
                        <>
                          <Timer size={12} className="text-sky-400" />
                          <span className="text-sky-300">Timer: {step.timer_minutes} min</span>
                        </>
                      )}
                      {step.reminder_24h && (
                        <>
                          <RotateCw size={12} className="text-amber-400" />
                          <span className="text-amber-300">Set 24-hour seal-check reminder when done</span>
                        </>
                      )}
                    </div>
                  </div>
                </li>
              ))}
            </ol>
            {checklistResult.seal_check_date && (
              <div className="mt-3 text-xs text-slate-400">
                Seal check due: <span className="text-white">{new Date(checklistResult.seal_check_date).toLocaleString()}</span>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const renderRuleOfThumb = () => (
    <div className="space-y-4">
      <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
        <div className="flex items-start gap-2 mb-3">
          <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
          <div className="text-sm text-amber-200">
            <strong>Use this only when your recipe is not in the USDA tables.</strong>
            For jam, jelly, fruit preserves, or vinegar pickles with a sea-level time of 20 minutes or less.
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className={labelClass} htmlFor="rot-kind">
            Recipe kind
            <select id="rot-kind" className={selectClass} value={ruleOfThumbKind} onChange={(e) => setRuleOfThumbKind(e.target.value)}>
              {RULE_OF_THUMB_KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
            </select>
          </label>
          <label className={labelClass} htmlFor="rot-time">
            Sea-level time (minutes, ≤20)
            <input id="rot-time" type="number" min="1" max="20" step="1" className={inputClass} value={ruleOfThumbSeaLevelTime} onChange={(e) => setRuleOfThumbSeaLevelTime(Number(e.target.value))} />
          </label>
          <label className={labelClass} htmlFor="rot-altitude">
            Altitude (feet)
            <input id="rot-altitude" type="number" min="0" max="8000" step="100" className={inputClass} value={altitude} onChange={(e) => setAltitude(Number(e.target.value))} />
          </label>
        </div>
      </div>
      <div className="flex gap-3">
        <button type="button" onClick={handleBackToFood} className={`${buttonClass} flex-1`}>
          <ArrowLeft size={14} className="mr-1" /> Back
        </button>
        <button type="button" onClick={handleContinueToResult} className={`${buttonClass} flex-1 !bg-amber-500 !text-slate-950`}>
          Show adjusted time <RotateCw size={14} className="ml-1" />
        </button>
      </div>
    </div>
  );

  return (
    <section className={cardClass} aria-labelledby="canning-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="canning-heading" className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <ChefHat size={20} /> Canning
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-h-11 min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        USDA / NCHFP tabulated values only. No estimates. Low-acid foods rejected for water-bath canning.
      </p>

      {error && (
        <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-3 text-sm" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      {step === 'food' && (
        <>
          <div className="mb-4">
            <label className={labelClass} htmlFor="canning-method-main">
              Canning method
              <select id="canning-method-main" className={selectClass} value={method} onChange={(e) => handleMethodChange(e.target.value as 'water_bath_canning' | 'pressure_canning')}>
                <option value="water_bath_canning">Water-bath canning (high-acid foods)</option>
                <option value="pressure_canning">Pressure canning (low-acid foods)</option>
              </select>
            </label>
          </div>
          <h3 className="text-sm font-medium text-slate-300 mb-3">What are you canning?</h3>
          {renderFoodCards()}
          <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3">
            <p className="text-sm text-amber-200"><strong>Recipe not in the table?</strong> Use the rule of thumb for jam, jelly, fruit preserves, or vinegar pickles (sea-level time ≤ 20 min).</p>
            <button type="button" onClick={() => { setStep('jar-altitude'); setMethod('water_bath_canning'); }} className="mt-2 inline-flex items-center gap-1.5 px-3 py-2 min-h-11 rounded-lg bg-amber-500/20 text-amber-200 hover:bg-amber-500/30 text-xs font-medium">
              Use rule of thumb instead
            </button>
          </div>
        </>
      )}

      {step === 'jar-altitude' && !ruleOfThumbResult && renderJarAltitude()}
      {step === 'jar-altitude' && ruleOfThumbResult && renderRuleOfThumb()}
      {step === 'result' && renderResult()}
    </section>
  );
}