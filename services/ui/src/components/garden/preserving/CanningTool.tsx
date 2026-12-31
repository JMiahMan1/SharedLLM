import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChefHat, Gauge, Mountain, Timer } from 'lucide-react';
import { useAuth } from '../../../context/AuthContext';
import { failureText } from '../../../lib/discoveredDevices';
import { api } from '../../../services/api';
import type { CanningChecklistIn, ChecklistStepResult } from '../../../types/api';
import { Answer, Choice, Problem, RemindButton, Source, ToolHeader } from './parts';
import { card, field, quiet, strong } from './styles';
import { useDeviceAltitude } from './usePreservationStorage';

type Method = CanningChecklistIn['method'];
type Food = { key: string; label: string; method: Method };

const water = (key: string, label: string): Food => ({ key, label, method: 'water_bath_canning' });
const pressure = (key: string, label: string): Food => ({ key, label, method: 'pressure_canning' });

const GROUPS: { title: string; hint: string; foods: Food[] }[] = [
  {
    title: 'Fruit and tomatoes', hint: 'In a boiling water canner',
    foods: [
      water('tomato_crushed', 'Crushed tomatoes'),
      water('tomato_whole_halved_packed_in_water', 'Whole or halved tomatoes'),
      water('tomato_sauce', 'Tomato sauce'),
      water('apple_sauce', 'Applesauce'),
      water('sliced_apples_hot', 'Sliced apples, hot'),
      water('peaches_halved_sliced', 'Peaches, hot'),
      water('peaches_raw_halved_sliced', 'Peaches, raw'),
      water('pears_halved', 'Pears, hot'),
      water('whole_berries_hot', 'Berries, hot'),
      water('whole_berries_raw', 'Berries, raw'),
    ],
  },
  {
    title: 'Vegetables, meat and broth', hint: 'Only in a pressure canner',
    foods: [
      pressure('green_beans', 'Green beans'),
      pressure('carrots', 'Carrots'),
      pressure('corn_whole_kernel', 'Corn kernels'),
      pressure('potatoes', 'White potatoes, hot'),
      pressure('meat_strips_cubes', 'Red meat, strips or cubes'),
      pressure('chicken_rabbit_boneless', 'Chicken or rabbit, no bones'),
      pressure('broth_stock', 'Meat broth'),
      pressure('chicken_turkey_stock', 'Chicken or turkey broth'),
    ],
  },
];

const KINDS = [['jam', 'Jam'], ['jelly', 'Jelly'], ['fruit_preserve', 'Fruit preserves'], ['vinegar_pickles', 'Vinegar pickles']] as const;

function AltitudeForm({ start, suggested, onSave }: { start: number | null; suggested: number | null; onSave: (ft: number) => Promise<void> }) {
  const [text, setText] = useState(String(start ?? suggested ?? ''));
  const save = useMutation({ mutationFn: onSave });
  const feet = /^\d{1,5}$/.test(text.trim()) ? Number(text) : NaN;
  const valid = feet >= 0 && feet <= 10000;
  return (
    <form
      className={card}
      onSubmit={(event) => { event.preventDefault(); if (valid) save.mutate(feet); }}
    >
      <label htmlFor="canning-altitude" className="flex items-center gap-2 text-base font-semibold text-white">
        <Mountain size={18} className="text-purple-300" /> How high up is your kitchen?
      </label>
      <p className="mt-1 text-sm text-slate-300">
        Water boils cooler higher up, so jars need more time or pressure.
        {start === null && suggested !== null && ' We filled in the height of your weather location. Change it if it is not right.'}
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input id="canning-altitude" inputMode="numeric" className={`${field} max-w-36`} value={text} onChange={(e) => setText(e.target.value)} />
        <span className="text-sm text-slate-300">feet</span>
        <button type="submit" className={strong} disabled={!valid || save.isPending}>Use this height</button>
      </div>
      {text !== '' && !valid && <p className="mt-2 text-sm text-amber-200" role="alert">Type whole feet from 0 to 10000.</p>}
      {save.isError && <p className="mt-2 text-sm text-rose-200" role="alert">{failureText(save.error)}</p>}
    </form>
  );
}

