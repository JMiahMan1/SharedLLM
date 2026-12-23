import { useState, useRef, useEffect } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'react-hot-toast';
import {
  ChefHat, Droplets, FlaskConical, Leaf, Flame,
  Sun, Waves, HelpCircle,
  Copy, RotateCw, Timer, Bell, ShoppingCart,
} from 'lucide-react';
import { api } from '../../services/api';
import type {
  CanningAltitudeAdjustedIn, CanningAltitudeAdjustedResult,
  CanningRuleOfThumbIn, CanningRuleOfThumbResult,
  CanningAcidificationIn, CanningAcidificationResult,
  CanningChecklistIn, CanningChecklistResult, ChecklistStepResult,
  TinctureRatioIn, TinctureRatioResult,
  OxymelRatioIn, OxymelRatioResult,
  GlyceriteRatioIn, GlyceriteRatioResult,
  InfusedOilRatioIn, InfusedOilRatioResult,
  SalveRatioIn, SalveRatioResult,
  MacerationCountdownIn, MacerationCountdownResult,
  BrineCalculatorIn, BrineCalculatorResult,
  DehydrationGuideIn, DehydrationGuideResult,
} from '../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass =
  'w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm pointer-coarse:min-h-11';
const labelClass = 'flex flex-col gap-1 text-[10px] text-slate-400';
const buttonClass =
  'inline-flex items-center justify-center gap-1.5 px-3 py-1.5 min-h-11 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

type ApiError = { response?: { data?: { detail?: string } } };

function methodName(method: string) {
  return method.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
  toast.success('Copied to clipboard');
}

/** Make source URLs clickable (open in new tab with noopener noreferrer). */
function renderSource(source: string) {
  const urlMatch = source.match(/(https?:\/\/[^\s]+)/);
  if (!urlMatch) return <span className="text-slate-400">{source}</span>;
  const url = urlMatch[1];
  const beforeUrl = source.substring(0, source.indexOf(url));
  const afterUrl = source.substring(source.indexOf(url) + url.length);
  return (
    <span className="text-slate-400">
      {beforeUrl}
      <a href={url} target="_blank" rel="noopener noreferrer" className="text-sky-300 hover:underline">{url}</a>
      {afterUrl}
    </span>
  );
}

/* ------------------------------ Canning Altitude Adjusted ------------------------------ */

