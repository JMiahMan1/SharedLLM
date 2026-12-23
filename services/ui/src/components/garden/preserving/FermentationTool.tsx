import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Waves } from 'lucide-react';
import { api } from '../../../services/api';
import { kitchen } from './measures';
import { Amount, Answer, Choice, Problem, Source, ToolHeader } from './parts';
import { card } from './styles';

type Recipe = 'sauerkraut' | 'dill_pickles';
const GRAMS_PER_POUND = 453.592;

export function FermentationTool({ onBack }: { onBack: () => void }) {
  const [recipe, setRecipe] = useState<Recipe>('sauerkraut');
  const [pounds, setPounds] = useState<number | null>(5);
  const kraut = recipe === 'sauerkraut';
  const vegetable = kraut ? 'cabbage' : 'cucumber';
  const brine = useQuery({
    queryKey: ['garden', 'brine', recipe, pounds],
    queryFn: () => api.gardenBrineCalculator({ vegetable, brine_strength: recipe, vegetable_weight_g: (pounds ?? 0) * GRAMS_PER_POUND }),
    enabled: pounds !== null, staleTime: Infinity, retry: 1,
  });
  const data = pounds === null ? undefined : brine.data;
  return (
    <section className="space-y-4" aria-labelledby="fermentation-heading">
      <ToolHeader id="fermentation-heading" icon={Waves} tool="Fermentation" title="How much salt?" onBack={onBack} />
      <div className={`${card} space-y-4`}>
        <Choice label="What are you making?" value={recipe} onChange={setRecipe} options={[['sauerkraut', 'Sauerkraut'], ['dill_pickles', 'Dill pickles']]} />
        <Amount id="ferment-weight" label={kraut ? 'Weight of the cabbage' : 'Weight of the cucumbers'} start="5" units={[['pounds', 1], ['grams', GRAMS_PER_POUND]]} max={100} onChange={setPounds} />
      </div>
      {brine.isError && <Problem error={brine.error} retry={() => void brine.refetch()} />}
      {data && (
        <>
          <Answer
            title={data.salt_tbsp !== null ? kitchen(data.salt_tbsp, 'tablespoon', 'tablespoons') : kitchen(data.salt_cups ?? 0, 'cup', 'cups')}
            lines={[
              `canning or pickling salt (${Math.round(data.salt_g)} grams)`,
              ...(data.vinegar_cups !== null ? [`${kitchen(data.vinegar_cups, 'cup', 'cups')} vinegar, 5 percent`, `${kitchen(data.water_cups, 'cup', 'cups')} water`] : []),
            ]}
          />
          <p className="text-sm text-slate-300">
            Weigh the salt if you can. {kraut ? 'Keep the cabbage under its own juice the whole time.' : 'Keep the cucumbers under the brine the whole time.'}
          </p>
          <Source>{`${data.source} https://nchfp.uga.edu/how/ferment/recipes/${kraut ? 'sauerkraut' : 'dill-pickles'}/`}</Source>
        </>
      )}
    </section>
  );
}
