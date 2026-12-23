import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FlaskConical } from 'lucide-react';
import { api } from '../../../services/api';
import { Amount, Answer, Choice, Problem, RemindButton, ToolHeader } from './parts';
import { card, field } from './styles';

const KINDS = [['tincture', 'Tincture'], ['glycerite', 'Glycerite'], ['oxymel', 'Oxymel'], ['oil', 'Infused oil'], ['salve', 'Salve']] as const;
type Kind = (typeof KINDS)[number][0];

const ABOUT: Record<Kind, string> = {
  tincture: 'Herb steeped in strong alcohol.',
  glycerite: 'Herb steeped in vegetable glycerin, without alcohol.',
  oxymel: 'Herb steeped in honey and vinegar.',
  oil: 'Dried herb steeped in oil, for the skin. Not for eating or canning.',
  salve: 'Infused oil made firm with beeswax.',
};

const DAYS = [['14', '2 weeks'], ['28', '4 weeks'], ['42', '6 weeks']] as const;
const OUNCES = [['ounces', 1], ['grams', 28.3495]] as const;
const FLUID = [['fl oz', 1], ['ml', 29.5735]] as const;

/** Asks for one preparation and says it in a cook's words. */
async function recipe(kind: Kind, form: 'dried' | 'fresh', amount: number): Promise<{ title: string; lines: string[] }> {
  const body = { herb: 'herb', herb_form: form, herb_weight_oz: amount };
  if (kind === 'tincture') {
    const r = await api.gardenTinctureRatio(body);
    return { title: `${r.alcohol_volume_fl_oz} fl oz alcohol`, lines: ['such as vodka, 80 proof or stronger', 'Cover the herb completely.'] };
  }
  if (kind === 'glycerite') {
    const r = await api.gardenGlyceriteRatio(body);
    return { title: `${r.glycerin_fl_oz} fl oz glycerin`, lines: [r.water_fl_oz > 0 ? `and ${r.water_fl_oz} fl oz water` : 'and no water: a fresh herb brings its own'] };
  }
  if (kind === 'oxymel') {
    const r = await api.gardenOxymelRatio({ herb: 'herb', honey_fl_oz: amount });
    return { title: `${r.vinegar_fl_oz} fl oz vinegar`, lines: [`with ${r.honey_fl_oz} fl oz honey`] };
  }
  if (kind === 'oil') {
    const r = await api.gardenInfusedOilRatio({ ...body, herb_form: 'dried' });
    return { title: `${r.oil_fl_oz} fl oz oil`, lines: ['Use a herb that is fully dry. Water in the oil lets germs grow.'] };
  }
  const r = await api.gardenSalveRatio({ oil_fl_oz: amount });
  return { title: `${r.beeswax_oz} oz beeswax`, lines: ['Melt it into the warm oil and pour it into tins.'] };
}

export function TincturesOilsTool({ onBack }: { onBack: () => void }) {
  const [kind, setKind] = useState<Kind>('tincture');
  const [form, setForm] = useState<'dried' | 'fresh'>('dried');
  const [amount, setAmount] = useState<number | null>(2);
  const [herb, setHerb] = useState('');
  const [days, setDays] = useState<(typeof DAYS)[number][0]>('28');
  const byHerb = kind === 'tincture' || kind === 'glycerite' || kind === 'oil';
  const choosesForm = kind === 'tincture' || kind === 'glycerite';
  const answer = useQuery({
    queryKey: ['garden', 'preparation', kind, choosesForm ? form : '', amount],
    queryFn: () => recipe(kind, form, amount ?? 0),
    enabled: amount !== null, staleTime: Infinity, retry: 1,
  });
  const change = (next: Kind) => { setKind(next); setAmount(2); };
  const label = kind === 'oxymel' ? 'Honey' : kind === 'salve' ? 'Infused oil' : 'Herb';
  const name = `${herb.trim()} ${KINDS.find(([id]) => id === kind)?.[1] ?? ''}`.trim();
  return (
    <section className="space-y-4" aria-labelledby="tinctures-heading">
      <ToolHeader id="tinctures-heading" icon={FlaskConical} tool="Tinctures and oils" title="How much of each?" onBack={onBack} />
      <div className={`${card} space-y-4`}>
        <Choice label="What are you making?" value={kind} onChange={change} options={KINDS} />
        <p className="text-sm text-slate-300">{ABOUT[kind]}</p>
        {choosesForm && <Choice label="The herb is" value={form} onChange={setForm} options={[['dried', 'Dried'], ['fresh', 'Fresh']]} />}
        <Amount key={kind} id="preparation-amount" label={`${label}, how much?`} start="2" units={byHerb ? OUNCES : FLUID} max={100} onChange={setAmount} />
      </div>
      {answer.isError && <Problem error={answer.error} retry={() => void answer.refetch()} />}
      {amount !== null && answer.data && <Answer {...answer.data} />}
      {kind !== 'salve' && (
        <div className={`${card} space-y-4`}>
          <Choice label="Let it steep, and shake it every day, for" value={days} onChange={setDays} options={DAYS} />
          <div>
            <label htmlFor="preparation-herb" className="mb-1.5 block text-sm text-slate-300">Name of the herb, for the reminder (optional)</label>
            <input id="preparation-herb" maxLength={40} className={`${field} max-w-sm`} value={herb} onChange={(e) => setHerb(e.target.value)} />
          </div>
          <RemindButton
            key={`${name}-${days}`}
            label={`Remind me in ${days} days to strain it`}
            set={() => api.gardenStrainReminder({ name, days: Number(days) })}
            running={`You get a reminder in ${days} days.`}
            failed="The reminder could not be set."
          />
        </div>
      )}
    </section>
  );
}
