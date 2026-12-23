import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Check, Plus, ShoppingCart } from 'lucide-react';
import { api } from '../../../services/api';
import { Problem, ToolHeader } from './parts';
import { card, quiet, strong } from './styles';

export function ShoppingTool({ onBack, onAddSupplies }: { onBack: () => void; onAddSupplies: (items: string[]) => void }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const list = useQuery({ queryKey: ['garden', 'preservation-supplies'], queryFn: () => api.gardenPreservationSupplies(), staleTime: Infinity });
  const supplies = list.data?.supplies ?? [];
  const groups = [...new Set([...(list.data?.categories ?? []).map((c) => c.category), ...supplies.map((s) => s.category)])]
    .map((name) => ({ name, items: supplies.filter((s) => s.category === name).map((s) => s.supply) }))
    .filter((group) => group.items.length > 0);
  const toggle = (item: string) => setChosen(chosen.includes(item) ? chosen.filter((other) => other !== item) : [...chosen, item]);
  return (
    <section className="space-y-4" aria-labelledby="shopping-heading">
      <ToolHeader id="shopping-heading" icon={ShoppingCart} tool="Shopping list" title="What do you still need?" onBack={onBack} />
      {list.isPending && <div className={`${card} text-center text-slate-300`} role="status">Loading</div>}
      {list.isError && <Problem error={list.error} retry={() => void list.refetch()} />}
      {groups.map((group) => (
        <section key={group.name} className={card} aria-label={group.name}>
          <h3 className="mb-2 text-base font-semibold text-white">{group.name}</h3>
          <div className="flex flex-wrap gap-2">
            {group.items.map((item) => (
              <button key={item} type="button" aria-pressed={chosen.includes(item)} onClick={() => toggle(item)} className={`${chosen.includes(item) ? strong : quiet} max-w-full py-2 text-left`}>
                {chosen.includes(item) ? <Check size={16} className="shrink-0" /> : <Plus size={16} className="shrink-0" />} <span className="min-w-0">{item}</span>
              </button>
            ))}
          </div>
        </section>
      ))}
      {chosen.length > 0 && (
        <button type="button" className={`${strong} w-full`} onClick={() => onAddSupplies(chosen)}>
          <ShoppingCart size={18} /> Add {chosen.length} to the shopping list
        </button>
      )}
    </section>
  );
}
