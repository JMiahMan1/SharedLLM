import { useState, useEffect, useRef } from 'react';
import { ChefHat, ArrowLeft, Copy, AlertTriangle, CheckCircle, Timer, RotateCw } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import { usePreservationAltitude } from './usePreservationStorage';
import type { CanningAltitudeAdjustedResult, CanningRuleOfThumbResult, CanningChecklistResult, ChecklistStepResult } from '../../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass = 'w-full px-3 py-2 min-h-14 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm';
const labelClass = 'flex flex-col gap-1 text-[10px] text-slate-400';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-14 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

type Step = 'food' | 'jar-altitude';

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

/** Turn an internal key into friendly words when a food is not in the list. */
function prettyFood(key: string): string {
  return key.split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
}

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
}

export function CanningTool({ onBack }: { onBack: () => void }) {
  const { canningAltitudeAdjusted, canningRuleOfThumb, canningAcidification, canningChecklist, executeDebounced } = usePreservationApi();
  const [storedAltitude, setStoredAltitude] = usePreservationAltitude();

  const [step, setStep] = useState<Step>('food');
  const [mode, setMode] = useState<'table' | 'rule_of_thumb'>('table');
  const [method, setMethod] = useState<'water_bath_canning' | 'pressure_canning'>('water_bath_canning');
  const [food, setFood] = useState<string>(WATER_BATH_FOODS[0].key);
  const [jarSize, setJarSize] = useState<'pint' | 'quart'>('pint');
  // If the user hasn't set an altitude yet, start at 0 and show a prompt.
  // The hook stores/retrieves from localStorage; we remember the user's entry
  // so the next visit doesn't ask again.
  const [altitude, setAltitude] = useState(storedAltitude === 0 ? 0 : storedAltitude);
  const [gaugeType, setGaugeType] = useState<'dial' | 'weighted'>('dial');
  const [ruleOfThumbKind, setRuleOfThumbKind] = useState('jam');
  const [ruleOfThumbSeaLevelTime, setRuleOfThumbSeaLevelTime] = useState(10);

  const [altitudeResult, setAltitudeResult] = useState<CanningAltitudeAdjustedResult | null>(null);
  const [altitudeResultKey, setAltitudeResultKey] = useState<string | null>(null);
  const [ruleOfThumbResult, setRuleOfThumbResult] = useState<CanningRuleOfThumbResult | null>(null);
  const [ruleOfThumbResultKey, setRuleOfThumbResultKey] = useState<string | null>(null);
  const [checklistResult, setChecklistResult] = useState<CanningChecklistResult | null>(null);
  const [checklistForKey, setChecklistForKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  // Persist altitude to storage when changed by user
  useEffect(() => {
    if (altitude !== storedAltitude) {
      setStoredAltitude(altitude);
    }
  }, [altitude, storedAltitude, setStoredAltitude]);

  const clearResults = () => {
    setAltitudeResultKey(null);
    setRuleOfThumbResultKey(null);
    setChecklistForKey(null);
    setError(null);
  };

  // Reset food and clear results when method changes
  const handleMethodChange = (newMethod: 'water_bath_canning' | 'pressure_canning') => {
    setMethod(newMethod);
    const foods = newMethod === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;
    setFood(foods[0]?.key || '');
    setStep('food');
    setMode('table');
    clearResults();
  };

  const filteredFoods = method === 'water_bath_canning' ? WATER_BATH_FOODS : PRESSURE_FOODS;

  const handleFoodSelect = (newFood: string) => {
    setFood(newFood);
    setMode('table');
    setStep('jar-altitude');
    clearResults();
  };

  const handleUseRuleOfThumb = () => {
    setMode('rule_of_thumb');
    setMethod('water_bath_canning');
    setStep('jar-altitude');
    clearResults();
  };

  const handleBackToFood = () => {
    setStep('food');
    clearResults();
  };

  const tableKey = `${mode}|${food}|${method}|${jarSize}|${altitude}|${gaugeType}`;
  const ruleKey = `${mode}|${ruleOfThumbKind}|${ruleOfThumbSeaLevelTime}|${altitude}`;

  // Debounced altitude-adjusted calculation (table mode)
  useEffect(() => {
    if (step !== 'jar-altitude' || mode !== 'table' || !food) return;
    const seq = ++requestSeq.current;
    const key = `${mode}|${food}|${method}|${jarSize}|${altitude}|${gaugeType}`;
    executeDebounced(canningAltitudeAdjusted, {
      food,
      method,
      jar_size: jarSize,
      altitude_ft: altitude,
      gauge_type: method === 'pressure_canning' ? gaugeType : undefined,
    }).then((data) => {
      if (seq !== requestSeq.current) return;
      if (data) {
        setAltitudeResult(data);
        setAltitudeResultKey(key);
        setError(null);
        if (data.acidification_needed) {
          executeDebounced(canningAcidification, { food, jar_size: jarSize, batch_jars: 1 });
        }
      }
    });
  }, [step, mode, food, method, jarSize, altitude, gaugeType, executeDebounced, canningAltitudeAdjusted, canningAcidification]);

  // Debounced rule of thumb calculation (rule-of-thumb mode only)
  useEffect(() => {
    if (step !== 'jar-altitude' || mode !== 'rule_of_thumb' || !ruleOfThumbKind) return;
    const seq = ++requestSeq.current;
    const key = `${mode}|${ruleOfThumbKind}|${ruleOfThumbSeaLevelTime}|${altitude}`;
    executeDebounced(canningRuleOfThumb, {
      kind: ruleOfThumbKind,
      sea_level_time_min: ruleOfThumbSeaLevelTime,
      altitude_ft: altitude,
    }).then((data) => {
      if (seq !== requestSeq.current) return;
      if (data) {
        setRuleOfThumbResult(data);
        setRuleOfThumbResultKey(key);
        setError(null);
      }
    });
  }, [step, mode, ruleOfThumbKind, ruleOfThumbSeaLevelTime, altitude, executeDebounced, canningRuleOfThumb]);

  const handleStartChecklist = () => {
    const current = (mode === 'table' && altitudeResultKey === tableKey) ? altitudeResult : null;
    if (!current) return;
    const seq = ++requestSeq.current;
    const key = tableKey;
    executeDebounced(canningChecklist, {
      method: current.method,
      food: current.food,
      jar_size: current.jar_size,
      altitude_ft: current.altitude_ft,
      gauge_type: current.gauge_type as 'dial' | 'weighted' | undefined,
    }).then((data) => {
      if (seq !== requestSeq.current) return;
      if (data) {
        setChecklistResult(data);
        setChecklistForKey(key);
      }
    });
  };

  const renderFoodCards = () => (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3" role="listbox" aria-label="Choose a food">
      {filteredFoods.map((f) => (
        <button
          key={f.key}
          type="button"
          role="option"
          aria-selected={food === f.key && mode === 'table'}
          onClick={() => handleFoodSelect(f.key)}
          className={`relative p-3 rounded-xl border-2 text-left transition-all min-h-[100px] ${
            food === f.key && mode === 'table'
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
      </div>
    </div>
  );

  const renderRuleOfThumbForm = () => (
    <div className="space-y-4">
      <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
        <div className="flex items-start gap-2 mb-3">
          <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
          <div className="text-sm text-amber-200">
            <strong>Use this only when your recipe is not listed here.</strong>
            For jam, jelly, fruit preserves, or vinegar pickles with a sea-level time of 20 minutes or less.
            This gives an estimate, not a tested time.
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
            Sea-level time (minutes, up to 20)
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
      </div>
    </div>
  );

  const displayAltitudeResult = (mode === 'table' && altitudeResultKey === tableKey) ? altitudeResult : null;
  const displayRuleOfThumbResult = (mode === 'rule_of_thumb' && ruleOfThumbResultKey === ruleKey) ? ruleOfThumbResult : null;
  const displayChecklist = (checklistForKey === tableKey) ? checklistResult : null;

  const renderResult = () => {
    const isRuleOfThumb = mode === 'rule_of_thumb';
    const result = isRuleOfThumb ? displayRuleOfThumbResult : displayAltitudeResult;
    if (!result) return null;

    const foodInfo = CANNING_FOODS.find(f => f.key === result.food);
    const kindInfo = RULE_OF_THUMB_KINDS.find(k => k.key === result.food);
    const foodLabel = foodInfo?.label ?? kindInfo?.label ?? prettyFood(result.food);
    const headspace = result.headspace_inches ?? foodInfo?.headspace ?? 0.5;

    return (
      <div className="space-y-4 mt-4" role="region" aria-live="polite" aria-label="Canning result">
        {/* Hero answer */}
        <div className="rounded-xl border-2 border-purple-500/50 bg-purple-500/10 p-6 text-center">
          <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">
            {isRuleOfThumb ? 'Estimated processing time' : 'Processing time'}
          </div>
          <div className="text-4xl sm:text-5xl font-bold text-white">
            {result.adjusted_processing_min} minutes
          </div>
          <div className="text-sm text-slate-300 mt-2">
            {foodLabel}  -  {result.jar_size || 'jar size not specified'}  -  {result.altitude_ft} ft
            {!isRuleOfThumb && displayAltitudeResult?.pressure_psi && <span>  -  {displayAltitudeResult?.pressure_psi} psi ({displayAltitudeResult?.gauge_type} gauge)</span>}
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
            <li>Fill jars, leaving {headspace} inch headspace.</li>
            {!isRuleOfThumb && displayAltitudeResult?.acidification_needed && (
              <li>Add acid: {displayAltitudeResult?.acid_type ?? ''} -- {displayAltitudeResult?.acid_amount ?? ''}.</li>
            )}
            <li>Wipe rims, apply lids and bands (finger-tight).</li>
            <li>
              Process in {methodLabel(result.method)} at {result.altitude_ft} ft altitude
              {!isRuleOfThumb && displayAltitudeResult?.pressure_psi ? ` at ${displayAltitudeResult?.pressure_psi} psi` : ''} for {result.adjusted_processing_min} minutes.
            </li>
            <li>Remove jars, cool undisturbed 12-24 hours. Check seals: press center of lid -- should not flex.</li>
          </ol>
        </div>

        {/* Safety notes */}
        {isRuleOfThumb && (
          <div className="rounded-xl border-2 border-amber-500/50 bg-amber-500/10 p-4">
            <div className="flex items-start gap-2">
              <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="text-sm text-amber-200">
                <strong>Estimate only, not a published time.</strong> This is for a recipe not listed here.
                Use a tested recipe when possible. Follow your recipe for jar size and headspace.
              </div>
            </div>
          </div>
        )}

        {!isRuleOfThumb && displayAltitudeResult?.acidification_needed && (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
            <div className="flex items-start gap-2">
              <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="text-sm text-amber-200">
                <strong>Acidification required:</strong> {displayAltitudeResult?.acid_type ?? ''} -- {displayAltitudeResult?.acid_amount ?? ''}.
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
              `${methodLabel(result.method)} ${foodLabel}, ${result.jar_size || ''}, ${result.altitude_ft} ft: ${result.adjusted_processing_min} min${!isRuleOfThumb && displayAltitudeResult?.acidification_needed ? ` | Acid: ${displayAltitudeResult?.acid_amount ?? ''}` : ''}`
            )}
            className={`${buttonClass} flex-1 min-w-[140px]`}
          >
            <Copy size={12} className="mr-1" /> Copy details
          </button>
          {!isRuleOfThumb && !displayChecklist && (
            <button
              type="button"
              onClick={handleStartChecklist}
              className={`${buttonClass} flex-1 min-w-[140px] !bg-purple-600 !text-white`}
            >
              <CheckCircle size={12} className="mr-1" /> Start the checklist
            </button>
          )}
        </div>

        {/* Checklist */}
        {displayChecklist && (
          <div className="rounded-xl border border-purple-500/30 bg-purple-500/10 p-4" role="region" aria-live="polite" aria-label="Canning checklist">
            <h4 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
              <CheckCircle size={14} className="text-purple-300" /> Step-by-step checklist
            </h4>
            <ol className="space-y-3">
              {displayChecklist.steps.map((s: ChecklistStepResult) => (
                <li key={s.step_number} className="flex items-start gap-3 p-3 rounded-lg bg-white/5 border border-white/10">
                  <span className="flex-shrink-0 w-8 h-8 rounded-full bg-purple-600 text-white text-xs font-bold flex items-center justify-center">
                    {s.step_number}
                  </span>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm text-slate-200">{s.instruction}</p>
                    <div className="mt-1 flex items-center gap-2 text-xs">
                      {s.timer_minutes && (
                        <>
                          <Timer size={12} className="text-slate-400" />
                          <span className="text-slate-300">Timer: {s.timer_minutes} min</span>
                        </>
                      )}
                      {s.reminder_24h && (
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
            {displayChecklist.seal_check_date && (
              <div className="mt-3 text-xs text-slate-400">
                Seal check due: <span className="text-white">{new Date(displayChecklist.seal_check_date).toLocaleString()}</span>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <section className={cardClass} aria-labelledby="canning-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="canning-heading" tabIndex={-1} className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <ChefHat size={20} /> Canning
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        Based on published canning tables. Low-acid foods need pressure canning.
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
                <option value="water_bath_canning">Water-bath canning</option>
                <option value="pressure_canning">Pressure canning</option>
              </select>
            </label>
          </div>
          <h3 className="text-sm font-medium text-slate-300 mb-3">What are you canning?</h3>
          {renderFoodCards()}
          <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3">
            <p className="text-sm text-amber-200"><strong>Recipe not listed here?</strong> Use an estimate for jam, jelly, fruit preserves, or vinegar pickles (sea-level time 20 minutes or less).</p>
            <button type="button" onClick={handleUseRuleOfThumb} className={`${buttonClass} mt-2 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30`}>
              Use estimate instead
            </button>
          </div>
        </>
      )}

      {step === 'jar-altitude' && mode === 'table' && (
        <>
          <p className="text-sm text-slate-300 mb-3">
            <span className="text-slate-400">Food:</span> <span className="font-medium text-white">{CANNING_FOODS.find(f => f.key === food)?.label ?? prettyFood(food)}</span>
          </p>
          {renderJarAltitude()}
          {renderResult()}
        </>
      )}

      {step === 'jar-altitude' && mode === 'rule_of_thumb' && (
        <>
          {renderRuleOfThumbForm()}
          {renderResult()}
        </>
      )}
    </section>
  );
}
