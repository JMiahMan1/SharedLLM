import { useState, useEffect, useCallback } from 'react';
import { ShoppingCart, ArrowLeft, Package, Tag } from 'lucide-react';
import { useMutation } from '@tanstack/react-query';
import { api } from '../../services/api';
import { usePreservationAltitude, usePreservationUnits } from './usePreservationStorage';

const cardClass = 'rounded-xl border border-white/10 bg-white/5 p-4';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 min-h-11 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 text-xs transition-colors disabled:opacity-50';

interface PreservationSuppliesResponse {
  categories: Array<{ category: string; category_key: string; match_keywords: string[] }>;
  supplies: Array<{ supply: string; category: string; id: string }>;
}

export function ShoppingTool({ onBack, onAddSupplies }: { onBack: () => void; onAddSupplies: (items: string[]) => void }) {
  const [storedAltitude] = usePreservationAltitude();
  const [units] = usePreservationUnits();

  const [supplies, setSupplies] = useState<PreservationSuppliesResponse['supplies']>([]);
  const [categories, setCategories] = useState<PreservationSuppliesResponse['categories']>([]);
  const [loading, setLoading] = useState(true);
  const [chosen, setChosen] = useState<string[]>([]);

  const fetchSupplies = useMutation({
    mutationFn: () => api.gardenPreservationSupplies() as Promise<PreservationSuppliesResponse | unknown[]>,
    onSuccess: (data) => {
      if (data && !Array.isArray(data) && 'supplies' in data) {
        setSupplies(data.supplies);
        setCategories(data.categories || []);
      } else if (Array.isArray(data)) {
        // Backward compatibility with old format
        const supplyItems = data.filter((item: unknown) => item && typeof item === 'object' && 'supply' in item);
        setSupplies(supplyItems.map((item: unknown) => ({
          supply: (item as Record<string, unknown>).supply as string || '',
          category: (item as Record<string, unknown>).category as string || 'Other',
          id: ((item as Record<string, unknown>).supply as string || '').toLowerCase().replace(/\s+/g, '-'),
        })));
        const categoryItems = data.filter((item: unknown) => item && typeof item === 'object' && 'category' in item && !('supply' in item));
        setCategories(categoryItems.map((item: unknown) => ({
          category: (item as Record<string, unknown>).category as string || '',
          category_key: (item as Record<string, unknown>).category_key as string || '',
          match_keywords: (item as Record<string, unknown>).match_keywords as string[] || [],
        })));
      }
      setLoading(false);
    },
    onError: () => {
      setLoading(false);
      // Error is silent - user can still use the tool
    },
  });

  useEffect(() => {
    fetchSupplies.mutate();
  }, [fetchSupplies]);

  const handleAdd = useCallback(() => {
    if (chosen.length === 0) return;
    onAddSupplies(chosen);
  }, [chosen, onAddSupplies]);

  const toggleSupply = useCallback((supply: string) => {
    setChosen(prev => prev.includes(supply) ? prev.filter(s => s !== supply) : [...prev, supply]);
  }, []);

  return (
    <section className={cardClass} aria-labelledby="shopping-heading">
      <div className="flex items-center justify-between mb-4">
        <h2 id="shopping-heading" className="text-lg font-semibold text-white inline-flex items-center gap-2">
          <ShoppingCart size={20} /> Shopping list
        </h2>
        <button type="button" onClick={onBack} className={`${buttonClass} min-h-11 min-w-11 p-0`} aria-label="Back to preservation tools">
          <ArrowLeft size={18} />
        </button>
      </div>

      <p className="text-xs text-slate-400 mb-4">
        Tap items to add them to your family shopping list.
      </p>

      {loading ? (
        <div className="text-center text-slate-400 py-8">
          Loading supplies…
        </div>
      ) : (
        <div className="space-y-4">
          {categories.map((cat) => (
            <div key={cat.category_key} className="space-y-2">
              <h3 className="text-xs font-semibold text-purple-300 uppercase tracking-wider flex items-center gap-1">
                <Tag size={12} /> {cat.category}
              </h3>
              {supplies
                .filter((s) => s.category === cat.category)
                .map((item) => (
                  <label
                    key={item.id}
                    htmlFor={item.id}
                    className={`flex items-center gap-3 min-h-11 px-2 rounded-lg hover:bg-white/5 text-sm text-slate-200 transition-colors ${
                      chosen.includes(item.supply) ? 'bg-purple-500/10 border border-purple-500/20' : ''
                    }`}
                  >
                    <input
                      id={item.id}
                      type="checkbox"
                      checked={chosen.includes(item.supply)}
                      onChange={() => toggleSupply(item.supply)}
                      className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500 w-5 h-5"
                      aria-label={item.supply}
                    />
                    <span className="flex-1 truncate">{item.supply}</span>
                    {chosen.includes(item.supply) && (
                      <Package size={16} className="text-purple-400 shrink-0" />
                    )}
                  </label>
                ))}
            </div>
          ))}
          {/* Supplies without a matched category */}
          {supplies.filter((s) => !categories.some((c) => c.category === s.category)).map((item) => (
            <label
              key={item.id}
              htmlFor={item.id}
              className={`flex items-center gap-3 min-h-11 px-2 rounded-lg hover:bg-white/5 text-sm text-slate-200 transition-colors ${
                chosen.includes(item.supply) ? 'bg-purple-500/10 border border-purple-500/20' : ''
              }`}
            >
              <input
                id={item.id}
                type="checkbox"
                checked={chosen.includes(item.supply)}
                onChange={() => toggleSupply(item.supply)}
                className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500 w-5 h-5"
                aria-label={item.supply}
              />
              <span className="flex-1 truncate">{item.supply}</span>
              {chosen.includes(item.supply) && (
                <Package size={16} className="text-purple-400 shrink-0" />
              )}
            </label>
          ))}

          {chosen.length > 0 && (
            <button
              type="button"
              onClick={handleAdd}
              className={`${buttonClass} w-full !bg-amber-500 !text-slate-950`}
            >
              <ShoppingCart size={13} /> Add {chosen.length} item{chosen.length === 1 ? '' : 's'} to shopping list
            </button>
          )}

          {chosen.length === 0 && !loading && (
            <p className="text-center text-slate-500 py-4">Select items above to enable the button.</p>
          )}
        </div>
      )}
    </section>
  );
}