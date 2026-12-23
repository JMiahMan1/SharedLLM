import { useState } from 'react';
import {
  Plus, Leaf, X,
  ShieldAlert,
  Scissors, ShoppingCart, HeartPulse,
} from 'lucide-react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'react-hot-toast';
import { api } from '../../services/api';
import { invalidateGarden } from '../../lib/gardenInvalidate';
import type { HerbalBatch, HerbalBatchIn, HerbalBatchPatch } from '../../types/api';

interface HerbCatalogEntry {
  key: string;
  common_name: string;
  scientific_name: string;
  plant_part: string;
  harvest_window?: {
    peak_start_mmdd: string;
    peak_end_mmdd: string;
    description: string;
  };
  preparations?: HerbPreparation[];
}

interface PreparationMethod {
  label: string;
  best_for: string;
  notes: string;
  safety_note: string;
}

interface HerbPreparation {
  method: string;
  label: string;
  steps: string[];
  traditional_uses: string;
  safety: {
    level: string;
    notes: string;
    contraindications: string;
    source: string;
  };
  shelf_life_days: number;
  storage: string;
}

interface HarvestWindow {
  herb_key: string;
  common_name: string;
  status: string;
  part: string;
  peak_start: string;
  peak_end: string;
  description: string;
  days_to_peak: number | null;
}

interface SeedSuggestion {
  key: string;
  common_name: string;
  why: string;
  difficulty: string;
  sowing_notes: string;
  container_friendly: boolean;
  perennial: boolean;
}

interface RemedySuggestion {
  herb_key: string;
  common_name: string;
  preparation: string;
  label: string;
  traditional_uses: string;
  safety: {
    level: string;
    notes: string;
    contraindications: string;
    source: string;
  };
  shelf_life_days: number | null;
  storage: string;
  harvest_window: HarvestWindow;
  source: string;
  steps: string[];
}