function CanningAltitudeAdjusted() {
  const [food, setFood] = useState('tomato_crushed');
  const [method, setMethod] = useState<'water_bath_canning' | 'pressure_canning'>('water_bath_canning');
  const [jarSize, setJarSize] = useState<'pint' | 'quart'>('pint');
  const [altitude, setAltitude] = useState(0);
  const [gaugeType, setGaugeType] = useState<'dial' | 'weighted'>('dial');
  const [result, setResult] = useState<CanningAltitudeAdjustedResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const foods = [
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

  const filteredFoods = foods.filter(f => f.method === method);

  // Reset food when method changes
  const handleMethodChange = (newMethod: 'water_bath_canning' | 'pressure_canning') => {
    setMethod(newMethod);
    const newFiltered = foods.filter(f => f.method === newMethod);
    if (newFiltered.length > 0) {
      setFood(newFiltered[0].key);
    }
  };

  const mutate = useMutation({
    mutationFn: (body: CanningAltitudeAdjustedIn) => api.gardenCanningAltitudeAdjusted(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const selectedFood = filteredFoods.find(f => f.key === food);
    if (!selectedFood) return;
    if (method === 'pressure_canning' && !['green_beans','carrots','corn_whole_kernel','potatoes','meat_poultry_strips_cubes','broth_stock','chicken_turkey_stock'].includes(food)) {
      setError('No USDA pressure-canning tabulated time for this food. Pressure canning is for low-acid foods only.');
      return;
    }
    mutate.mutate({
      food,
      method,
      jar_size: jarSize,
      altitude_ft: altitude,
      gauge_type: method === 'pressure_canning' ? gaugeType : undefined,
    });
  };

  return (
    <section className={cardClass} aria-labelledby="canning-altitude-heading">
      <h3 id="canning-altitude-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <ChefHat size={16} /> Canning — Altitude-Adjusted Processing Time
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        USDA/NCHFP tabulated values only. No interpolation. Low-acid foods rejected for water-bath.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <label className={labelClass} htmlFor="canning-food">
            Food
            <select id="canning-food" className={selectClass} value={food} onChange={(e) => setFood(e.target.value)}>
              {filteredFoods.map((f) => (
                <option key={f.key} value={f.key}>{f.label}</option>
              ))}
            </select>
          </label>
          <label className={labelClass} htmlFor="canning-method">
            Method
            <select id="canning-method" className={selectClass} value={method} onChange={(e) => handleMethodChange(e.target.value as 'water_bath_canning' | 'pressure_canning')}>
              <option value="water_bath_canning">Water-bath canning</option>
              <option value="pressure_canning">Pressure canning</option>
            </select>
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
          <label className={labelClass} htmlFor="canning-jar">
            Jar size
            <select id="canning-jar" className={selectClass} value={jarSize} onChange={(e) => setJarSize(e.target.value as 'pint' | 'quart')}>
              <option value="pint">Pint</option>
              <option value="quart">Quart</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="canning-altitude">
            Altitude (ft)
            <input id="canning-altitude" type="number" min="0" max="10000" step="100" className={inputClass} value={altitude} onChange={(e) => setAltitude(Number(e.target.value))} />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-purple-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 space-y-2">
          <div className="rounded-lg border border-purple-500/30 bg-purple-500/10 p-3">
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <span className="font-semibold text-white">{methodName(result.method)} — {filteredFoods.find(f => f.key === result.food)?.label || result.food}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-purple-500/20 text-purple-300">{result.jar_size}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{result.altitude_ft} ft</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300">{result.altitude_band || 'N/A'}</span>
            </div>
            <div className="text-lg font-bold text-white">
              Processing time: <span className="text-purple-300">{result.adjusted_processing_min} minutes</span>
            </div>
            <div className="text-xs text-slate-400 mt-1">
              Headspace: {result.headspace_inches} in
              {result.pressure_psi != null && <span> | Pressure: {result.pressure_psi} psi ({result.gauge_type} gauge)</span>}
            </div>
            <div className="text-xs text-slate-400 mt-1">
              Base time from table: {result.base_processing_min} min | {result.source}
            </div>
            {result.rule_of_thumb && (
              <div className="mt-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2 text-xs text-amber-200">
                <strong>{result.rule_of_thumb_note}</strong>
              </div>
            )}
            {result.acidification_needed && (
              <div className="mt-2 text-sm text-amber-200">
                <strong>Acidification required:</strong> {result.acid_type} — {result.acid_amount}
              </div>
            )}
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" onClick={() => copyToClipboard(`${methodName(result.method)} ${filteredFoods.find(f => f.key === result.food)?.label || result.food}, ${jarSize}, ${result.altitude_ft} ft: ${result.adjusted_processing_min} min${result.acidification_needed ? ` | Acid: ${result.acid_amount}` : ''}`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
                <Copy size={12} className="inline" /> Copy
              </button>
              <button type="button" onClick={() => copyToClipboard(result.acid_amount)} disabled={!result.acidification_needed} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10 disabled:opacity-50">
                <Copy size={12} className="inline" /> Copy Acid Amount
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Rule of Thumb ------------------------------ */

function RuleOfThumb() {
  const [kind, setKind] = useState('jam');
  const [seaLevelTime, setSeaLevelTime] = useState(10);
  const [altitude, setAltitude] = useState(0);
  const [result, setResult] = useState<CanningRuleOfThumbResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: CanningRuleOfThumbIn) => api.gardenCanningRuleOfThumb(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ kind, sea_level_time_min: seaLevelTime, altitude_ft: altitude });
  };

  return (
    <section className={cardClass} aria-labelledby="rule-of-thumb-heading">
      <h3 id="rule-of-thumb-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <HelpCircle size={16} /> Rule of Thumb (high-acid-kind BW recipe NOT in the table)
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Use only for high-acid-kind BW recipes NOT in the published tables (jam, jelly, fruit preserve, vinegar pickles).
        Sea-level time must be ≤ 20 min: add 1 min per 1000 ft above 1000, rounded up to the next whole 1000 ft.
        Result is labelled &quot;Rule of thumb, not a published time&quot;. Tomatoes and low-acid foods are refused.
        Jar size and headspace: follow your recipe.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className={labelClass} htmlFor="rot-kind">
            Recipe kind
            <input id="rot-kind" className={inputClass} value={kind} onChange={(e) => setKind(e.target.value)} placeholder="jam, jelly, fruit preserve, vinegar pickles" />
          </label>
          <label className={labelClass} htmlFor="rot-time">
            Sea-level time (min)
            <input id="rot-time" type="number" min="0" max="20" step="1" className={inputClass} value={seaLevelTime} onChange={(e) => setSeaLevelTime(Number(e.target.value))} />
          </label>
          <label className={labelClass} htmlFor="rot-altitude">
            Altitude (ft)
            <input id="rot-altitude" type="number" min="0" step="100" className={inputClass} value={altitude} onChange={(e) => setAltitude(Number(e.target.value))} />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-purple-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4">
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3">
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <span className="font-semibold text-white">{result.food}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{result.altitude_ft} ft</span>
            </div>
            <div className="text-lg font-bold text-white">
              Adjusted time: <span className="text-amber-300">{result.adjusted_processing_min} minutes</span>
            </div>
            <div className="text-xs text-slate-400 mt-1">
              Sea-level time: {result.base_processing_min} min | Source: {result.source}
            </div>
            <div className="mt-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2 text-xs text-amber-200">
              <strong>{result.rule_of_thumb_note}</strong>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Batch Acidification ------------------------------ */

function BatchAcidification() {
  const [food, setFood] = useState('tomato_crushed');
  const [jarSize, setJarSize] = useState<'pint' | 'quart'>('pint');
  const [batchJars, setBatchJars] = useState(12);
  const [result, setResult] = useState<CanningAcidificationResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const acidFoods = [
    { key: 'tomato_crushed', label: 'Tomato, crushed' },
    { key: 'tomato_whole_halved_packed_in_water', label: 'Tomato, whole/halved in water' },
    { key: 'tomato_sauce', label: 'Tomato sauce' },
    { key: 'figs', label: 'Figs' },
  ];

  const mutate = useMutation({
    mutationFn: (body: CanningAcidificationIn) => api.gardenCanningAcidification(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({
      food,
      jar_size: jarSize,
      batch_jars: batchJars,
    });
  };

  return (
    <section className={cardClass} aria-labelledby="batch-acid-heading">
      <h3 id="batch-acid-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Droplets size={16} /> Batch Acidification Calculator
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        USDA tabulated amounts per jar. Tomatoes &amp; figs require acid for water-bath canning.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className={labelClass} htmlFor="acid-food">
            Food
            <select id="acid-food" className={selectClass} value={food} onChange={(e) => setFood(e.target.value)}>
              {acidFoods.map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
            </select>
          </label>
          <label className={labelClass} htmlFor="acid-jar">
            Jar size
            <select id="acid-jar" className={selectClass} value={jarSize} onChange={(e) => setJarSize(e.target.value as 'pint' | 'quart')}>
              <option value="pint">Pint</option>
              <option value="quart">Quart</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="acid-batch">
            Number of jars
            <input id="acid-batch" type="number" min="1" max="100" step="1" className={inputClass} value={batchJars} onChange={(e) => setBatchJars(Number(e.target.value))} />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-purple-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4">
          <div className="rounded-lg border border-purple-500/30 bg-purple-500/10 p-3">
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <span className="font-semibold text-white">{acidFoods.find(f => f.key === result.food)?.label || result.food}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-purple-500/20 text-purple-300">{result.jar_size}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{batchJars} jars</span>
            </div>
            <div className="text-lg font-bold text-white">
              Total acid needed: <span className="text-purple-300">{result.acid_amount}</span>
            </div>
            <div className="text-xs text-slate-400 mt-1">
              Per jar: {result.acid_type} | {result.source}
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" onClick={() => copyToClipboard(`${acidFoods.find(f => f.key === result.food)?.label || result.food}, ${batchJars} x ${jarSize}: ${result.acid_amount}`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
                <Copy size={12} className="inline" /> Copy
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Canning Checklist ------------------------------ */

function CanningChecklist() {
  const [method, setMethod] = useState<'water_bath_canning' | 'pressure_canning'>('water_bath_canning');
  const [food, setFood] = useState('tomato_crushed');
  const [jarSize, setJarSize] = useState<'pint' | 'quart'>('pint');
  const [altitude, setAltitude] = useState(0);
  const [gaugeType, setGaugeType] = useState<'dial' | 'weighted'>('dial');
  const [finishedAt, setFinishedAt] = useState('');
  const [result, setResult] = useState<CanningChecklistResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const foods = [
    { key: 'tomato_crushed', label: 'Tomato, crushed (hot)', method: 'water_bath_canning' as const },
    { key: 'tomato_whole_halved_packed_in_water', label: 'Tomato, whole/halved in water', method: 'water_bath_canning' as const },
    { key: 'tomato_sauce', label: 'Tomato sauce', method: 'water_bath_canning' as const },
    { key: 'apple_sauce', label: 'Applesauce', method: 'water_bath_canning' as const },
    { key: 'peaches_halved_sliced', label: 'Peaches, halved/sliced (hot)', method: 'water_bath_canning' as const },
    { key: 'peaches_raw_halved_sliced', label: 'Peaches, halved/sliced (raw)', method: 'water_bath_canning' as const },
    { key: 'pears_halved', label: 'Pears, halved', method: 'water_bath_canning' as const },
    { key: 'sliced_apples_hot', label: 'Apples, sliced (hot)', method: 'water_bath_canning' as const },
    { key: 'whole_berries_hot', label: 'Whole berries (hot)', method: 'water_bath_canning' as const },
    { key: 'whole_berries_raw', label: 'Whole berries (raw)', method: 'water_bath_canning' as const },
    { key: 'green_beans', label: 'Green beans', method: 'pressure_canning' as const },
    { key: 'carrots', label: 'Carrots', method: 'pressure_canning' as const },
    { key: 'corn_whole_kernel', label: 'Corn, whole kernel', method: 'pressure_canning' as const },
    { key: 'potatoes', label: 'Potatoes, white (hot)', method: 'pressure_canning' as const },
    { key: 'meat_poultry_strips_cubes', label: 'Meat/poultry strips or cubes', method: 'pressure_canning' as const },
    { key: 'broth_stock', label: 'Meat stock', method: 'pressure_canning' as const },
    { key: 'chicken_turkey_stock', label: 'Chicken/turkey stock', method: 'pressure_canning' as const },
  ];

  const filteredFoods = foods.filter(f => f.method === method);

  // Reset food when method changes
  const handleMethodChange = (newMethod: 'water_bath_canning' | 'pressure_canning') => {
    setMethod(newMethod);
    const newFiltered = foods.filter(f => f.method === newMethod);
    if (newFiltered.length > 0) {
      setFood(newFiltered[0].key);
    }
  };

  const mutate = useMutation({
    mutationFn: (body: CanningChecklistIn) => api.gardenCanningChecklist(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to build checklist');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({
      method,
      food,
      jar_size: jarSize,
      altitude_ft: altitude,
      processing_finished_at: finishedAt || null,
      gauge_type: method === 'pressure_canning' ? gaugeType : undefined,
    });
  };

  return (
    <section className={cardClass} aria-labelledby="canning-checklist-heading">
      <h3 id="canning-checklist-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Timer size={16} /> Canning Checklist with Timer Sync & 24h Seal Check
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Step-by-step guide with processing time from USDA tables. Step 8 sets a 24-hour seal-check reminder.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <label className={labelClass} htmlFor="checklist-method">
            Method
            <select id="checklist-method" className={selectClass} value={method} onChange={(e) => handleMethodChange(e.target.value as 'water_bath_canning' | 'pressure_canning')}>
              <option value="water_bath_canning">Water-bath canning</option>
              <option value="pressure_canning">Pressure canning</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="checklist-food">
            Food
            <select id="checklist-food" className={selectClass} value={food} onChange={(e) => setFood(e.target.value)}>
              {filteredFoods.map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
            </select>
          </label>
          {method === 'pressure_canning' && (
            <label className={labelClass} htmlFor="checklist-gauge">
              Pressure gauge
              <select id="checklist-gauge" className={selectClass} value={gaugeType} onChange={(e) => setGaugeType(e.target.value as 'dial' | 'weighted')}>
                <option value="dial">Dial gauge</option>
                <option value="weighted">Weighted gauge</option>
              </select>
            </label>
          )}
          <label className={labelClass} htmlFor="checklist-jar">
            Jar size
            <select id="checklist-jar" className={selectClass} value={jarSize} onChange={(e) => setJarSize(e.target.value as 'pint' | 'quart')}>
              <option value="pint">Pint</option>
              <option value="quart">Quart</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="checklist-altitude">
            Altitude (ft)
            <input id="checklist-altitude" type="number" min="0" max="10000" step="100" className={inputClass} value={altitude} onChange={(e) => setAltitude(Number(e.target.value))} />
          </label>
          <label className={labelClass} htmlFor="checklist-finished">
            Processing finished at (optional)
            <input id="checklist-finished" type="datetime-local" className={inputClass} value={finishedAt} onChange={(e) => setFinishedAt(e.target.value)} />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-purple-600 !text-white`}>
          {mutate.isPending ? 'Building...' : 'Build Checklist'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 space-y-2">
          <div className="rounded-lg border border-purple-500/30 bg-purple-500/10 p-3">
            <div className="flex flex-wrap items-center gap-2 mb-3">
              <span className="font-semibold text-white">{methodName(result.method)} — {filteredFoods.find(f => f.key === result.food)?.label || result.food}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-purple-500/20 text-purple-300">{result.jar_size}</span>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{result.altitude_ft} ft</span>
              {result.pressure_psi != null && <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{result.pressure_psi} psi</span>}
            </div>
            <div className="space-y-2">
              {result.steps.map((step: ChecklistStepResult) => (
                <div key={step.step_number} className="flex items-start gap-3 p-3 rounded-lg bg-white/5 border border-white/10">
                  <span className="flex-shrink-0 w-8 h-8 rounded-full bg-purple-600 text-white text-xs font-bold flex items-center justify-center">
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
                          <Bell size={12} className="text-amber-400" />
                          <span className="text-amber-300">24h seal-check reminder</span>
                        </>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
            {result.seal_check_date ? (
              <div className="mt-3 text-xs text-slate-400">
                Seal check due: <span className="text-white">{new Date(result.seal_check_date).toLocaleString()}</span>
              </div>
            ) : (
              <div className="mt-3 text-xs text-amber-300">
                Seal-check reminder: set it 24 h after the processing step is finished (pass the processing finished-at time).
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Herbal Preparations ------------------------------ */

function TinctureRatio() {
  const [herb, setHerb] = useState('echinacea');
  const [form, setForm] = useState<'dried' | 'fresh'>('dried');
  const [weight, setWeight] = useState(2);
  const [alcohol, setAlcohol] = useState('vodka');
  const [result, setResult] = useState<TinctureRatioResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: TinctureRatioIn) => api.gardenTinctureRatio(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ herb, herb_form: form, herb_weight_oz: weight, alcohol_type: alcohol });
  };

  return (
    <section className={cardClass} aria-labelledby="tincture-heading">
      <h3 id="tincture-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <FlaskConical size={16} /> Tincture Ratio (1:5 dried, 1:2 fresh)
      </h3>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
          <label className={labelClass} htmlFor="tincture-herb">
            Herb
            <input id="tincture-herb" className={inputClass} value={herb} onChange={(e) => setHerb(e.target.value)} placeholder="Echinacea" required />
          </label>
          <label className={labelClass} htmlFor="tincture-form">
            Form
            <select id="tincture-form" className={selectClass} value={form} onChange={(e) => setForm(e.target.value as 'dried' | 'fresh')}>
              <option value="dried">Dried</option>
              <option value="fresh">Fresh</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="tincture-weight">
            Herb weight (oz)
            <input id="tincture-weight" type="number" min="0" step="0.1" className={inputClass} value={weight} onChange={(e) => setWeight(Number(e.target.value))} required />
          </label>
          <label className={labelClass} htmlFor="tincture-alcohol">
            Alcohol
            <input id="tincture-alcohol" className={inputClass} value={alcohol} onChange={(e) => setAlcohol(e.target.value)} placeholder="Vodka" required />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span className="font-semibold text-white">{result.herb} ({result.herb_form})</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{result.ratio_label}</span>
          </div>
          <div className="text-lg font-bold text-white">
            Alcohol: <span className="text-emerald-300">{result.alcohol_volume_fl_oz} fl oz {result.alcohol_type}</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.herb} (${result.herb_form}) ${result.herb_weight_oz} oz : ${result.alcohol_volume_fl_oz} fl oz ${result.alcohol_type} [${result.ratio_label}]`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function OxymelRatio() {
  const [herb, setHerb] = useState('elderflower');
  const [honey, setHoney] = useState(8);
  const [result, setResult] = useState<OxymelRatioResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: OxymelRatioIn) => api.gardenOxymelRatio(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ herb, honey_fl_oz: honey });
  };

  return (
    <section className={cardClass} aria-labelledby="oxymel-heading">
      <h3 id="oxymel-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Droplets size={16} /> Oxymel Ratio (honey : vinegar = 1:1)
      </h3>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className={labelClass} htmlFor="oxymel-herb">
            Herb
            <input id="oxymel-herb" className={inputClass} value={herb} onChange={(e) => setHerb(e.target.value)} placeholder="Elderflower" required />
          </label>
          <label className={labelClass} htmlFor="oxymel-honey">
            Honey (fl oz)
            <input id="oxymel-honey" type="number" min="0" step="0.1" className={inputClass} value={honey} onChange={(e) => setHoney(Number(e.target.value))} required />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="text-lg font-bold text-white">
            Honey: <span className="text-emerald-300">{result.honey_fl_oz} fl oz</span> | Vinegar: <span className="text-emerald-300">{result.vinegar_fl_oz} fl oz</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.herb}: ${result.honey_fl_oz} fl oz honey + ${result.vinegar_fl_oz} fl oz vinegar (1:1)`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function GlyceriteRatio() {
  const [herb, setHerb] = useState('chamomile');
  const [form, setForm] = useState<'dried' | 'fresh'>('dried');
  const [weight, setWeight] = useState(2);
  const [result, setResult] = useState<GlyceriteRatioResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: GlyceriteRatioIn) => api.gardenGlyceriteRatio(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ herb, herb_form: form, herb_weight_oz: weight });
  };

  return (
    <section className={cardClass} aria-labelledby="glycerite-heading">
      <h3 id="glycerite-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Leaf size={16} /> Glycerite Ratio
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Dried: 1 oz herb to 5 fl oz liquid (75% glycerin / 25% water). Fresh: 1 oz herb to 2 fl oz liquid (100% glycerin). Never under 60% glycerin.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className={labelClass} htmlFor="glycerite-herb">
            Herb
            <input id="glycerite-herb" className={inputClass} value={herb} onChange={(e) => setHerb(e.target.value)} placeholder="Chamomile" required />
          </label>
          <label className={labelClass} htmlFor="glycerite-form">
            Form
            <select id="glycerite-form" className={selectClass} value={form} onChange={(e) => setForm(e.target.value as 'dried' | 'fresh')}>
              <option value="dried">Dried</option>
              <option value="fresh">Fresh</option>
            </select>
          </label>
          <label className={labelClass} htmlFor="glycerite-weight">
            Herb weight (oz)
            <input id="glycerite-weight" type="number" min="0" step="0.1" className={inputClass} value={weight} onChange={(e) => setWeight(Number(e.target.value))} required />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span className="font-semibold text-white">{result.herb} ({result.herb_form})</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{result.glycerin_pct.toFixed(0)}% glycerin</span>
          </div>
          <div className="text-lg font-bold text-white">
            Glycerin: <span className="text-emerald-300">{result.glycerin_fl_oz} fl oz</span> | Water: <span className="text-emerald-300">{result.water_fl_oz} fl oz</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.herb} (${result.herb_form}): ${result.herb_weight_oz} oz herb : ${result.glycerin_fl_oz} fl oz glycerin : ${result.water_fl_oz} fl oz water (${result.glycerin_pct.toFixed(0)}% glycerin)`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function InfusedOilRatio() {
  const [herb, setHerb] = useState('rosemary');
  const [weight, setWeight] = useState(2);
  const [result, setResult] = useState<InfusedOilRatioResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: InfusedOilRatioIn) => api.gardenInfusedOilRatio(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ herb, herb_form: 'dried', herb_weight_oz: weight });
  };

  return (
    <section className={cardClass} aria-labelledby="infused-oil-heading">
      <h3 id="infused-oil-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Sun size={16} /> Infused Oil Ratio
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Dried herb only: 1 oz herb to 5 fl oz oil. For skin use such as salves. Not for eating or canning (botulism risk with fresh herbs).
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className={labelClass} htmlFor="infused-herb">
            Herb
            <input id="infused-herb" className={inputClass} value={herb} onChange={(e) => setHerb(e.target.value)} placeholder="Rosemary" required />
          </label>
          <label className={labelClass} htmlFor="infused-weight">
            Herb weight (oz)
            <input id="infused-weight" type="number" min="0" step="0.1" className={inputClass} value={weight} onChange={(e) => setWeight(Number(e.target.value))} required />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span className="font-semibold text-white">{result.herb} (dried)</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300">{result.note}</span>
          </div>
          <div className="text-lg font-bold text-white">
            Oil: <span className="text-emerald-300">{result.oil_fl_oz} fl oz</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.herb} (dried): ${result.herb_weight_oz} oz herb + ${result.oil_fl_oz} fl oz oil (${result.note})`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function SalveRatio() {
  const [oil, setOil] = useState(8);
  const [result, setResult] = useState<SalveRatioResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: SalveRatioIn) => api.gardenSalveRatio(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ oil_fl_oz: oil });
  };

  return (
    <section className={cardClass} aria-labelledby="salve-heading">
      <h3 id="salve-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Flame size={16} /> Salve Ratio (oil : beeswax = 4:1, +5% essential oils)
      </h3>
      <form onSubmit={handleSubmit} className="space-y-3">
        <label className={labelClass} htmlFor="salve-oil">
          Infused oil (fl oz)
          <input id="salve-oil" type="number" min="0" step="0.1" className={inputClass} value={oil} onChange={(e) => setOil(Number(e.target.value))} required />
        </label>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="text-lg font-bold text-white">
            Beeswax: <span className="text-emerald-300">{result.beeswax_oz} oz</span> | Essential oils: <span className="text-emerald-300">{result.essential_oils_fl_oz} fl oz</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.oil_fl_oz} fl oz oil : ${result.beeswax_oz} oz beeswax : ${result.essential_oils_fl_oz} fl oz essential oils (4:1 + 5%)`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Maceration Countdown ------------------------------ */

function MacerationCountdown() {
  const [startDate, setStartDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [days, setDays] = useState(14);
  const [result, setResult] = useState<MacerationCountdownResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: MacerationCountdownIn) => api.gardenMacerationCountdown(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ start_date: startDate, days });
  };

  return (
    <section className={cardClass} aria-labelledby="maceration-heading">
      <h3 id="maceration-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <RotateCw size={16} /> Maceration Countdown (daily shake, strain date)
      </h3>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className={labelClass} htmlFor="maceration-start">
            Start date
            <input id="maceration-start" type="date" className={inputClass} value={startDate} onChange={(e) => setStartDate(e.target.value)} required />
          </label>
          <label className={labelClass} htmlFor="maceration-days">
            Days
            <input id="maceration-days" type="number" min="1" max="90" step="1" className={inputClass} value={days} onChange={(e) => setDays(Number(e.target.value))} required />
          </label>
        </div>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-sm">
            <div><span className="text-slate-400">Start:</span> <span className="text-white ml-1">{result.start_date}</span></div>
            <div><span className="text-slate-400">End:</span> <span className="text-white ml-1">{result.end_date}</span></div>
            <div><span className="text-slate-400">Strain:</span> <span className="text-white ml-1">{result.strain_date}</span></div>
          </div>
          <div className="mt-3">
            <p className="text-xs text-slate-400">Shake reminders:</p>
            <div className="flex flex-wrap gap-1 mt-1">
              {result.shake_reminders.map((d, i) => (
                <span key={i} className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">Day {i + 1}: {d}</span>
              ))}
            </div>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`Maceration: ${result.start_date} to ${result.end_date} (${result.days} days). Shake on: ${result.shake_reminders.join(', ')}. Strain: ${result.strain_date}`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Brine Calculator ------------------------------ */

function BrineCalculator() {
  const [vegetable, setVegetable] = useState('cabbage');
  const [vegWeight, setVegWeight] = useState(2270); // 5 lb cabbage for sauerkraut
  const [strength, setStrength] = useState<'sauerkraut' | 'dill_pickles'>('sauerkraut');
  const [result, setResult] = useState<BrineCalculatorResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const mutate = useMutation({
    mutationFn: (body: BrineCalculatorIn) => api.gardenBrineCalculator(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({
      vegetable,
      water_weight_g: 0, // Not used; kept for API compat
      brine_strength: strength,
      vegetable_weight_g: vegWeight,
    });
  };

  // Helper to format kitchen measure (cups or tbsp) with fraction display
  const formatKitchenMeasure = (value: number | null, unit: 'cup' | 'tbsp'): string => {
    if (value == null || value <= 0) return '';
    const fractions: Record<string, string> = {
      '0.125': '1/8', '0.25': '1/4', '0.333': '1/3', '0.375': '3/8',
      '0.5': '1/2', '0.625': '5/8', '0.667': '2/3', '0.75': '3/4', '0.875': '7/8',
    };
    const whole = Math.floor(value);
    const remainder = value - whole;
    const fracKey = Object.keys(fractions).find(k => Math.abs(parseFloat(k) - remainder) < 0.02);
    const fracStr = fracKey ? fractions[fracKey] : remainder.toFixed(3).replace(/^0/, '');
    if (whole > 0 && fracStr) return `${whole} ${fracStr} ${unit}${value > 1 ? 's' : ''}`;
    if (whole > 0) return `${whole} ${unit}${value > 1 ? 's' : ''}`;
    return `${fracStr} ${unit}`;
  };

  // Helper to make source URLs clickable
  const renderSource = (source: string) => {
    const urlMatch = source.match(/(https?:\/\/[^\s]+)/);
    if (!urlMatch) return <span className="text-slate-400">{source}</span>;
    const url = urlMatch[1];
    const beforeUrl = source.substring(0, source.indexOf(url));
    const afterUrl = source.substring(source.indexOf(url) + url.length);
    return (
      <span className="text-slate-400">
        {beforeUrl}
        <a href={url} target="_blank" rel="noopener noreferrer" className="text-sky-300 hover:underline">{url}</a>
        {afterUrl}
      </span>
    );
  };

  return (
    <section className={cardClass} aria-labelledby="brine-heading">
      <h3 id="brine-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Waves size={16} /> Lacto-Fermentation Brine Calculator
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Sauerkraut: 2.25–2.5% of CABBAGE weight (NCHFP: 3 tbsp canning salt per 5 lb). Dill pickles: per 4 lb cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water (NCHFP). Use canning or pickling salt.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label className={labelClass} htmlFor="brine-veg">
            Vegetable
            <input id="brine-veg" className={inputClass} value={vegetable} onChange={(e) => setVegetable(e.target.value)} placeholder="Cabbage" required />
          </label>
          <label className={labelClass} htmlFor="brine-strength">
            Method
            <select id="brine-strength" className={selectClass} value={strength} onChange={(e) => setStrength(e.target.value as 'sauerkraut' | 'dill_pickles')}>
              <option value="sauerkraut">Sauerkraut (cabbage weight)</option>
              <option value="dill_pickles">Dill pickles (cucumber weight)</option>
            </select>
          </label>
        </div>
        <label className={labelClass} htmlFor="brine-veg-weight">
          {strength === 'sauerkraut' ? 'Cabbage weight (g)' : 'Cucumber weight (g)'}
          <input id="brine-veg-weight" type="number" min="0" step="1" className={inputClass} value={vegWeight} onChange={(e) => setVegWeight(Number(e.target.value))} required />
        </label>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Calculating...' : 'Calculate'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span className="font-semibold text-white">{result.vegetable}</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{result.brine_strength}</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-sky-500/20 text-sky-300">{result.method === 'cabbage_weight' ? 'Cabbage weight' : 'Dill pickle recipe'}</span>
          </div>
          <div className="space-y-2 text-sm">
            {/* Salt - kitchen measure first, then grams/oz */}
            <div>
              <span className="text-slate-400">Salt:</span>
              {result.brine_strength === 'sauerkraut' && result.salt_tbsp != null && (
                <span className="text-white ml-1 font-medium">{formatKitchenMeasure(result.salt_tbsp, 'tbsp')}</span>
              )}
              {result.brine_strength === 'dill_pickles' && result.salt_cups != null && (
                <span className="text-white ml-1 font-medium">{formatKitchenMeasure(result.salt_cups, 'cup')}</span>
              )}
              <span className="text-slate-400 ml-2">({result.salt_g.toFixed(1)} g, {result.salt_oz.toFixed(2)} oz)</span>
            </div>
            {/* Vinegar for dill pickles */}
            {result.brine_strength === 'dill_pickles' && result.vinegar_cups != null && (
              <div>
                <span className="text-slate-400">Vinegar (5%):</span>
                <span className="text-white ml-1 font-medium">{formatKitchenMeasure(result.vinegar_cups, 'cup')}</span>
                <span className="text-slate-400 ml-2">({(result.vinegar_cups * 236.588).toFixed(0)} ml)</span>
              </div>
            )}
            {/* Water - only show for dill pickles (sauerkraut makes its own brine) */}
            {result.brine_strength === 'dill_pickles' && (
              <div>
                <span className="text-slate-400">Water:</span>
                <span className="text-white ml-1 font-medium">{result.water_cups.toFixed(2)} cups</span>
                <span className="text-slate-400 ml-2">({result.water_weight_g.toFixed(0)} g)</span>
              </div>
            )}
            {result.vegetable_weight_g != null && (
              <div>
                <span className="text-slate-400">{strength === 'sauerkraut' ? 'Cabbage' : 'Cucumbers'}:</span>
                <span className="text-white ml-1">{result.vegetable_weight_g.toFixed(0)} g</span>
              </div>
            )}
          </div>
          <div className="text-xs mt-1">
            Source: {renderSource(result.source)}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.vegetable} brine (${result.brine_strength}): ${result.salt_g.toFixed(1)} g salt${result.brine_strength === 'dill_pickles' && result.vinegar_cups ? `, ${formatKitchenMeasure(result.vinegar_cups, 'cup')} vinegar` : ''}${result.brine_strength === 'dill_pickles' ? `, ${result.water_cups.toFixed(2)} cups water` : ''} [${result.method}] — ${result.source}`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Dehydration Guide ------------------------------ */

function DehydrationGuide() {
  const [foodType, setFoodType] = useState('herbs');
  const [result, setResult] = useState<DehydrationGuideResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const foodTypes = ['herbs', 'fruits', 'vegetables', 'meat', 'poultry'];

  const mutate = useMutation({
    mutationFn: (body: DehydrationGuideIn) => api.gardenDehydrationGuide(body),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err: ApiError) => {
      setError(err?.response?.data?.detail || 'Failed to calculate');
      setResult(null);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    mutate.mutate({ food_type: foodType });
  };

  // Helper to make source URLs clickable
  const renderSource = (source: string) => {
    const urlMatch = source.match(/(https?:\/\/[^\s]+)/);
    if (!urlMatch) return <span className="text-slate-400">{source}</span>;
    const url = urlMatch[1];
    const beforeUrl = source.substring(0, source.indexOf(url));
    const afterUrl = source.substring(source.indexOf(url) + url.length);
    return (
      <span className="text-slate-400">
        {beforeUrl}
        <a href={url} target="_blank" rel="noopener noreferrer" className="text-sky-300 hover:underline">{url}</a>
        {afterUrl}
      </span>
    );
  };

  return (
    <section className={cardClass} aria-labelledby="dehydration-heading">
      <h3 id="dehydration-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <Flame size={16} /> Dehydration Temperature & Conditioning Guide
      </h3>
      <p className="text-xs text-slate-400 mb-4">
        Meat: heat in marinade before drying OR 275°F oven 10 min after drying to 160°F internal (NCHFP). Poultry: 165°F internal BEFORE dehydrating (USDA FSIS). Then dry at 140°F. Herbs: 95-115°F, 1-4 hours.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        <label className={labelClass} htmlFor="dehydration-type">
          Food type
          <select id="dehydration-type" className={selectClass} value={foodType} onChange={(e) => setFoodType(e.target.value)}>
            {foodTypes.map((t) => <option key={t} value={t}>{t.charAt(0).toUpperCase() + t.slice(1)}</option>)}
          </select>
        </label>
        <button type="submit" disabled={mutate.isPending} className={`${buttonClass} !bg-emerald-600 !text-white`}>
          {mutate.isPending ? 'Loading...' : 'Get Guide'}
        </button>
      </form>
      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-2 text-xs">
          <strong>Error:</strong> {error}
        </div>
      )}
      {result && (
        <div className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2">
            <span className="font-semibold text-white">{result.food_type.charAt(0).toUpperCase() + result.food_type.slice(1)}</span>
          </div>
          <div className="text-lg font-bold text-white">
            Temperature: <span className="text-emerald-300">
              {result.temp_min_f != null && result.temp_max_f != null
                ? `${result.temp_min_f}–${result.temp_max_f}°F`
                : 'Follow NCHFP page for specific food'}
            </span>
          </div>
          <div className="text-sm text-slate-300 mt-1">
            {result.time_min_hours != null && result.time_max_hours != null
              ? `Time: ${result.time_min_hours} to ${result.time_max_hours} hours, first check after 3 hours`
              : 'Time: follow the NCHFP page for specific food'}
            | {result.condition}
          </div>
          {result.preheat_step && (
            <div className="mt-2 p-2 rounded-lg border border-amber-500/40 bg-amber-500/10 text-amber-200 text-xs">
              <strong>{result.preheat_step}</strong>
            </div>
          )}
          <div className="text-xs text-slate-400 mt-1">
            Source: {renderSource(result.source)}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => copyToClipboard(`${result.food_type}: ${result.temp_min_f != null && result.temp_max_f != null ? `${result.temp_min_f}-${result.temp_max_f}°F` : 'temp: follow page'}, ${result.time_min_hours != null && result.time_max_hours != null ? `${result.time_min_hours}-${result.time_max_hours}h` : 'time: follow page'}, ${result.condition}${result.preheat_step ? ` | ${result.preheat_step}` : ''} | ${result.source}`)} className="text-xs px-2 py-1 bg-white/5 border border-white/10 rounded hover:bg-white/10">
              <Copy size={12} className="inline" /> Copy
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Preservation Supplies ------------------------------ */

interface PreservationSuppliesResponse {
  categories: Array<{ category: string; category_key: string; match_keywords: string[] }>;
  supplies: Array<{ supply: string; category: string; id: string }>;
}

interface LegacyPreservationSupply {
  category?: string;
  category_key?: string;
  match_keywords?: string[];
  supply?: string;
  method?: string;
  label?: string;
}

function PreservationSupplies({ onAddSupplies }: { onAddSupplies: (items: string[]) => void }) {
  const [supplies, setSupplies] = useState<PreservationSuppliesResponse['supplies']>([]);
  const [categories, setCategories] = useState<PreservationSuppliesResponse['categories']>([]);
  const [loading, setLoading] = useState(true);
  const [chosen, setChosen] = useState<string[]>([]);

  const fetchSupplies = useMutation({
    mutationFn: () => api.gardenPreservationSupplies() as Promise<PreservationSuppliesResponse | LegacyPreservationSupply[]>,
    onSuccess: (data) => {
      if (data && !Array.isArray(data) && 'supplies' in data) {
        setSupplies(data.supplies);
        setCategories(data.categories || []);
      } else if (Array.isArray(data)) {
        // Backward compatibility with old format
        const supplyItems = data.filter((item) => item.supply);
        setSupplies(supplyItems.map((item) => ({
          supply: item.supply || '',
          category: item.category || 'Other',
          id: (item.supply || '').toLowerCase().replace(/\s+/g, '-'),
        })));
        const categoryItems = data.filter((item) => item.category && !item.supply);
        setCategories(categoryItems.map((item) => ({
          category: item.category || '',
          category_key: item.category_key || '',
          match_keywords: item.match_keywords || [],
        })));
      }
      setLoading(false);
    },
    onError: () => {
      setLoading(false);
      toast.error('Failed to load supplies');
    },
  });

  // Fetch on mount using useEffect
  const fetchedRef = useRef(false);
  useEffect(() => {
    if (!fetchedRef.current && loading) {
      fetchedRef.current = true;
      fetchSupplies.mutate();
    }
  }, [loading, fetchSupplies]);

  const handleAdd = () => {
    if (chosen.length === 0) return;
    onAddSupplies(chosen);
  };

  return (
    <section className={cardClass} aria-labelledby="preservation-supplies-heading">
      <h3 id="preservation-supplies-heading" className="text-sm font-semibold text-slate-200 inline-flex items-center gap-2 mb-4">
        <ShoppingCart size={16} /> Preservation Supplies (add to shopping list)
      </h3>
      {loading ? (
        <p className="text-slate-400">Loading...</p>
      ) : (
        <div className="space-y-3">
          {categories.map((cat) => (
            <div key={cat.category_key} className="space-y-1">
              <h4 className="text-xs font-semibold text-purple-300 uppercase tracking-wider">{cat.category}</h4>
              {supplies
                .filter((s) => s.category === cat.category)
                .map((item) => (
                  <label key={item.id} htmlFor={item.id} className="flex items-center gap-3 min-h-11 px-2 rounded-lg hover:bg-white/5 text-sm text-slate-200">
                    <input id={item.id} type="checkbox" checked={chosen.includes(item.supply)}
                      onChange={(e) => setChosen((prev) => e.target.checked ? [...prev, item.supply] : prev.filter((s) => s !== item.supply))}
                      className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
                    {item.supply}
                  </label>
                ))}
            </div>
          ))}
          {/* Supplies without a matched category */}
          {supplies.filter((s) => !categories.some((c) => c.category === s.category)).map((item) => (
            <label key={item.id} htmlFor={item.id} className="flex items-center gap-3 min-h-11 px-2 rounded-lg hover:bg-white/5 text-sm text-slate-200">
              <input id={item.id} type="checkbox" checked={chosen.includes(item.supply)}
                onChange={(e) => setChosen((prev) => e.target.checked ? [...prev, item.supply] : prev.filter((s) => s !== item.supply))}
                className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
              {item.supply}
            </label>
          ))}
          <div className="mt-3 flex gap-3">
            <button type="button" onClick={handleAdd} disabled={chosen.length === 0} className={`${buttonClass} flex-1 !bg-amber-500/20 !text-amber-200`}>
              <ShoppingCart size={13} /> Add {chosen.length} item{chosen.length === 1 ? '' : 's'} to shopping list
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

/* ------------------------------ Main Panel ------------------------------ */

export function PreservationToolsPanel({ onAddSupplies }: { onAddSupplies: (items: string[]) => void }) {
  return (
    <div className="space-y-4">
      {/* Canning section */}
      <div className="space-y-4">
        <h2 className="text-lg font-semibold text-white uppercase tracking-wider inline-flex items-center gap-2">
          <ChefHat size={18} /> Canning
        </h2>
        <CanningAltitudeAdjusted />
        <RuleOfThumb />
        <BatchAcidification />
        <CanningChecklist />
      </div>

      {/* Herbal preparations section */}
      <div className="space-y-4 pt-4 border-t border-white/10">
        <h2 className="text-lg font-semibold text-white uppercase tracking-wider inline-flex items-center gap-2">
          <FlaskConical size={18} /> Herbal Preparations
        </h2>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <TinctureRatio />
          <OxymelRatio />
          <GlyceriteRatio />
          <InfusedOilRatio />
          <SalveRatio />
          <MacerationCountdown />
        </div>
      </div>

      {/* Fermentation & Storage section */}
      <div className="space-y-4 pt-4 border-t border-white/10">
        <h2 className="text-lg font-semibold text-white uppercase tracking-wider inline-flex items-center gap-2">
          <Waves size={18} /> Fermentation &amp; Storage
        </h2>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <BrineCalculator />
          <DehydrationGuide />
        </div>
      </div>

      {/* Supplies section */}
      <div className="pt-4 border-t border-white/10">
        <PreservationSupplies onAddSupplies={onAddSupplies} />
      </div>
    </div>
  );
}