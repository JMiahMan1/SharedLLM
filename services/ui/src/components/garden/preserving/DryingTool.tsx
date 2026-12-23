import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Flame } from 'lucide-react';
import { api } from '../../../services/api';
import { Answer, Choice, Problem, Source, ToolHeader } from './parts';
import { card } from './styles';

const FOODS = [['herbs', 'Herbs'], ['fruits', 'Fruit'], ['vegetables', 'Vegetables'], ['meat', 'Meat jerky'], ['poultry', 'Poultry jerky']] as const;
const range = (from: number, to: number) => (from === to ? `${from}` : `${from} to ${to}`);

export function DryingTool({ onBack }: { onBack: () => void }) {
  const [food, setFood] = useState<(typeof FOODS)[number][0]>('herbs');
  const guide = useQuery({ queryKey: ['garden', 'drying', food], queryFn: () => api.gardenDehydrationGuide({ food_type: food }), staleTime: Infinity, retry: 1 });
  const data = guide.data;
  return (
    <section className="space-y-4" aria-labelledby="drying-heading">
      <ToolHeader id="drying-heading" icon={Flame} tool="Drying" title="How warm and how long?" onBack={onBack} />
      <div className={card}><Choice label="What are you drying?" value={food} onChange={setFood} options={FOODS} /></div>
      {guide.isError && <Problem error={guide.error} retry={() => void guide.refetch()} />}
      {data && (
        <>
          {data.preheat_step && (
            <div className="flex items-start gap-3 rounded-2xl border border-amber-500/50 bg-amber-500/10 p-4 text-base leading-relaxed text-amber-200" role="note">
              <AlertTriangle size={20} className="mt-1 shrink-0" /> <p>{data.preheat_step}</p>
            </div>
          )}
          {data.temp_min_f !== null && data.temp_max_f !== null
            ? <Answer title={`${range(data.temp_min_f, data.temp_max_f)} °F`} lines={data.time_min_hours !== null && data.time_max_hours !== null ? [`for ${range(data.time_min_hours, data.time_max_hours)} hours`] : []} />
            : <Answer title="It depends" lines={['Each kind has its own temperature and time. The page below lists them.']} />}
          {data.temp_min_f !== null && <p className={`${card} text-base leading-relaxed text-slate-100`}>{data.condition}</p>}
          <Source>{data.source}</Source>
        </>
      )}
    </section>
  );
}