export function HerbalPanel({ canEdit }: { canEdit: boolean }) {
  const queryClient = useQueryClient();
  const [subTab, setSubTab] = useState<'batches' | 'guide' | 'harvest' | 'seeds' | 'remedies'>('batches');

  // Batches queries/mutations
  const batchesQuery = useQuery({
    queryKey: ['garden-herbal-batches'],
    queryFn: () => api.gardenListHerbalBatches(),
    staleTime: 60_000,
  });

  const createMutation = useMutation({
    mutationFn: async (body: HerbalBatchIn) => {
      await api.gardenCreateHerbalBatch(body);
    },
    onSuccess: () => {
      invalidateGarden(queryClient, { path: '/herbal-batches' });
      toast.success('Herbal batch created');
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : 'Failed to create herbal batch';
      toast.error(msg);
    },
  });

  const patchMutation = useMutation({
    mutationFn: async ({ batchId, body }: { batchId: string; body: HerbalBatchPatch }) => {
      await api.gardenPatchHerbalBatch(batchId, body);
    },
    onSuccess: () => {
      invalidateGarden(queryClient, { path: '/herbal-batches' });
      toast.success('Herbal batch updated');
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : 'Failed to update herbal batch';
      toast.error(msg);
    },
  });

  const useBatchMutation = useMutation({
    mutationFn: async ({ batchId, qtyUsed }: { batchId: string; qtyUsed: number }) => {
      await api.gardenUseHerbalBatch(batchId, qtyUsed);
    },
    onSuccess: () => {
      invalidateGarden(queryClient, { path: '/herbal-batches' });
      toast.success('Batch used');
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : 'Failed to use batch';
      toast.error(msg);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (batchId: string) => {
      await api.gardenDeleteHerbalBatch(batchId);
    },
    onSuccess: () => {
      invalidateGarden(queryClient, { path: '/herbal-batches' });
      toast.success('Herbal batch deleted');
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : 'Failed to delete herbal batch';
      toast.error(msg);
    },
  });

  // Guide queries
  const catalogQuery = useQuery({
    queryKey: ['garden-herbal-catalog'],
    queryFn: () => api.gardenGetHerbalCatalog(),
    staleTime: 300_000,
  });

  const harvestWindowsQuery = useQuery({
    queryKey: ['garden-herbal-harvest-windows'],
    queryFn: () => api.gardenGetHarvestWindows(),
    staleTime: 60_000,
  });

  const seedSuggestionsQuery = useQuery({
    queryKey: ['garden-herbal-seed-suggestions'],
    queryFn: () => api.gardenGetSeedSuggestions(),
    staleTime: 300_000,
  });

  const preparationMethodsQuery = useQuery({
    queryKey: ['garden-herbal-preparation-methods'],
    queryFn: () => api.gardenGetPreparationMethods(),
    staleTime: 300_000,
  });

  const remediesQuery = useQuery({
    queryKey: ['garden-herbal-remedies'],
    queryFn: () => api.gardenGetRemedySuggestions({ max_results: 20 }),
    staleTime: 60_000,
  });

  const batches = batchesQuery.data ?? [];
  const [addOpen, setAddOpen] = useState(false);
  const [editBatch, setEditBatch] = useState<HerbalBatch | null>(null);
  const [selectedHerb, setSelectedHerb] = useState<HerbCatalogEntry | null>(null);

  const methods = ['tea', 'tincture', 'syrup', 'infused_oil', 'salve', 'oxymel', 'glycerite', 'dried'];

  const handleUse = (batchId: string, qtyUsed = 1) => {
    useBatchMutation.mutate({ batchId, qtyUsed });
  };

  const handleDelete = (batchId: string) => {
    if (window.confirm('Delete this herbal batch?')) {
      deleteMutation.mutate(batchId);
    }
  };

  const renderBatchesTab = () => {
    if (batchesQuery.isLoading) {
      return <div className="text-slate-400 text-center py-8">Loading herbal batches...</div>;
    }

    if (batchesQuery.isError) {
      return (
        <div className="text-center py-8 bg-red-500/10 border border-red-500/20 rounded-xl text-red-300">
          <p className="font-medium">Failed to load herbal batches</p>
          <p className="text-xs text-slate-400 mt-1">
            {batchesQuery.error instanceof Error ? batchesQuery.error.message : 'Unknown error'}
          </p>
          <button
            type="button"
            onClick={() => batchesQuery.refetch()}
            className="mt-4 px-4 py-2 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 text-sm"
          >
            Retry
          </button>
        </div>
      );
    }

    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xl font-semibold text-white">Herbal Batches</h2>
          {canEdit && (
            <button
              type="button"
              onClick={() => setAddOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2 min-h-11 bg-purple-600 hover:bg-purple-500 text-white rounded-xl text-sm font-medium transition-colors"
            >
              <Plus size={16} /> Add Batch
            </button>
          )}
        </div>

        {batches.length === 0 ? (
          <div className="text-center py-12 bg-white/5 border border-white/10 rounded-xl">
            <Leaf size={48} className="mx-auto text-slate-500 mb-4" />
            <p className="text-slate-400">No herbal batches yet</p>
            <p className="text-xs text-slate-500 mt-1">
              Track your dried herbs, teas, tinctures, salves, and other preparations.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {batches.map((batch) => (
              <div
                key={batch.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 py-3 rounded-xl bg-white/5 border border-white/10"
              >
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 mb-1">
                    <span className="font-semibold text-white">{batch.label}</span>
                    <span className="px-2 py-0.5 text-xs rounded bg-green-500/20 text-green-300 border border-green-500/30">
                      {batch.method.replace('_', ' ')}
                    </span>
                    {batch.herb_key && (
                      <span className="text-xs text-slate-400">({batch.herb_key})</span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
                    <span>{batch.qty_remaining.toFixed(2)} / {batch.qty_initial.toFixed(2)} {batch.unit}</span>
                    {batch.storage_location && <span>| {batch.storage_location}</span>}
                    {batch.use_by_date && (
                      <span className={new Date(batch.use_by_date) < new Date() ? 'text-amber-400' : ''}>
                        Use by: {batch.use_by_date}
                      </span>
                    )}
                    {batch.batch_date && <span>Made: {batch.batch_date}</span>}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {canEdit && (
                    <>
                      <button
                        type="button"
                        onClick={() => handleUse(batch.id, 1)}
                        disabled={batch.qty_remaining <= 0}
                        className="px-3 py-1.5 min-h-11 text-xs font-medium rounded-lg bg-green-600/20 text-green-300 hover:bg-green-600/30 border border-green-600/30 disabled:opacity-50"
                      >
                        Use 1
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditBatch(batch)}
                        className="px-3 py-1.5 min-h-11 text-xs font-medium rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(batch.id)}
                        className="px-3 py-1.5 min-h-11 text-xs font-medium rounded-lg bg-red-600/20 text-red-300 hover:bg-red-600/30 border border-red-600/30"
                      >
                        Delete
                      </button>
                    </>
                  )}
                  {!canEdit && batch.qty_remaining > 0 && (
                    <button
                      type="button"
                      onClick={() => handleUse(batch.id, 1)}
                      className="px-3 py-1.5 min-h-11 text-xs font-medium rounded-lg bg-green-600/20 text-green-300 hover:bg-green-600/30 border border-green-600/30"
                    >
                      Use 1
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Add Batch Modal */}
        {addOpen && (
          <AddHerbalBatchModal
            open={addOpen}
            onClose={() => setAddOpen(false)}
            methods={methods}
            onSubmit={createMutation.mutateAsync}
            isPending={createMutation.isPending}
          />
        )}

        {/* Edit Batch Modal */}
        {editBatch && (
          <EditHerbalBatchModal
            batch={editBatch}
            onClose={() => setEditBatch(null)}
            onSubmit={(body) => patchMutation.mutateAsync({ batchId: editBatch.id, body })}
            isPending={patchMutation.isPending}
          />
        )}
      </div>
    );
  };

  const renderGuideTab = () => {
    if (catalogQuery.isLoading) {
      return <div className="text-slate-400 text-center py-8">Loading herbal catalog...</div>;
    }

    if (catalogQuery.isError) {
      return (
        <div className="text-center py-8 bg-red-500/10 border border-red-500/20 rounded-xl text-red-300">
          <p className="font-medium">Failed to load herbal catalog</p>
          <button type="button" onClick={() => catalogQuery.refetch()} className="mt-4 px-4 py-2 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 text-sm">Retry</button>
        </div>
      );
    }

    const catalog = catalogQuery.data;
    const herbs = catalog?.herbs || {};

    return (
      <div className="space-y-4">
        <h2 className="text-xl font-semibold text-white">Herbal Guide</h2>
        <p className="text-sm text-slate-400">Traditional herbal preparations matched to your household's herbs.</p>

        {/* Preparation Methods */}
        {preparationMethodsQuery.data && (
          <div className="bg-white/5 border border-white/10 rounded-xl p-4">
            <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Preparation Methods</h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {Object.entries(preparationMethodsQuery.data).map(([key, method]: [string, PreparationMethod]) => (
                <div key={key} className="p-3 bg-white/5 border border-white/10 rounded-lg">
                  <h4 className="font-medium text-white capitalize">{method.label || key.replace('_', ' ')}</h4>
                  <p className="text-xs text-slate-400 mt-1">{method.best_for}</p>
                  <p className="text-xs text-slate-500 mt-1">{method.notes}</p>
                  <p className="text-[10px] text-amber-400 mt-2">⚠ {method.safety_note}</p>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Herb Catalog */}
        <div className="bg-white/5 border border-white/10 rounded-xl p-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Herb Catalog ({Object.keys(herbs).length})</h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 max-h-96 overflow-y-auto">
            {Object.values(herbs).map((herb: HerbCatalogEntry) => (
              <button
                key={herb.key}
                type="button"
                onClick={() => setSelectedHerb(herb)}
                className="text-left p-3 bg-white/5 border border-white/10 rounded-lg hover:border-purple-500/50 hover:bg-white/10 transition-colors"
              >
                <div className="font-medium text-white">{herb.common_name}</div>
                <div className="text-xs text-slate-400 italic">{herb.scientific_name}</div>
                <div className="text-[10px] text-slate-500 mt-1">Part: {herb.plant_part}</div>
                <div className="text-[10px] text-emerald-400 mt-1">
                  {herb.preparations?.map((p) => p.method).join(', ')}
                </div>
              </button>
            ))}
          </div>
        </div>

        {/* Selected Herb Detail Modal */}
        {selectedHerb && (
          <HerbDetailModal herb={selectedHerb} onClose={() => setSelectedHerb(null)} />
        )}
      </div>
    );
  };

  const renderHarvestTab = () => {
    if (harvestWindowsQuery.isLoading) {
      return <div className="text-slate-400 text-center py-8">Loading harvest windows...</div>;
    }

    const windows = harvestWindowsQuery.data || [];

    return (
      <div className="space-y-4">
        <h2 className="text-xl font-semibold text-white">Harvest Windows</h2>
        <p className="text-sm text-slate-400">Peak harvest timing for each herb (household timezone).</p>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {windows.map((window: HarvestWindow) => {
            const statusColors: Record<string, string> = {
              now: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30',
              approaching: 'bg-amber-500/20 text-amber-300 border-amber-500/30',
              passed: 'bg-slate-500/20 text-slate-300 border-slate-500/30',
              future: 'bg-sky-500/20 text-sky-300 border-sky-500/30',
              never: 'bg-purple-500/20 text-purple-300 border-purple-500/30',
            };
            const statusLabels: Record<string, string> = {
              now: 'In Peak Window',
              approaching: 'Approaching',
              passed: 'Past Peak',
              future: 'Upcoming',
              never: 'No Specific Window',
            };
            return (
              <div key={window.herb_key} className="p-4 bg-white/5 border border-white/10 rounded-xl">
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div>
                    <h3 className="font-semibold text-white">{window.common_name}</h3>
                    <p className="text-xs text-slate-400">{window.part}</p>
                  </div>
                  <span className={`px-2 py-0.5 text-[10px] rounded border shrink-0 ${statusColors[window.status] || ''}`}>
                    {statusLabels[window.status] || window.status}
                  </span>
                </div>
                <div className="space-y-1 text-xs text-slate-300">
                  <div className="flex justify-between"><span>Peak:</span> <span className="text-white">{window.peak_start} – {window.peak_end}</span></div>
                  {window.days_to_peak !== null && window.days_to_peak !== undefined && (
                    <div className="flex justify-between"><span>Days to peak:</span> <span className="text-white">{window.days_to_peak > 0 ? window.days_to_peak : window.days_to_peak === 0 ? 'Today' : Math.abs(window.days_to_peak) + ' days past'}</span></div>
                  )}
                  {window.description && <p className="text-slate-400 mt-2 line-clamp-2">{window.description}</p>}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const renderSeedsTab = () => {
    if (seedSuggestionsQuery.isLoading) {
      return <div className="text-slate-400 text-center py-8">Loading seed suggestions...</div>;
    }

    const suggestions = seedSuggestionsQuery.data || [];

    return (
      <div className="space-y-4">
        <h2 className="text-xl font-semibold text-white">Herb Seed Suggestions</h2>
        <p className="text-sm text-slate-400">Recommended herbs to grow for your household's remedy needs.</p>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {suggestions.map((seed: SeedSuggestion) => (
            <div key={seed.key} className="p-4 bg-white/5 border border-white/10 rounded-xl">
              <div className="flex items-center gap-2 mb-2">
                <h3 className="font-semibold text-white">{seed.common_name}</h3>
                <span className={`px-2 py-0.5 text-[10px] rounded border ${seed.perennial ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/20 text-amber-300 border-amber-500/30'}`}>
                  {seed.perennial ? 'Perennial' : 'Annual'}
                </span>
              </div>
              <p className="text-xs text-slate-400 mb-2">{seed.why}</p>
              <p className="text-[10px] text-slate-500 mb-2">Difficulty: {seed.difficulty}</p>
              <p className="text-[10px] text-slate-500 mb-2">{seed.sowing_notes}</p>
              <div className="flex items-center gap-2 text-[10px]">
                <span className={seed.container_friendly ? 'text-emerald-400' : 'text-slate-500'}>
                  {seed.container_friendly ? '✓' : '✗'} Container friendly
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  };

  const renderRemediesTab = () => {
    if (remediesQuery.isLoading) {
      return <div className="text-slate-400 text-center py-8">Loading remedy suggestions...</div>;
    }

    const suggestions = remediesQuery.data || [];

    return (
      <div className="space-y-4">
        <h2 className="text-xl font-semibold text-white">Remedy Suggestions</h2>
        <p className="text-sm text-slate-400">Traditional preparations matched to your growing herbs and stored batches.</p>

        {suggestions.length === 0 ? (
          <div className="text-center py-12 bg-white/5 border border-white/10 rounded-xl">
            <Leaf size={48} className="mx-auto text-slate-500 mb-4" />
            <p className="text-slate-400">No remedy suggestions yet</p>
            <p className="text-xs text-slate-500 mt-1">
              Grow some herbs or create herbal batches to see personalized suggestions.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {suggestions.map((suggestion: RemedySuggestion, idx: number) => (
              <div key={idx} className="p-4 bg-white/5 border border-white/10 rounded-xl">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                  <div className="flex items-center gap-2">
                    <h3 className="font-semibold text-white">{suggestion.common_name}</h3>
                    <span className="px-2 py-0.5 text-xs rounded bg-green-500/20 text-green-300 border border-green-500/30">
                      {suggestion.preparation.replace('_', ' ')}
                    </span>
                    <span className={`px-2 py-0.5 text-xs rounded border ${
                      suggestion.source === 'growing' ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30' :
                      suggestion.source === 'stored' ? 'bg-amber-500/20 text-amber-300 border-amber-500/30' :
                      'bg-sky-500/20 text-sky-300 border-sky-500/30'
                    }`}>
                      {suggestion.source}
                    </span>
                  </div>
                </div>
                {suggestion.label && <p className="text-sm text-slate-300 mb-2">{suggestion.label}</p>}
                {suggestion.traditional_uses && <p className="text-xs text-slate-400 mb-2">{suggestion.traditional_uses}</p>}
                <div className="grid grid-cols-2 gap-2 text-xs text-slate-400 mb-2">
                  <div><span>Shelf life:</span> <span className="text-white ml-1">{suggestion.shelf_life_days ? suggestion.shelf_life_days + ' days' : 'N/A'}</span></div>
                  <div><span>Storage:</span> <span className="text-white ml-1">{suggestion.storage || 'N/A'}</span></div>
                </div>
                {suggestion.safety && (
                  <details className="group">
                    <summary className="text-xs text-amber-400 cursor-pointer flex items-center gap-1">
                      <ShieldAlert size={10} /> Safety Notes
                    </summary>
                    <div className="mt-2 p-2 bg-amber-500/10 border border-amber-500/20 rounded text-xs text-amber-200 space-y-1">
                      <p><strong>Level:</strong> {suggestion.safety.level}</p>
                      <p><strong>Notes:</strong> {suggestion.safety.notes}</p>
                      <p><strong>Contraindications:</strong> {suggestion.safety.contraindications}</p>
                      <p><strong>Source:</strong> {suggestion.safety.source}</p>
                    </div>
                  </details>
                )}
                {suggestion.harvest_window && (
                  <details className="group mt-2">
                    <summary className="text-xs text-sky-400 cursor-pointer flex items-center gap-1">
                      Harvest Window Status
                    </summary>
                    <div className="mt-2 p-2 bg-sky-500/10 border border-sky-500/20 rounded text-xs text-sky-200 space-y-1">
                      <p><strong>Status:</strong> {suggestion.harvest_window.status}</p>
                      <p><strong>Part:</strong> {suggestion.harvest_window.part}</p>
                      <p><strong>Peak:</strong> {suggestion.harvest_window.peak_start} – {suggestion.harvest_window.peak_end}</p>
                      {suggestion.harvest_window.days_to_peak !== null && (
                        <p><strong>Days to peak:</strong> {suggestion.harvest_window.days_to_peak > 0 ? suggestion.harvest_window.days_to_peak : 'Today'}</p>
                      )}
                    </div>
                  </details>
                )}
                {suggestion.steps && suggestion.steps.length > 0 && (
                  <details className="group mt-2">
                    <summary className="text-xs text-emerald-400 cursor-pointer flex items-center gap-1">
                      <Scissors size={10} /> Steps
                    </summary>
                    <ol className="mt-2 space-y-1 text-xs text-slate-300 list-decimal list-inside">
                      {suggestion.steps.map((step: string, si: number) => (
                        <li key={si}>{step}</li>
                      ))}
                    </ol>
                  </details>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  };

  // Loading state for initial batches query
  if (batchesQuery.isLoading) {
    return <div className="text-slate-400 text-center py-8">Loading herbal data...</div>;
  }

  return (
    <div className="space-y-4">
      {/* Sub-tabs */}
      <div className="flex flex-wrap gap-2 mb-4">
        {[
          { id: 'batches', label: 'Batches', icon: <Leaf className="text-green-400" /> },
          { id: 'guide', label: 'Guide', icon: <Leaf size={16} /> },
          { id: 'harvest', label: 'Harvest Windows', icon: <Scissors size={16} /> },
          { id: 'seeds', label: 'Seed Suggestions', icon: <ShoppingCart size={16} /> },
          { id: 'remedies', label: 'Remedy Suggestions', icon: <HeartPulse size={16} /> },
        ].map((tab): React.ReactElement => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setSubTab(tab.id as 'batches' | 'guide' | 'harvest' | 'seeds' | 'remedies')}
            className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-10 rounded-lg text-xs font-medium transition-all ${
              subTab === tab.id
                ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                : 'bg-white/5 text-slate-300 hover:bg-white/10'
            }`}
          >
            {tab.icon} {tab.label}
          </button>
        ))}
      </div>

      {subTab === 'batches' && renderBatchesTab()}
      {subTab === 'guide' && renderGuideTab()}
      {subTab === 'harvest' && renderHarvestTab()}
      {subTab === 'seeds' && renderSeedsTab()}
      {subTab === 'remedies' && renderRemediesTab()}
    </div>
  );
}

/* Add Herbal Batch Modal */
function AddHerbalBatchModal({
  open,
  onClose,
  methods,
  onSubmit,
  isPending,
}: {
  open: boolean;
  onClose: () => void;
  methods: string[];
  onSubmit: (body: HerbalBatchIn) => Promise<void>;
  isPending: boolean;
}) {
  const [label, setLabel] = useState('');
  const [method, setMethod] = useState(methods[0]);
  const [batchDate, setBatchDate] = useState(new Date().toISOString().split('T')[0]);
  const [qtyInitial, setQtyInitial] = useState('');
  const [qtyRemaining, setQtyRemaining] = useState('');
  const [unit, setUnit] = useState('');
  const [storageLocation, setStorageLocation] = useState('');
  const [useByDate, setUseByDate] = useState('');
  const [notes, setNotes] = useState('');
  const [herbKey, setHerbKey] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await onSubmit({
      label: label.trim(),
      method,
      batch_date: batchDate || undefined,
      qty_initial: Number(qtyInitial),
      qty_remaining: qtyRemaining ? Number(qtyRemaining) : undefined,
      unit: unit.trim(),
      storage_location: storageLocation.trim() || undefined,
      use_by_date: useByDate || undefined,
      notes: notes.trim() || undefined,
      herb_key: herbKey.trim() || undefined,
    });
    onClose();
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Add Herbal Batch" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Add Herbal Batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="herbal-label" className="block text-xs text-slate-400 mb-1">Label <span className="text-red-400">*</span></label>
            <input id="herbal-label" value={label} onChange={(e) => setLabel(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          <div>
            <label htmlFor="herbal-method" className="block text-xs text-slate-400 mb-1">Method <span className="text-red-400">*</span></label>
            <select id="herbal-method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              {methods.map((m) => <option key={m} value={m}>{m.replace('_', ' ')}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="herbal-herb-key" className="block text-xs text-slate-400 mb-1">Herb Key (optional)</label>
            <input id="herbal-herb-key" value={herbKey} onChange={(e) => setHerbKey(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" placeholder="e.g., chamomile, lavender" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-batch-date" className="block text-xs text-slate-400 mb-1">Batch Date</label>
              <input id="herbal-batch-date" type="date" value={batchDate} onChange={(e) => setBatchDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-qty-initial" className="block text-xs text-slate-400 mb-1">Qty Initial <span className="text-red-400">*</span></label>
              <input id="herbal-qty-initial" type="number" step="0.01" min="0.01" value={qtyInitial} onChange={(e) => setQtyInitial(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-qty-remaining" className="block text-xs text-slate-400 mb-1">Qty Remaining (optional)</label>
              <input id="herbal-qty-remaining" type="number" step="0.01" min="0" value={qtyRemaining} onChange={(e) => setQtyRemaining(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-unit" className="block text-xs text-slate-400 mb-1">Unit <span className="text-red-400">*</span></label>
              <input id="herbal-unit" value={unit} onChange={(e) => setUnit(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required placeholder="cups, ml, oz, jars" />
            </div>
          </div>
          <div>
            <label htmlFor="herbal-storage" className="block text-xs text-slate-400 mb-1">Storage Location (optional)</label>
            <input id="herbal-storage" value={storageLocation} onChange={(e) => setStorageLocation(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-use-by" className="block text-xs text-slate-400 mb-1">Use By Date (optional)</label>
            <input id="herbal-use-by" type="date" value={useByDate} onChange={(e) => setUseByDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-notes" className="block text-xs text-slate-400 mb-1">Notes (optional)</label>
            <textarea id="herbal-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div className="flex gap-3">
            <button type="button" onClick={onClose} className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10">Cancel</button>
            <button type="submit" disabled={isPending} className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50">{isPending ? 'Creating...' : 'Create'}</button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* Edit Herbal Batch Modal */
function EditHerbalBatchModal({
  batch,
  onClose,
  onSubmit,
  isPending,
}: {
  batch: HerbalBatch;
  onClose: () => void;
  onSubmit: (body: HerbalBatchPatch) => Promise<void>;
  isPending: boolean;
}) {
  const methods = ['tea', 'tincture', 'syrup', 'infused_oil', 'salve', 'oxymel', 'glycerite', 'dried'];
  const [label, setLabel] = useState(batch.label);
  const [method, setMethod] = useState(batch.method);
  const [batchDate, setBatchDate] = useState(batch.batch_date);
  const [qtyInitial, setQtyInitial] = useState(String(batch.qty_initial));
  const [qtyRemaining, setQtyRemaining] = useState(String(batch.qty_remaining));
  const [unit, setUnit] = useState(batch.unit);
  const [storageLocation, setStorageLocation] = useState(batch.storage_location || '');
  const [useByDate, setUseByDate] = useState(batch.use_by_date || '');
  const [notes, setNotes] = useState(batch.notes || '');
  const [herbKey, setHerbKey] = useState(batch.herb_key || '');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: HerbalBatchPatch = {
      label: label.trim() || undefined,
      method: method || undefined,
      batch_date: batchDate || undefined,
      qty_initial: Number(qtyInitial),
      qty_remaining: qtyRemaining ? Number(qtyRemaining) : undefined,
      unit: unit.trim() || undefined,
      storage_location: storageLocation.trim() || undefined,
      use_by_date: useByDate || undefined,
      notes: notes.trim() || undefined,
      herb_key: herbKey.trim() || undefined,
    };
    await onSubmit(body);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Edit Herbal Batch" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Edit Herbal Batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="herbal-edit-label" className="block text-xs text-slate-400 mb-1">Label <span className="text-red-400">*</span></label>
            <input id="herbal-edit-label" value={label} onChange={(e) => setLabel(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          <div>
            <label htmlFor="herbal-edit-method" className="block text-xs text-slate-400 mb-1">Method <span className="text-red-400">*</span></label>
            <select id="herbal-edit-method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              {methods.map((m) => <option key={m} value={m}>{m.replace('_', ' ')}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="herbal-edit-herb-key" className="block text-xs text-slate-400 mb-1">Herb Key (optional)</label>
            <input id="herbal-edit-herb-key" value={herbKey} onChange={(e) => setHerbKey(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" placeholder="e.g., chamomile, lavender" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-edit-batch-date" className="block text-xs text-slate-400 mb-1">Batch Date</label>
              <input id="herbal-edit-batch-date" type="date" value={batchDate} onChange={(e) => setBatchDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-edit-qty-initial" className="block text-xs text-slate-400 mb-1">Qty Initial <span className="text-red-400">*</span></label>
              <input id="herbal-edit-qty-initial" type="number" step="0.01" min="0.01" value={qtyInitial} onChange={(e) => setQtyInitial(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-edit-qty-remaining" className="block text-xs text-slate-400 mb-1">Qty Remaining (optional)</label>
              <input id="herbal-edit-qty-remaining" type="number" step="0.01" min="0" value={qtyRemaining} onChange={(e) => setQtyRemaining(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-edit-unit" className="block text-xs text-slate-400 mb-1">Unit <span className="text-red-400">*</span></label>
              <input id="herbal-edit-unit" value={unit} onChange={(e) => setUnit(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div>
            <label htmlFor="herbal-edit-storage" className="block text-xs text-slate-400 mb-1">Storage Location (optional)</label>
            <input id="herbal-edit-storage" value={storageLocation} onChange={(e) => setStorageLocation(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-edit-use-by" className="block text-xs text-slate-400 mb-1">Use By Date (optional)</label>
            <input id="herbal-edit-use-by" type="date" value={useByDate} onChange={(e) => setUseByDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-edit-notes" className="block text-xs text-slate-400 mb-1">Notes (optional)</label>
            <textarea id="herbal-edit-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div className="flex gap-3">
            <button type="button" onClick={onClose} className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10">Cancel</button>
            <button type="submit" disabled={isPending} className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50">{isPending ? 'Saving...' : 'Save'}</button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* Herb Detail Modal */
function HerbDetailModal({ herb, onClose }: { herb: HerbCatalogEntry; onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={herb.common_name} className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-2xl max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">{herb.common_name}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={20} />
          </button>
        </div>
        <div className="space-y-4">
          <p className="text-sm text-slate-400 italic">{herb.scientific_name}</p>
          <p className="text-sm text-slate-300"><strong>Plant part:</strong> {herb.plant_part}</p>
          {herb.harvest_window && (
            <div className="p-3 bg-white/5 border border-white/10 rounded-lg">
              <h4 className="text-xs font-semibold text-slate-500 mb-1 uppercase tracking-wider">Harvest Window</h4>
              <p className="text-sm text-slate-300">Peak: {herb.harvest_window.peak_start_mmdd} – {herb.harvest_window.peak_end_mmdd}</p>
              <p className="text-xs text-slate-400 mt-1">{herb.harvest_window.description}</p>
            </div>
          )}
          <h4 className="text-sm font-semibold text-slate-300 mb-2">Traditional Preparations</h4>
          <div className="space-y-3">
            {herb.preparations?.map((prep: HerbPreparation, idx: number) => (
              <div key={idx} className="p-3 bg-white/5 border border-white/10 rounded-lg">
                <div className="flex items-center justify-between mb-2">
                  <h5 className="font-medium text-white capitalize">{prep.label || prep.method.replace('_', ' ')}</h5>
                  <span className="px-2 py-0.5 text-xs rounded bg-purple-500/20 text-purple-300 border border-purple-500/30">
                    {prep.method}
                  </span>
                </div>
                <p className="text-xs text-slate-400 mb-2">{prep.traditional_uses}</p>
                <details className="group">
                  <summary className="text-xs text-emerald-400 cursor-pointer flex items-center gap-1">
                    <Scissors size={10} /> Steps
                  </summary>
                  <ol className="mt-2 space-y-1 text-xs text-slate-300 list-decimal list-inside">
                    {prep.steps?.map((step: string, si: number) => (
                      <li key={si}>{step}</li>
                    ))}
                  </ol>
                </details>
                <details className="group mt-2">
                  <summary className="text-xs text-amber-400 cursor-pointer flex items-center gap-1">
                    <ShieldAlert size={10} /> Safety
                  </summary>
                  <div className="mt-2 p-2 bg-amber-500/10 border border-amber-500/20 rounded text-xs text-amber-200 space-y-1">
                    <p><strong>Level:</strong> {prep.safety?.level}</p>
                    <p><strong>Notes:</strong> {prep.safety?.notes}</p>
                    <p><strong>Contraindications:</strong> {prep.safety?.contraindications}</p>
                    <p><strong>Source:</strong> {prep.safety?.source}</p>
                  </div>
                </details>
                <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-400">
                  <div><span><strong>Shelf life:</strong></span> <span className="text-white ml-1">{prep.shelf_life_days} days</span></div>
                  <div><span><strong>Storage:</strong></span> <span className="text-white ml-1">{prep.storage}</span></div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}