import { useState, useEffect } from 'react';
import { FlaskConical, ArrowLeft, Copy, Leaf, Sun, Flame, Droplets, RotateCw } from 'lucide-react';
import { usePreservationApi } from './usePreservationApi';
import { usePreservationUnits, parseWeightToGrams, formatWeight, gramsToOz } from './usePreservationStorage';
import type {
  TinctureRatioResult,
  OxymelRatioResult,
  GlyceriteRatioResult,
  InfusedOilRatioResult,
  SalveRatioResult,
  MacerationCountdownResult,
} from '../../../types/api';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const inputClass = 'w-full px-3 py-2 min-h-14 bg-white/5 border border-white/10 rounded-lg text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500 text-sm';
const labelClass = 'flex flex-col gap-1 text-[10px] text-slate-400';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-14 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';
const selectClass = inputClass;

type PreparationKind = 'tincture' | 'oxymel' | 'glycerite' | 'oil' | 'salve';

const KINDS: { key: PreparationKind; label: string; icon: typeof FlaskConical; description: string }[] = [
  { key: 'tincture', label: 'Tincture', icon: FlaskConical, description: 'Alcohol extract -- 1:5 dried, 1:2 fresh' },
  { key: 'oxymel', label: 'Oxymel', icon: Droplets, description: 'Honey + vinegar -- 1:1 by volume' },
  { key: 'glycerite', label: 'Glycerite', icon: Leaf, description: 'Glycerin extract -- 1:5 dried (75% glycerin), 1:2 fresh (100% glycerin)' },
  { key: 'oil', label: 'Infused oil', icon: Sun, description: 'Oil infusion -- 1:5 dried, for skin use only' },
  { key: 'salve', label: 'Salve', icon: Flame, description: 'Infused oil + beeswax -- 4:1 oil to beeswax, +5% essential oils' },
];

function copyToClipboard(text: string) {
  navigator.clipboard.writeText(text);
}