function StepRow({ step, request }: { step: ChecklistStepResult; request: CanningChecklistIn }) {
  const [done, setDone] = useState(false);
  return (
    <li className="flex items-start gap-3 py-3">
      <button
        type="button"
        role="checkbox"
        aria-checked={done}
        aria-label={`Step ${step.step_number} done`}
        onClick={() => setDone(!done)}
        className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full border-2 text-sm font-bold transition-colors ${
          done ? 'border-emerald-500 bg-emerald-600 text-white' : 'border-white/25 text-slate-200 hover:border-purple-400'
        }`}
      >
        {done ? <Check size={20} /> : step.step_number}
      </button>
      <div className="min-w-0 flex-1 pt-2">
        <p className={`text-base leading-relaxed ${done ? 'text-slate-400' : 'text-slate-100'}`}>{step.instruction}</p>
        {step.timer_minutes && (
          <div className="mt-2">
            <RemindButton
              icon={Timer}
              label={`${step.timer_button}: start ${step.timer_minutes} minutes`}
              set={() => api.gardenCanningStartTimer({ ...request, step_number: step.step_number })}
              running={`The ${step.timer_minutes} minute timer is running.`}
              failed={`The timer did not start. Set one for ${step.timer_minutes} minutes yourself.`}
            />
          </div>
        )}
        {step.reminder_24h && (
          <div className="mt-2">
            <RemindButton
              label="Remind me in 24 hours to check the seals"
              set={() => api.gardenCanningSealCheck()}
              running="You get a reminder in 24 hours."
              failed="The reminder could not be set."
            />
          </div>
        )}
      </div>
    </li>
  );
}

function Guide({ food, altitude, canLog }: { food: Food; altitude: number; canLog: boolean }) {
  const [jar, setJar] = useState<'pint' | 'quart'>('pint');
  const [gauge, setGauge] = useState<'dial' | 'weighted'>('dial');
  const request: CanningChecklistIn = { food: food.key, method: food.method, jar_size: jar, altitude_ft: altitude, gauge_type: gauge };
  const guide = useQuery({ queryKey: ['garden', 'canning-guide', request], queryFn: () => api.gardenCanningChecklist(request), staleTime: Infinity, retry: 1 });
  const data = guide.data;
  const queryClient = useQueryClient();
  const logBatch = useMutation({
    mutationFn: () => api.gardenCreatePantryBatch({
      label: food.label,
      method: food.method,
      qty_initial: 1,
      unit: jar === 'quart' ? 'quarts' : 'pints',
    }),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['garden-pantry'] }); },
  });
  return (
    <>
      <div className={`${card} flex flex-wrap gap-x-8 gap-y-4`}>
        <Choice label="Jar size" value={jar} onChange={setJar} options={[['pint', 'Pint'], ['quart', 'Quart']]} />
        {food.method === 'pressure_canning' && (
          <Choice label="Your canner has a" value={gauge} onChange={setGauge} options={[['dial', 'Dial'], ['weighted', 'Weight']]} />
        )}
      </div>
      {guide.isPending && <div className={`${card} text-center text-slate-300`} role="status">Looking up the time</div>}
      {guide.isError && <Problem error={guide.error} retry={() => void guide.refetch()} />}
      {data && (
        <>
          <Answer
            title={`${data.processing_min} minutes`}
            lines={[
              data.pressure_psi ? `at ${data.pressure_psi} psi in a pressure canner` : 'in boiling water',
              ...(data.acid_amount ? [`Acid in each jar: ${data.acid_amount}`] : []),
            ]}
          />
          <section className={card} aria-label="Canning steps">
            <h3 className="flex items-center gap-2 text-base font-semibold text-white"><Gauge size={18} className="text-purple-300" /> Step by step</h3>
            <ol className="mt-1 divide-y divide-white/10">
              {data.steps.map((step) => <StepRow key={`${JSON.stringify(request)}-${step.step_number}`} step={step} request={request} />)}
            </ol>
          </section>
          <Source>{data.source}</Source>
          {canLog && (
            <section className={card} aria-label="Log this batch">
              <h3 className="text-base font-semibold text-white">Done canning?</h3>
              <p className="mt-1 text-sm text-slate-300">Save this batch to your Put-Up Pantry.</p>
              <div className="mt-3">
                {!logBatch.data && !logBatch.isError && (
                  <button type="button" className={strong} disabled={logBatch.isPending} onClick={() => logBatch.mutate()}>
                    {logBatch.isPending ? 'Saving...' : 'Log to pantry'}
                  </button>
                )}
                {logBatch.data && <p role="status" className="text-sm text-emerald-300">Added to the Put-Up Pantry.</p>}
                {logBatch.isError && (
                  <div role="alert" className="text-sm text-rose-200">
                    <p>Could not add it to the pantry.</p>
                    <button type="button" className={`${quiet} mt-2`} onClick={() => logBatch.mutate()}>Try again</button>
                  </div>
                )}
              </div>
            </section>
          )}
        </>
      )}
    </>
  );
}

function Estimate({ altitude }: { altitude: number }) {
  const [kind, setKind] = useState<string>('jam');
  const [text, setText] = useState('10');
  const minutes = /^\d{1,2}$/.test(text.trim()) ? Number(text) : NaN;
  const valid = minutes >= 1 && minutes <= 20;
  const estimate = useQuery({
    queryKey: ['garden', 'canning-estimate', kind, minutes, altitude],
    queryFn: () => api.gardenCanningRuleOfThumb({ kind, sea_level_time_min: minutes, altitude_ft: altitude }),
    enabled: valid, staleTime: Infinity, retry: 1,
  });
  return (
    <>
      <div className={`${card} space-y-4`}>
        <Choice label="What is it?" value={kind} onChange={setKind} options={KINDS} />
        <div>
          <label htmlFor="canning-recipe-time" className="mb-1.5 block text-sm text-slate-300">Minutes in your recipe, at sea level (up to 20)</label>
          <input id="canning-recipe-time" inputMode="numeric" className={`${field} max-w-36`} value={text} onChange={(e) => setText(e.target.value)} />
          {!valid && <p className="mt-2 text-sm text-amber-200" role="alert">Type 1 to 20 minutes. Longer recipes need a tested time for your altitude.</p>}
        </div>
      </div>
      {estimate.isError && <Problem error={estimate.error} retry={() => void estimate.refetch()} />}
      {valid && estimate.data && (
        <Answer title={`${estimate.data.adjusted_processing_min} minutes`} lines={['in boiling water', 'An estimate, not a published time. Follow your recipe for jar size and headspace.']} />
      )}
    </>
  );
}

export function CanningTool({ onBack }: { onBack: () => void }) {
  const { user } = useAuth();
  const isAdult = Boolean(user?.is_admin || ['mother', 'father', 'adult_child'].includes(user?.family_role ?? ''));
  const queryClient = useQueryClient();
  const [food, setFood] = useState<Food | 'estimate' | null>(null);
  const [changing, setChanging] = useState(false);
  const household = useQuery({ queryKey: ['garden', 'altitude'], queryFn: () => api.gardenCanningAltitude() });
  const [onDevice, saveOnDevice] = useDeviceAltitude();
  const altitude = household.data?.altitude_ft ?? onDevice;

  // Adults set it for the household; for anyone else it stays on their device.
  const saveAltitude = async (feet: number) => {
    if (isAdult) {
      await api.gardenUpdateProfile({ altitude_ft: feet });
      queryClient.setQueryData(['garden', 'altitude'], { altitude_ft: feet, suggested_ft: null });
    } else {
      await saveOnDevice(feet);
    }
    setChanging(false);
  };

  const mayChange = isAdult || household.data?.altitude_ft == null;
  const title = food === null ? 'What are you canning?' : food === 'estimate' ? 'My own recipe' : food.label;

  return (
    <section className="space-y-4" aria-labelledby="canning-heading">
      <ToolHeader
        id="canning-heading" icon={ChefHat} tool="Canning" title={title}
        backLabel={food ? 'Choose another food' : undefined} onBack={food ? () => setFood(null) : onBack}
      />

      {food === null && (
        <>
          {GROUPS.map((group) => (
            <section key={group.title} aria-label={group.title}>
              <h3 className="text-base font-semibold text-white">{group.title}</h3>
              <p className="mb-2 text-sm text-slate-300">{group.hint}</p>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
                {group.foods.map((item) => (
                  <button key={item.key} type="button" onClick={() => setFood(item)} className="min-h-16 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-left text-sm font-medium text-white transition-colors hover:border-purple-400 hover:bg-purple-500/10">
                    {item.label}
                  </button>
                ))}
              </div>
            </section>
          ))}
          <button type="button" onClick={() => setFood('estimate')} className={`${quiet} w-full justify-start text-left`}>
            Jam, jelly or pickles from my own recipe
          </button>
        </>
      )}

      {food !== null && household.isPending && <div className={`${card} text-center text-slate-300`} role="status">Loading</div>}
      {food !== null && !household.isPending && (altitude === null || changing) && (
        <AltitudeForm start={altitude} suggested={household.data?.suggested_ft ?? null} onSave={saveAltitude} />
      )}
      {food !== null && !household.isPending && altitude !== null && !changing && (
        <>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-300">
            <span className="inline-flex items-center gap-1.5"><Mountain size={16} className="text-purple-300" /> For {altitude} feet</span>
            {mayChange && <button type="button" onClick={() => setChanging(true)} className="min-h-11 px-2 text-purple-300 underline underline-offset-4">Change</button>}
          </div>
          {food === 'estimate' ? <Estimate altitude={altitude} /> : <Guide key={food.key} food={food} altitude={altitude} canLog={isAdult} />}
        </>
      )}
    </section>
  );
}