export function TincturesOilsTool({ onBack }: { onBack: () => void }) {
  const {
    tinctureRatio,
    oxymelRatio,
    glyceriteRatio,
    infusedOilRatio,
    salveRatio,
    macerationCountdown,
    executeDebounced,
  } = usePreservationApi();
  const [units] = usePreservationUnits();

  const [kind, setKind] = useState<PreparationKind>('tincture');
  const [herb, setHerb] = useState('');
  const [form, setForm] = useState<'dried' | 'fresh'>('dried');
  const [weightInput, setWeightInput] = useState('');
  const [weightGrams, setWeightGrams] = useState<number | null>(null);
  const [alcohol, setAlcohol] = useState('vodka');
  const [honeyInput, setHoneyInput] = useState('');
  const [honeyFlOz, setHoneyFlOz] = useState<number | null>(null);
  const [oilInput, setOilInput] = useState('');
  const [oilFlOz, setOilFlOz] = useState<number | null>(null);

  const [tinctureResult, setTinctureResult] = useState<TinctureRatioResult | null>(null);
  const [oxymelResult, setOxymelResult] = useState<OxymelRatioResult | null>(null);
  const [glyceriteResult, setGlyceriteResult] = useState<GlyceriteRatioResult | null>(null);
  const [infusedOilResult, setInfusedOilResult] = useState<InfusedOilRatioResult | null>(null);
  const [salveResult, setSalveResult] = useState<SalveRatioResult | null>(null);
  const [resultKey, setResultKey] = useState<string | null>(null);
  const [macerationResult, setMacerationResult] = useState<MacerationCountdownResult | null>(null);
  const [macerationResultKey, setMacerationResultKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showWeightHelp, setShowWeightHelp] = useState(false);
  const [showMaceration, setShowMaceration] = useState(false);
  const [macerationStartDate, setMacerationStartDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [macerationDays, setMacerationDays] = useState(14);

  const currentKind = KINDS.find(k => k.key === kind)!;
  const needsHerb = kind !== 'salve';
  const needsWeight = kind !== 'oxymel' && kind !== 'salve';
  const needsAlcohol = kind === 'tincture';
  const needsHoney = kind === 'oxymel';
  const needsOil = kind === 'salve';
  const supportsFresh = kind === 'tincture' || kind === 'glycerite';

  const calcKey = JSON.stringify({ kind, herb, form, weightGrams, alcohol, honeyFlOz, oilFlOz, needsHerb, needsWeight, needsHoney, needsOil });

  // Debounced calculations
  useEffect(() => {
    if (!needsHerb || !herb.trim()) return;
    if (needsWeight && (!weightGrams || weightGrams <= 0)) return;
    if (needsHoney && (!honeyFlOz || honeyFlOz <= 0)) return;
    if (needsOil && (!oilFlOz || oilFlOz <= 0)) return;

    let cancelled = false;
    const key = calcKey;
    const promises: Promise<unknown>[] = [];

    if (kind === 'tincture') {
      promises.push(
        executeDebounced(tinctureRatio, { herb, herb_form: form, herb_weight_oz: gramsToOz(weightGrams!), alcohol_type: alcohol })
          .then(data => { if (!cancelled && data) { setTinctureResult(data); setResultKey(key); } })
      );
    } else if (kind === 'oxymel') {
      promises.push(
        executeDebounced(oxymelRatio, { herb, honey_fl_oz: honeyFlOz! })
          .then(data => { if (!cancelled && data) { setOxymelResult(data); setResultKey(key); } })
      );
    } else if (kind === 'glycerite') {
      promises.push(
        executeDebounced(glyceriteRatio, { herb, herb_form: form, herb_weight_oz: gramsToOz(weightGrams!) })
          .then(data => { if (!cancelled && data) { setGlyceriteResult(data); setResultKey(key); } })
      );
    } else if (kind === 'oil') {
      if (form === 'dried') {
        promises.push(
          executeDebounced(infusedOilRatio, { herb, herb_form: 'dried' as const, herb_weight_oz: gramsToOz(weightGrams!) })
            .then(data => { if (!cancelled && data) { setInfusedOilResult(data); setResultKey(key); } })
        );
      }
    } else if (kind === 'salve') {
      promises.push(
        executeDebounced(salveRatio, { oil_fl_oz: oilFlOz! })
          .then(data => { if (!cancelled && data) { setSalveResult(data); setResultKey(key); } })
      );
    }

    Promise.all(promises).catch(() => {});
    return () => { cancelled = true; };
  }, [
    calcKey, kind, herb, form, weightGrams, alcohol, honeyFlOz, oilFlOz,
    needsHerb, needsWeight, needsHoney, needsOil,
    executeDebounced, tinctureRatio, oxymelRatio, glyceriteRatio, infusedOilRatio, salveRatio
  ]);

  const macerationKey = `${showMaceration}|${macerationStartDate}|${macerationDays}`;

  // Maceration countdown
  useEffect(() => {
    if (!showMaceration) return;
    let cancelled = false;
    const key = `${showMaceration}|${macerationStartDate}|${macerationDays}`;
    executeDebounced(macerationCountdown, { start_date: macerationStartDate, days: macerationDays })
      .then(data => { if (!cancelled && data) { setMacerationResult(data); setMacerationResultKey(key); } });
    return () => { cancelled = true; };
  }, [showMaceration, macerationStartDate, macerationDays, executeDebounced, macerationCountdown]);

  const handleHerbChange = (value: string) => {
    setHerb(value);
    setError(null);
  };

  const handleWeightChange = (value: string) => {
    setWeightInput(value);
    const parsed = parseWeightToGrams(value, units);
    if (parsed !== null) {
      setWeightGrams(parsed);
      setError(null);
    } else {
      setWeightGrams(null);
    }
  };

  const handleHoneyChange = (value: string) => {
    setHoneyInput(value);
    const num = parseFloat(value);
    if (!isNaN(num) && num > 0) {
      setHoneyFlOz(num);
      setError(null);
    }
  };

  const handleOilChange = (value: string) => {
    setOilInput(value);
    const num = parseFloat(value);
    if (!isNaN(num) && num > 0) {
      setOilFlOz(num);
      setError(null);
    }
  };

  const handleFormChange = (newForm: 'dried' | 'fresh') => {
    setForm(newForm);
    setError(null);
    if (kind === 'oil' && newForm !== 'dried') {
      setError('Infused oil only supports dried herbs (fresh herbs pose botulism risk in oil).');
    }
  };

  const handleKindChange = (newKind: PreparationKind) => {
    setKind(newKind);
    setTinctureResult(null);
    setOxymelResult(null);
    setGlyceriteResult(null);
    setInfusedOilResult(null);
    setSalveResult(null);
    setMacerationResult(null);
    setError(null);
    setShowMaceration(false);
  };

  const renderResult = () => {
    const tincture = displayTincture;
    if (kind === 'tincture' && tincture) {
      return (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Tincture result">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <span className="font-semibold text-white">{tincture.herb} ({tincture.herb_form})</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{tincture.ratio_label}</span>
          </div>
          <div className="text-center mb-4">
            <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Alcohol needed</div>
            <div className="text-4xl sm:text-5xl font-bold text-emerald-300">
              {tincture.alcohol_volume_fl_oz.toFixed(1)} fl oz
            </div>
            <div className="text-sm text-slate-300">{tincture.alcohol_type}</div>
          </div>
          <div className="text-xs text-slate-400 mb-3">
            Ratio: {tincture.ratio_label}  -  Herb weight: {tincture.herb_weight_oz.toFixed(1)} oz
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => copyToClipboard(`${tincture.herb} (${tincture.herb_form}) ${tincture.herb_weight_oz.toFixed(1)} oz : ${tincture.alcohol_volume_fl_oz.toFixed(1)} fl oz ${tincture.alcohol_type} [${tincture.ratio_label}]`)}
              className={`${buttonClass} flex-1 min-w-[140px]`}
            >
              <Copy size={12} className="mr-1" /> Copy details
            </button>
            <button
              type="button"
              onClick={() => setShowMaceration(true)}
              className={`${buttonClass} flex-1 min-w-[140px] !bg-purple-600 !text-white`}
            >
              <RotateCw size={12} className="mr-1" /> Maceration reminders
            </button>
          </div>
        </div>
      );
    }

    const oxymel = displayOxymel;
    if (kind === 'oxymel' && oxymel) {
      return (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Oxymel result">
          <div className="text-center mb-4">
            <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Honey &amp; vinegar (1:1)</div>
            <div className="text-3xl font-bold text-emerald-300">
              {oxymel.honey_fl_oz.toFixed(1)} fl oz each
            </div>
          </div>
          <div className="text-xs text-slate-400 mb-3">
            Herb: {oxymel.herb}  -  Honey: {oxymel.honey_fl_oz.toFixed(1)} fl oz  -  Vinegar: {oxymel.vinegar_fl_oz.toFixed(1)} fl oz
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => copyToClipboard(`${oxymel.herb}: ${oxymel.honey_fl_oz.toFixed(1)} fl oz honey + ${oxymel.vinegar_fl_oz.toFixed(1)} fl oz vinegar (1:1)`)}
              className={`${buttonClass} flex-1 min-w-[140px]`}
            >
              <Copy size={12} className="mr-1" /> Copy details
            </button>
            <button
              type="button"
              onClick={() => setShowMaceration(true)}
              className={`${buttonClass} flex-1 min-w-[140px] !bg-purple-600 !text-white`}
            >
              <RotateCw size={12} className="mr-1" /> Maceration reminders
            </button>
          </div>
        </div>
      );
    }

    const glycerite = displayGlycerite;
    if (kind === 'glycerite' && glycerite) {
      return (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Glycerite result">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <span className="font-semibold text-white">{glycerite.herb} ({glycerite.herb_form})</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">{glycerite.glycerin_pct.toFixed(0)}% glycerin</span>
          </div>
          <div className="grid grid-cols-2 gap-3 mb-4 text-center">
            <div>
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Glycerin</div>
              <div className="text-2xl font-bold text-emerald-300">{glycerite.glycerin_fl_oz.toFixed(1)} fl oz</div>
            </div>
            <div>
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Water</div>
              <div className="text-2xl font-bold text-emerald-300">{glycerite.water_fl_oz.toFixed(1)} fl oz</div>
            </div>
          </div>
          <div className="text-xs text-slate-400 mb-3">
            Herb: {glycerite.herb} ({glycerite.herb_form}) {glycerite.herb_weight_oz.toFixed(1)} oz  -  Ratio 1:{glycerite.herb_form === 'dried' ? 5 : 2}
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => copyToClipboard(`${glycerite.herb} (${glycerite.herb_form}): ${glycerite.herb_weight_oz.toFixed(1)} oz herb : ${glycerite.glycerin_fl_oz.toFixed(1)} fl oz glycerin : ${glycerite.water_fl_oz.toFixed(1)} fl oz water (${glycerite.glycerin_pct.toFixed(0)}% glycerin)`)}
              className={`${buttonClass} flex-1 min-w-[140px]`}
            >
              <Copy size={12} className="mr-1" /> Copy details
            </button>
            <button
              type="button"
              onClick={() => setShowMaceration(true)}
              className={`${buttonClass} flex-1 min-w-[140px] !bg-purple-600 !text-white`}
            >
              <RotateCw size={12} className="mr-1" /> Maceration reminders
            </button>
          </div>
        </div>
      );
    }

    const infusedOil = displayInfusedOil;
    if (kind === 'oil' && infusedOil) {
      return (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Infused oil result">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <span className="font-semibold text-white">{infusedOil.herb} (dried)</span>
            <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300">{infusedOil.note}</span>
          </div>
          <div className="text-center mb-4">
            <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Oil needed</div>
            <div className="text-4xl sm:text-5xl font-bold text-emerald-300">
              {infusedOil.oil_fl_oz.toFixed(1)} fl oz
            </div>
          </div>
          <div className="text-xs text-slate-400 mb-3">
            Herb: {infusedOil.herb} {infusedOil.herb_weight_oz.toFixed(1)} oz  -  Ratio 1:5 (dried only)
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => copyToClipboard(`${infusedOil.herb} (dried): ${infusedOil.herb_weight_oz.toFixed(1)} oz herb + ${infusedOil.oil_fl_oz.toFixed(1)} fl oz oil (${infusedOil.note})`)}
              className={`${buttonClass} flex-1 min-w-[140px]`}
            >
              <Copy size={12} className="mr-1" /> Copy details
            </button>
          </div>
        </div>
      );
    }

    const salve = displaySalve;
    if (kind === 'salve' && salve) {
      return (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4" role="region" aria-live="polite" aria-label="Salve result">
          <div className="grid grid-cols-3 gap-3 mb-4 text-center">
            <div>
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Beeswax</div>
              <div className="text-2xl font-bold text-emerald-300">{salve.beeswax_oz.toFixed(1)} oz</div>
            </div>
            <div>
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Essential oils</div>
              <div className="text-2xl font-bold text-emerald-300">{salve.essential_oils_fl_oz.toFixed(2)} fl oz</div>
            </div>
            <div>
              <div className="text-[10px] text-slate-400 uppercase tracking-wider mb-1">Infused oil</div>
              <div className="text-2xl font-bold text-emerald-300">{salve.oil_fl_oz.toFixed(1)} fl oz</div>
            </div>
          </div>
          <div className="text-xs text-slate-400 mb-3">
            Ratio 4:1 oil to beeswax + 5% essential oils
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => copyToClipboard(`${salve.oil_fl_oz.toFixed(1)} fl oz oil : ${salve.beeswax_oz.toFixed(1)} oz beeswax : ${salve.essential_oils_fl_oz.toFixed(2)} fl oz essential oils (4:1 + 5%)`)}
              className={`${buttonClass} flex-1 min-w-[140px]`}
            >
              <Copy size={12} className="mr-1" /> Copy details
            </button>
          </div>
        </div>
      );
    }

    return null;
  };

  const renderMaceration = () => {
    if (!showMaceration) return null;

    return (
      <div className="rounded-xl border border-purple-500/30 bg-purple-500/10 p-4 mt-4" role="region" aria-live="polite" aria-label="Maceration countdown">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-semibold text-white inline-flex items-center gap-2">
            <RotateCw size={16} /> Maceration countdown
          </h3>
          <button type="button" onClick={() => setShowMaceration(false)} className="text-slate-400 hover:text-white" aria-label="Close maceration">
            <span className="text-xl leading-none">×</span>
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-4">
          <label className={labelClass} htmlFor="maceration-start">
            Start date
            <input id="maceration-start" type="date" className={inputClass} value={macerationStartDate} onChange={(e) => setMacerationStartDate(e.target.value)} required />
          </label>
          <label className={labelClass} htmlFor="maceration-days">
            Days
            <input id="maceration-days" type="number" min="1" max="90" step="1" className={inputClass} value={macerationDays} onChange={(e) => setMacerationDays(Number(e.target.value))} required />
          </label>
        </div>

        {displayMaceration && (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-sm">
              <div><span className="text-slate-400">Start:</span> <span className="text-white ml-1">{displayMaceration.start_date}</span></div>
              <div><span className="text-slate-400">End:</span> <span className="text-white ml-1">{displayMaceration.end_date}</span></div>
              <div><span className="text-slate-400">Strain:</span> <span className="text-white ml-1">{displayMaceration.strain_date}</span></div>
            </div>
            <div>
              <p className="text-xs text-slate-400">Daily shake reminders:</p>
              <div className="flex flex-wrap gap-1 mt-1">
                {displayMaceration.shake_reminders.map((d, i) => (
                  <span key={i} className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">Day {i + 1}: {d}</span>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => copyToClipboard(`Maceration: ${displayMaceration.start_date} to ${displayMaceration.end_date} (${displayMaceration.days} days). Shake on: ${displayMaceration.shake_reminders.join(', ')}. Strain: ${displayMaceration.strain_date}`)}
                className={`${buttonClass} flex-1 min-w-[140px]`}
              >
                <Copy size={12} className="mr-1" /> Copy details
              </button>
            </div>
          </div>
        )}
      </div>
    );
  };

  const showResult = resultKey === calcKey;
  const displayTincture = showResult ? tinctureResult : null;
  const displayOxymel = showResult ? oxymelResult : null;
  const displayGlycerite = showResult ? glyceriteResult : null;
  const displayInfusedOil = showResult ? infusedOilResult : null;
  const displaySalve = showResult ? salveResult : null;
  const displayMaceration = (showMaceration && macerationResultKey === macerationKey) ? macerationResult : null;

  return (
    <section className={cardClass} aria-labelledby="tinctures-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="tinctures-heading" tabIndex={-1} className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <FlaskConical size={20} /> Tinctures &amp; oils
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        {currentKind.description}
      </p>

      {error && (
        <div className="mb-4 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-200 p-3 text-sm" role="alert">
          <strong>Error:</strong> {error}
        </div>
      )}

      <div className="space-y-4">
        {/* Kind selector */}
        <h3 className="text-sm font-medium text-slate-300">What are you making?</h3>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" role="listbox" aria-label="Choose a preparation">
          {KINDS.map((k) => (
            <button
              key={k.key}
              type="button"
              role="option"
              aria-selected={kind === k.key}
              onClick={() => handleKindChange(k.key)}
              className={`relative p-3 rounded-xl border-2 text-left transition-all min-h-[90px] ${
                kind === k.key
                  ? 'border-purple-500 bg-purple-500/10'
                  : 'border-white/10 bg-white/5 hover:border-purple-500/50 hover:bg-white/10'
              }`}
            >
              <k.icon size={20} className={kind === k.key ? 'text-purple-400 mb-1' : 'text-slate-400 mb-1'} />
              <div className="font-medium text-sm text-white">{k.label}</div>
              <div className="text-[10px] text-slate-400">{k.description}</div>
            </button>
          ))}
        </div>

        {/* Inputs */}
        <div className="space-y-4">
          {needsHerb && (
            <label className={labelClass} htmlFor="herb-name">
              Herb name
              <input id="herb-name" className={inputClass} value={herb} onChange={(e) => handleHerbChange(e.target.value)} placeholder="Echinacea" required />
            </label>
          )}

          {needsWeight && (
            <div className="space-y-2">
              <label className={labelClass} htmlFor="herb-weight">
                <div className="flex items-center justify-between">
                  <span>Herb weight</span>
                  <button type="button" onClick={() => setShowWeightHelp(!showWeightHelp)} className="text-[10px] text-sky-400 hover:underline">
                    {showWeightHelp ? 'Hide' : 'Show'} formats
                  </button>
                </div>
                <input
                  id="herb-weight"
                  type="text"
                  className={inputClass}
                  value={weightInput}
                  onChange={(e) => handleWeightChange(e.target.value)}
                  placeholder={units === 'metric' ? 'e.g., 56' : 'e.g., 2 oz or 0.125 lb'}
                  required
                />
                {showWeightHelp && (
                  <div className="text-[10px] text-slate-500 space-y-1">
                    <p>{units === 'metric' ? 'Enter grams (e.g., 56)' : 'Enter oz, lb, or both (e.g., "2 oz", "0.125 lb", "2 oz 0.125 lb")'}</p>
                    <p>1 oz = 28.35 g &nbsp;|&nbsp; 1 lb = 453.6 g</p>
                  </div>
                )}
              </label>
            </div>
          )}

          {supportsFresh && (
            <label className={labelClass} htmlFor="herb-form">
              Herb form
              <select id="herb-form" className={selectClass} value={form} onChange={(e) => handleFormChange(e.target.value as 'dried' | 'fresh')}>
                <option value="dried">Dried</option>
                <option value="fresh">Fresh</option>
              </select>
            </label>
          )}

          {needsAlcohol && (
            <label className={labelClass} htmlFor="alcohol-type">
              Alcohol type
              <input id="alcohol-type" className={inputClass} value={alcohol} onChange={(e) => setAlcohol(e.target.value)} placeholder="Vodka" required />
            </label>
          )}

          {needsHoney && (
            <label className={labelClass} htmlFor="honey-volume">
              Honey (fl oz)
              <input id="honey-volume" type="text" className={inputClass} value={honeyInput} onChange={(e) => handleHoneyChange(e.target.value)} placeholder="e.g., 8" required />
            </label>
          )}

          {needsOil && (
            <label className={labelClass} htmlFor="oil-volume">
              Infused oil (fl oz)
              <input id="oil-volume" type="text" className={inputClass} value={oilInput} onChange={(e) => handleOilChange(e.target.value)} placeholder="e.g., 8" required />
            </label>
          )}

          {weightGrams && weightGrams > 0 && needsWeight && (
            <div className="text-sm text-slate-300">
              Weight: {units === 'metric' ? `${weightGrams.toFixed(0)} g` : formatWeight(weightGrams, 'imperial', 'g')}
            </div>
          )}
        </div>

        {/* Result */}
        {renderResult()}
        {renderMaceration()}

        {!tinctureResult && !oxymelResult && !glyceriteResult && !infusedOilResult && !salveResult && !showMaceration && (
          <div className="text-center text-slate-500 py-8">
            Fill in the details above to see the ratios.
          </div>
        )}
      </div>
    </section>
  );
}