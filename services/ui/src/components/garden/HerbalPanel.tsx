import { useState, useEffect, useMemo } from 'react';
import {
  Plus, Leaf, X,
  ShieldAlert,
  Scissors,
  Search, ChevronDown,
  RotateCcw,
  MoreHorizontal,
  Calendar,
  Droplets,
} from 'lucide-react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'react-hot-toast';
import { api } from '../../services/api';
import { invalidateGarden } from '../../lib/gardenInvalidate';
import type { HerbalBatch, HerbalBatchIn, HerbalBatchPatch } from '../../types/api';
import { herbIllustrations, DefaultHerbIllustration } from '../../lib/herbIllustrations';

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

interface UndoState {
  batchId: string;
  previousQtyRemaining: number;
  qtyUsed: number;
  timestamp: number;
}

/** Per-preparation calm colors (not traffic light) */
const PREP_COLORS: Record<string, string> = {
  tea: '#34d399',           // emerald-400
  tincture: '#60a5fa',      // blue-400
  syrup: '#fbbf24',         // amber-400
  infused_oil: '#f472b6',   // pink-400
  salve: '#a78bfa',         // violet-400
  oxymel: '#fb923c',        // orange-400
  glycerite: '#22d3ee',     // cyan-400
  dried: '#84cc16',         // lime-400
};

/** Hook to detect if we're on a wide screen (tablet/desktop) */
function useWideScreen(): boolean {
  const [isWide, setIsWide] = useState(false);
  useEffect(() => {
    const check = () => setIsWide(window.innerWidth >= 768);
    check();
    window.addEventListener('resize', check);
    return () => window.removeEventListener('resize', check);
  }, []);
  return isWide;
}

/** Hook for reduced motion preference */
function useReducedMotion(): boolean {
  // Initialize state with the current match to avoid synchronous setState in effect
  const [reduced, setReduced] = useState(() => {
    if (typeof window !== 'undefined') {
      return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    }
    return false;
  });
  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const handler = (e: MediaQueryListEvent) => setReduced(e.matches);
    media.addEventListener('change', handler);
    return () => media.removeEventListener('change', handler);
  }, []);
  return reduced;
}

/** Format date for humans: "15 June 2026" */
function formatDateHuman(dateStr: string): string {
  const d = new Date(dateStr + 'T00:00:00');
  if (Number.isNaN(d.getTime())) return dateStr;
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
}

/** Format date range for humans: "15 June to 15 August" */
function formatDateRangeHuman(startMmdd: string, endMmdd: string): string {
  const year = new Date().getFullYear();
  const start = new Date(`${year}-${startMmdd}T00:00:00`);
  const end = new Date(`${year}-${endMmdd}T00:00:00`);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return `${startMmdd} - ${endMmdd}`;
  const startStr = start.toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
  const endStr = end.toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
  return `${startStr} to ${endStr}`;
}

/** Format days left for humans: "Ready now", "23 days left" */
function formatDaysLeftHuman(days: number | null | undefined): string {
  if (days === null || days === undefined) return '';
  if (days <= 0) return 'Ready now';
  if (days === 1) return '1 day left';
  return `${days} days left`;
}

export function HerbalPanel({ canEdit }: { canEdit: boolean }) {
  const queryClient = useQueryClient();
  // The herb the user picked, if any. The right column falls back to the first
  // ready herb so a desktop never opens onto an empty "select an herb" box;
  // closing the panel keeps it closed until something is picked again.
  const [pickedHerb, setPickedHerb] = useState<HerbCatalogEntry | null>(null);
  const [autoClosed, setAutoClosed] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [showMakeBatch, setShowMakeBatch] = useState<string | null>(null);
  const [undoState, setUndoState] = useState<UndoState | null>(null);
  const isWide = useWideScreen();
  const reducedMotion = useReducedMotion();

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

  const remediesQuery = useQuery({
    queryKey: ['garden-herbal-remedies'],
    queryFn: () => api.gardenGetRemedySuggestions({ max_results: 50 }),
    staleTime: 60_000,
  });

  const batches = batchesQuery.data ?? [];
  const [addOpen, setAddOpen] = useState(false);
  const [editBatch, setEditBatch] = useState<HerbalBatch | null>(null);

  const methods = ['tea', 'tincture', 'syrup', 'infused_oil', 'salve', 'oxymel', 'glycerite', 'dried'];

  const handleUse = (batchId: string, qtyUsed = 1) => {
    const batch = batches.find(b => b.id === batchId);
    if (!batch) return;
    // Store undo state before mutation
    setUndoState({
      batchId,
      previousQtyRemaining: batch.qty_remaining,
      qtyUsed,
      timestamp: Date.now(),
    });
    useBatchMutation.mutate({ batchId, qtyUsed });
  };

  const handleUndo = () => {
    if (!undoState) return;
    // Optimistically restore previous quantity
    queryClient.setQueryData(['garden-herbal-batches'], (old: HerbalBatch[] | undefined) => {
      if (!old) return old;
      return old.map(b => b.id === undoState.batchId
        ? { ...b, qty_remaining: undoState.previousQtyRemaining }
        : b
      );
    });
    // Actually revert on server by patching
    patchMutation.mutate({
      batchId: undoState.batchId,
      body: { qty_remaining: undoState.previousQtyRemaining },
    });
    setUndoState(null);
    toast.success('Undone');
  };

  const handleDelete = (batchId: string) => {
    if (window.confirm('Delete this herbal batch?')) {
      deleteMutation.mutate(batchId);
    }
  };

  // Clear undo state after 10 seconds
  useEffect(() => {
    if (!undoState) return;
    const timer = setTimeout(() => setUndoState(null), 10_000);
    return () => clearTimeout(timer);
  }, [undoState]);

  // Filter harvest windows: only show "now" and "approaching" (ready to pick now)
  const readyToPick = (harvestWindowsQuery.data || []).filter(w => 
    w.status === 'now' || w.status === 'approaching'
  ).sort((a, b) => {
    const aDays = a.days_to_peak ?? 999;
    const bDays = b.days_to_peak ?? 999;
    return aDays - bDays;
  });

  // Get batches with remaining quantity
  const activeBatches = batches.filter(b => b.qty_remaining > 0);

  // Filter herbs by search query
  const catalog = catalogQuery.data;
  const allHerbs = catalog?.herbs || {};
  const seedSuggestions = (seedSuggestionsQuery.data || []) as Array<{
    key: string; common_name: string; why: string; difficulty?: string; sowing_notes?: string;
    container_friendly?: boolean; perennial?: boolean;
  }>;
  const remedySuggestions = (remediesQuery.data || []) as Array<{
    herb_key: string; common_name: string; preparation: string; label: string; traditional_uses: string;
    source?: string;
  }>;
  const seedByKey = new Map(seedSuggestions.map((s) => [s.key, s]));
  const remediesByHerb = new Map<string, typeof remedySuggestions>();
  for (const r of remedySuggestions) {
    const arr = remediesByHerb.get(r.herb_key) || [];
    arr.push(r);
    remediesByHerb.set(r.herb_key, arr);
  }
  const q = searchQuery.toLowerCase().trim();
  const filteredHerbs = Object.values(allHerbs).filter((herb) => {
    if (!q) return true;
    const seed = seedByKey.get(herb.key);
    const remedies = remediesByHerb.get(herb.key) || [];
    return (
      herb.common_name.toLowerCase().includes(q) ||
      herb.key.toLowerCase().includes(q) ||
      herb.scientific_name.toLowerCase().includes(q) ||
      (seed?.why || '').toLowerCase().includes(q) ||
      (seed?.sowing_notes || '').toLowerCase().includes(q) ||
      remedies.some((r) => (r.label || '').toLowerCase().includes(q) || (r.traditional_uses || '').toLowerCase().includes(q) || (r.preparation || '').toLowerCase().includes(q))
    );
  });

  // Desktop auto-opens the first ready herb so the right column is never an
  // empty "select an herb" box; derived during render, not set in an effect.
  const firstReadyHerb = (isWide && readyToPick.length > 0)
    ? (allHerbs[readyToPick[0].herb_key] ?? null)
    : null;
  const selectedHerb = pickedHerb ?? (autoClosed ? null : firstReadyHerb);

  // Loading state for initial batches query
  if (batchesQuery.isLoading) {
    return <div className="text-sm text-slate-400 text-center py-8">Loading herbal data...</div>;
  }

  return (
    <div className="space-y-6">
      {/* Header with search */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-xl font-semibold text-white">Herbal</h2>
          <p className="text-sm text-slate-400">Track harvests, batches, and learn preparations.</p>
        </div>
        <div className="relative max-w-xs w-full">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
          <input
            type="search"
            placeholder="Search herbs..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full px-10 py-2 min-h-11 bg-white/5 border border-white/10 rounded-xl text-white placeholder-slate-500 text-sm"
            aria-label="Search herbs"
          />
        </div>
      </div>

      {/* Undo toast */}
      {undoState && (
        <div className="flex items-center justify-between p-3 bg-amber-500/10 border border-amber-500/30 rounded-xl animate-fade-up" role="alert">
          <span className="text-amber-300 text-sm">Used {undoState.qtyUsed} from a batch</span>
          <button
            type="button"
            onClick={handleUndo}
            className="px-3 py-1.5 min-h-11 text-sm font-medium rounded-lg bg-amber-500 text-slate-950 hover:bg-amber-400 transition-colors"
          >
            <RotateCcw size={14} className="inline-block mr-1" /> Undo
          </button>
        </div>
      )}

      {/* Main content: responsive layout */}
      {isWide ? (
        // Tablet/Desktop: two-column layout
        <div className="grid grid-cols-12 gap-6">
          {/* Left column: list sections */}
          <div className="col-span-12 lg:col-span-7 space-y-6">
            <HarvestSection
              readyToPick={readyToPick}
              allHerbs={allHerbs}
              onSelectHerb={setPickedHerb}
            />
            <ShelfSection
              activeBatches={activeBatches}
              readyToPick={readyToPick}
              canEdit={canEdit}
              onUse={handleUse}
              onEdit={setEditBatch}
              onDelete={handleDelete}
              onMakeBatch={(herbKey) => { setShowMakeBatch(herbKey); setAddOpen(true); }}
              onAddBatch={() => { setShowMakeBatch(null); setAddOpen(true); }}
            />
            <LearnSection
              filteredHerbs={filteredHerbs}
              catalogQuery={catalogQuery}
              onSelectHerb={setPickedHerb}
            />
          </div>
          {/* Right column: detail panel */}
          <div className="col-span-12 lg:col-span-5">
            {selectedHerb ? (
              <HerbDetailPanel
                herb={selectedHerb}
                onClose={() => { setPickedHerb(null); setAutoClosed(true); }}
                reducedMotion={reducedMotion}
                seedSuggestion={seedByKey.get(selectedHerb.key)}
                remedies={remediesByHerb.get(selectedHerb.key) || []}
              />
            ) : (
              <div className="h-full min-h-[400px] flex flex-col items-center justify-center bg-white/5 border border-white/10 rounded-xl p-6 text-center">
                <Leaf size={48} className="text-slate-500 mb-4" />
                <p className="text-slate-400">Select an herb or batch to see details</p>
                <p className="text-xs text-slate-500 mt-1">Tap any item in the list</p>
              </div>
            )}
          </div>
        </div>
      ) : (
        // Phone: single column stacking
        <div className="space-y-6">
          <HarvestSection
            readyToPick={readyToPick}
            allHerbs={allHerbs}
            onSelectHerb={setPickedHerb}
          />
          <ShelfSection
            activeBatches={activeBatches}
            readyToPick={readyToPick}
            canEdit={canEdit}
            onUse={handleUse}
            onEdit={setEditBatch}
            onDelete={handleDelete}
            onMakeBatch={(herbKey) => { setShowMakeBatch(herbKey); setAddOpen(true); }}
            onAddBatch={() => { setShowMakeBatch(null); setAddOpen(true); }}
          />
          <LearnSection
            filteredHerbs={filteredHerbs}
            catalogQuery={catalogQuery}
            onSelectHerb={setPickedHerb}
          />
          {/* Selected Herb Detail Modal (phone only) */}
          {selectedHerb && (
            <HerbDetailModal
              herb={selectedHerb}
              onClose={() => { setPickedHerb(null); setAutoClosed(true); }}
              reducedMotion={reducedMotion}
              seedSuggestion={seedByKey.get(selectedHerb.key)}
              remedies={remediesByHerb.get(selectedHerb.key) || []}
            />
          )}
        </div>
      )}

      {/* Add Batch Modal */}
      {addOpen && (
        <AddHerbalBatchModal
          open={addOpen}
          onClose={() => { setAddOpen(false); setShowMakeBatch(null); }}
          methods={methods}
          onSubmit={createMutation.mutateAsync as (body: HerbalBatchIn) => Promise<void>}
          isPending={createMutation.isPending}
          preselectedHerbKey={showMakeBatch}
          onHerbSelected={() => setShowMakeBatch(null)}
          reducedMotion={reducedMotion}
          allHerbs={allHerbs}
        />
      )}

      {/* Edit Batch Modal */}
      {editBatch && (
        <EditHerbalBatchModal
          allHerbs={allHerbs}
          batch={editBatch}
          onClose={() => setEditBatch(null)}
          onSubmit={(body: HerbalBatchPatch) => patchMutation.mutateAsync({ batchId: editBatch.id, body })}
          isPending={patchMutation.isPending}
          reducedMotion={reducedMotion}
        />
      )}
    </div>
  );
}

/* ========================= Section Components ========================= */

function HarvestSection({
  readyToPick,
  allHerbs,
  onSelectHerb,
}: {
  readyToPick: Array<{
    herb_key: string;
    common_name: string;
    part: string;
    peak_start: string;
    peak_end: string;
    days_to_peak: number | null;
    status: string;
  }>;
  allHerbs: Record<string, HerbCatalogEntry>;
  onSelectHerb: (herb: HerbCatalogEntry) => void;
}) {
  return (
    <section aria-labelledby="ready-heading" className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 id="ready-heading" className="text-lg font-semibold text-white flex items-center gap-2">
          <Leaf size={18} className="text-emerald-400" />
          Ready to pick now
        </h3>
        {readyToPick.length > 0 && (
          <span className="text-xs px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400">
            {readyToPick.length} herb{readyToPick.length !== 1 ? 's' : ''}
          </span>
        )}
      </div>

      {readyToPick.length === 0 ? (
        <div className="text-center py-8 bg-white/5 border border-white/10 rounded-xl">
          <Leaf size={48} className="mx-auto text-slate-500 mb-4" />
          <p className="text-slate-400">Nothing ready to harvest right now</p>
          <p className="text-xs text-slate-500 mt-1">
            Check back when your herbs reach their peak window.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {readyToPick.map((window) => {
            const statusColors: Record<string, string> = {
              now: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30',
              approaching: 'bg-amber-500/20 text-amber-300 border-amber-500/30',
            };
            const statusLabels: Record<string, string> = {
              now: 'Ready now',
              approaching: 'Almost ready',
            };
            return (
              <button
                key={window.herb_key}
                type="button"
                data-testid="herb-card"
                onClick={() => {
                  const herb = allHerbs[window.herb_key];
                  if (herb) onSelectHerb(herb);
                }}
                className="text-left p-4 bg-white/5 border border-white/10 rounded-xl hover:border-purple-500/50 hover:bg-white/10 transition-colors min-h-[120px]"
              >
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div className="flex items-center gap-3 min-w-0">
                    <HerbPicture herbKey={window.herb_key} />
                    <div className="min-w-0">
                      <h4 className="font-semibold text-white">{window.common_name}</h4>
                      <p className="text-sm text-slate-400">{window.part}</p>
                    </div>
                  </div>
                  <span data-testid="peak-badge" className={`px-2 py-0.5 text-xs rounded border shrink-0 whitespace-nowrap ${statusColors[window.status] || ''}`}>
                    {statusLabels[window.status] || window.status}
                  </span>
                </div>
                <div className="space-y-1 text-sm text-slate-300">
                  <div className="flex justify-between gap-2">
                    <span>Peak:</span>
                    <span className="text-white text-right">{formatDateRangeHuman(window.peak_start, window.peak_end)}</span>
                  </div>
                  {window.days_to_peak !== null && window.days_to_peak !== undefined && (
                    <div className="flex justify-end gap-2">
                      <span className="text-white font-medium">
                        {formatDaysLeftHuman(window.days_to_peak)}
                      </span>
                    </div>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}

function ShelfSection({
  activeBatches,
  readyToPick,
  canEdit,
  onUse,
  onEdit,
  onDelete,
  onMakeBatch,
  onAddBatch,
}: {
  activeBatches: HerbalBatch[];
  readyToPick: Array<{ herb_key: string; common_name: string }>;
  canEdit: boolean;
  onUse: (batchId: string, qtyUsed: number) => void;
  onEdit: (batch: HerbalBatch) => void;
  onDelete: (batchId: string) => void;
  onMakeBatch: (herbKey: string) => void;
  onAddBatch: () => void;
}) {
  return (
    <section aria-labelledby="shelf-heading" className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 id="shelf-heading" className="text-lg font-semibold text-white flex items-center gap-2">
          <Leaf size={18} className="text-purple-400" />
          On the shelf
        </h3>
        {canEdit && (
          <button
            type="button"
            onClick={onAddBatch}
            className="inline-flex items-center gap-2 px-3 py-2 min-h-11 bg-purple-600 hover:bg-purple-500 text-white rounded-xl text-sm font-medium transition-colors"
          >
            <Plus size={14} /> Make a batch
          </button>
        )}
      </div>

      {activeBatches.length === 0 ? (
        <div className="text-center py-10 px-4 bg-white/5 border border-white/10 rounded-xl">
          <Leaf size={48} className="mx-auto text-slate-500 mb-4" />
          <p className="text-slate-200 text-lg font-medium">Your shelf is empty</p>
          <p className="text-sm text-slate-400 mt-1 mb-5 max-w-md mx-auto">
            Pick something ready now and make your first batch. We&rsquo;ll fill in the details so you can save it quickly.
          </p>
          {canEdit && (
            <button
              type="button"
              onClick={() => onMakeBatch(readyToPick[0]?.herb_key || '')}
              className="inline-flex items-center gap-2 px-4 py-2.5 min-h-11 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl text-sm font-semibold transition-colors mb-4"
            >
              <Plus size={16} /> Make your first batch
            </button>
          )}
          {readyToPick.length > 0 && (
            <div className="space-y-2 mt-2">
              <p className="text-xs text-slate-400">Ready to pick this month:</p>
              <div className="flex flex-wrap gap-2 justify-center">
                {readyToPick.map((window) => (
                  <button
                    key={window.herb_key}
                    type="button"
                    onClick={() => onMakeBatch(window.herb_key)}
                    className="px-3 py-2 text-sm font-medium rounded-lg bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25 border border-emerald-500/30 min-h-11"
                    style={{ fontSize: '1rem' }}
                  >
                    {window.common_name}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {activeBatches.map((batch) => (
            <BatchJarCard
              key={batch.id}
              batch={batch}
              canEdit={canEdit}
              onUse={onUse}
              onEdit={onEdit}
              onDelete={onDelete}
            />
          ))}
        </div>
      )}
    </section>
  );
}

function LearnSection({
  filteredHerbs,
  catalogQuery,
  onSelectHerb,
}: {
  filteredHerbs: HerbCatalogEntry[];
  catalogQuery: ReturnType<typeof useQuery>;
  onSelectHerb: (herb: HerbCatalogEntry) => void;
}) {
  return (
    <section aria-labelledby="learn-heading" className="space-y-4">
      <h3 id="learn-heading" className="text-lg font-semibold text-white flex items-center gap-2">
        <Leaf size={18} className="text-sky-400" />
        Learn
      </h3>

      {catalogQuery.isLoading ? (
        <div className="text-slate-400 text-center py-8 text-base">Loading herbal guide...</div>
      ) : catalogQuery.isError ? (
        <div className="text-center py-8 bg-red-500/10 border border-red-500/20 rounded-xl text-red-300">
          <p className="font-medium text-base">Failed to load herbal guide</p>
          <button type="button" onClick={() => catalogQuery.refetch()} className="mt-4 px-4 py-2 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 text-sm">Retry</button>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {filteredHerbs.map((herb: HerbCatalogEntry) => (
            <HerbGuideCard
              key={herb.key}
              herb={herb}
              onClick={() => onSelectHerb(herb)}
            />
          ))}
        </div>
      )}
    </section>
  );
}

/* ========================= Batch Jar Card ========================= */

function BatchJarCard({
  batch,
  canEdit,
  onUse,
  onEdit,
  onDelete,
}: {
  batch: HerbalBatch;
  canEdit: boolean;
  onUse: (batchId: string, qtyUsed: number) => void;
  onEdit: (batch: HerbalBatch) => void;
  onDelete: (batchId: string) => void;
}) {
  const percentRemaining = batch.qty_initial > 0 ? (batch.qty_remaining / batch.qty_initial) * 100 : 0;
  // The use-by date alone carries urgency: amber in the last 30 days, red
  // after it has passed. The jar colour never changes with the amount.
  const useByDaysLeft = batch.use_by_date
    ? Math.ceil((new Date(`${batch.use_by_date}T00:00:00`).getTime() - new Date().setHours(0, 0, 0, 0)) / 86_400_000)
    : null;
  const useByClass = useByDaysLeft === null
    ? 'text-slate-300'
    : useByDaysLeft < 0
      ? 'text-red-400 font-medium'
      : useByDaysLeft <= 30
        ? 'text-amber-400 font-medium'
        : 'text-slate-300';
  const prepColor = PREP_COLORS[batch.method] || '#34d399';
  // A forwardRef component is an object, not callable: render it as JSX.
  const Illustration = (batch.herb_key && herbIllustrations[batch.herb_key]) || DefaultHerbIllustration;
  const [showMore, setShowMore] = useState(false);
  const [showOwn, setShowOwn] = useState(false);
  const [ownQty, setOwnQty] = useState('');

  // Quick use amounts that fit the unit and what is left: 1, half, all.
  const quickAmounts = useMemo(() => {
    const amounts: Array<{ label: string; qty: number }> = [];
    const remaining = batch.qty_remaining;
    if (remaining >= 1) amounts.push({ label: 'Use 1', qty: 1 });
    if (remaining > 1) amounts.push({ label: `Use half`, qty: Math.max(1, Math.floor(remaining / 2)) });
    if (remaining > 1) amounts.push({ label: 'Use all', qty: remaining });
    return amounts;
  }, [batch.qty_remaining]);

  const applyOwnAmount = () => {
    const qty = Number(ownQty);
    if (Number.isFinite(qty) && qty > 0) {
      onUse(batch.id, Math.min(qty, batch.qty_remaining));
    }
    setShowOwn(false);
    setOwnQty('');
  };

  return (
    <div data-testid="batch-card" className="flex flex-col sm:flex-row sm:items-start gap-4 px-4 py-3 rounded-xl bg-white/5 border border-white/10">
      {/* Jar visual - clipped, level rises from bottom, calm prep color */}
      <div className="flex-shrink-0 w-16 h-24 relative" aria-hidden="true">
        {/* Jar outline (clips the fill) */}
        <div data-testid="jar" className="absolute inset-0 overflow-hidden rounded-lg bg-white/5 border border-white/20">
          {/* Fill level - clipped by jar outline, rises from bottom */}
          <div
            data-testid="jar-fill"
            className="absolute bottom-0 left-0 right-0 rounded-b-lg transition-all duration-500"
            style={{
              height: `${percentRemaining}%`,
              background: `linear-gradient(to top, ${prepColor}CC, ${prepColor}66)`,
            }}
          />
        </div>
        {/* Jar neck */}
        <div className="absolute top-1 left-1/2 -translate-x-1/2 w-5 h-3 bg-white/10 border border-white/20 border-b-0 rounded-t" />
        {/* Lid */}
        <div className="absolute top-[-3px] left-1/2 -translate-x-1/2 w-7 h-1.5 bg-slate-600 border border-slate-500 rounded-t" />
        {/* Herb illustration on jar label area */}
        {batch.herb_key && (
          <div className="absolute bottom-2 left-1/2 -translate-x-1/2 w-6 h-6 text-white">
            <Illustration size={24} />
          </div>
        )}
      </div>

      {/* Batch info */}
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <span className="font-semibold text-white truncate text-base">{batch.label}</span>
          <span className="px-2 py-0.5 text-xs rounded border shrink-0"
            style={{
              backgroundColor: `${prepColor}33`,
              color: prepColor,
              borderColor: `${prepColor}80`,
            }}>
            {batch.method.replace('_', ' ')}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-300">
          <span className="text-white">{batch.qty_remaining.toFixed(batch.qty_remaining % 1 === 0 ? 0 : 1)} / {batch.qty_initial.toFixed(batch.qty_initial % 1 === 0 ? 0 : 1)} {batch.unit}</span>
          {batch.storage_location && <span>| {batch.storage_location}</span>}
          {batch.use_by_date && (
            <span className={useByClass}>
              <Calendar size={12} className="inline mr-1" /> Use by {formatDateHuman(batch.use_by_date)}
            </span>
          )}
          {batch.batch_date && (
            <span><Droplets size={12} className="inline mr-1" /> Made {formatDateHuman(batch.batch_date)}</span>
          )}
        </div>
        {/* Quick use amounts: 1, half, all, plus an own amount */}
        <div className="flex items-center gap-2 mt-2 flex-wrap">
          {quickAmounts.map((a) => (
            <button
              key={a.qty}
              type="button"
              onClick={() => onUse(batch.id, a.qty)}
              className="px-3 py-1.5 min-h-11 text-sm font-medium rounded-lg border transition-colors"
              style={{
                backgroundColor: `${prepColor}33`,
                color: prepColor,
                borderColor: `${prepColor}80`,
              }}
              aria-label={`${a.label} ${batch.unit}`}
            >
              {a.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setShowOwn((v) => !v)}
            aria-expanded={showOwn}
            className="px-3 py-1.5 min-h-11 text-sm font-medium rounded-lg border border-white/10 bg-white/5 text-slate-300 hover:bg-white/10 transition-colors"
          >
            Own amount...
          </button>
          {showOwn && (
            <form
              onSubmit={(e) => { e.preventDefault(); applyOwnAmount(); }}
              className="flex items-center gap-2"
            >
              <input
                type="number"
                inputMode="decimal"
                min="0"
                step="0.5"
                max={batch.qty_remaining}
                value={ownQty}
                onChange={(e) => setOwnQty(e.target.value)}
                placeholder={`Max ${batch.qty_remaining}`}
                aria-label={`Own amount of ${batch.label} (${batch.unit}, at most ${batch.qty_remaining})`}
                className="w-24 px-2 py-1.5 min-h-11 text-sm bg-white/5 border border-white/10 rounded-lg text-white placeholder-slate-500"
              />
              <button
                type="submit"
                className="px-3 py-1.5 min-h-11 text-sm font-medium rounded-lg border transition-colors"
                style={{
                  backgroundColor: `${prepColor}33`,
                  color: prepColor,
                  borderColor: `${prepColor}80`,
                }}
              >
                Use
              </button>
            </form>
          )}
        </div>
      </div>

      {/* Edit and Delete live behind the More menu; Use stays the loudest action */}
      {canEdit && (
        <div className="flex items-start shrink-0 relative">
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowMore(!showMore)}
              className="p-2 min-h-11 min-w-11 rounded-lg bg-white/5 text-slate-400 hover:bg-white/10 hover:text-white border border-white/10 transition-colors"
              aria-label="More options"
              aria-expanded={showMore}
            >
              <MoreHorizontal size={18} />
            </button>
            {showMore && (
              <>
                <div className="fixed inset-0 z-10" onClick={() => setShowMore(false)} />
                <div className="absolute right-0 top-full mt-1 z-20 bg-slate-900 border border-white/20 rounded-lg shadow-lg py-1 min-w-[140px] animate-fade-up">
                  <button
                    type="button"
                    onClick={() => { onEdit(batch); setShowMore(false); }}
                    className="w-full px-4 py-2 min-h-11 text-left text-sm text-slate-300 hover:bg-white/10 transition-colors"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (window.confirm('Delete this herbal batch? This cannot be undone.')) {
                        onDelete(batch.id);
                      }
                      setShowMore(false);
                    }}
                    className="w-full px-4 py-2 min-h-11 text-left text-sm text-red-300 hover:bg-red-500/10 transition-colors"
                  >
                    Delete
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/* ========================= Herb Guide Card ========================= */

function HerbGuideCard({
  herb,
  onClick,
}: {
  herb: HerbCatalogEntry;
  onClick: () => void;
}) {
  const Illustration = (herb.key && herbIllustrations[herb.key]) || DefaultHerbIllustration;
  return (
    <button
      type="button"
      onClick={onClick}
      className="text-left p-4 bg-white/5 border border-white/10 rounded-xl hover:border-purple-500/50 hover:bg-white/10 transition-colors h-full min-h-[160px] relative"
    >
      <div className="flex items-start gap-3">
        <div className="flex-shrink-0 w-12 h-12 text-emerald-300">
          <Illustration size={44} />
        </div>
        <div className="flex-1 min-w-0">
          <div className="font-semibold text-white text-base">{herb.common_name}</div>
          <div className="text-sm text-slate-400 italic">{herb.scientific_name}</div>
          <div className="text-sm text-slate-500 mt-1">Part: {herb.plant_part}</div>
          {herb.harvest_window && (
            <div className="text-xs text-emerald-400 mt-1">
              Peak: {formatDateRangeHuman(herb.harvest_window.peak_start_mmdd, herb.harvest_window.peak_end_mmdd)}
            </div>
          )}
          <div className="text-xs text-sky-400 mt-2">
            {herb.preparations?.map((p) => p.method.replace('_', ' ')).join(', ')}
          </div>
        </div>
      </div>
      <ChevronDown className="absolute bottom-3 right-3 text-slate-500" size={16} />
    </button>
  );
}

/* ========================= Herb Detail Panel (Tablet/Desktop) ========================= */

function HerbDetailPanel({
  herb,
  onClose,
  reducedMotion,
  seedSuggestion,
  remedies,
}: {
  herb: HerbCatalogEntry;
  onClose: () => void;
  reducedMotion: boolean;
  seedSuggestion?: { key: string; common_name: string; why: string; difficulty?: string; sowing_notes?: string; container_friendly?: boolean; perennial?: boolean };
  remedies: Array<{ herb_key: string; common_name: string; preparation: string; label: string; traditional_uses: string; source?: string }>;
}) {
  const Illustration = (herb.key && herbIllustrations[herb.key]) || DefaultHerbIllustration;
  
  // Helper to format source as named link
  const formatSource = (source: string | undefined) => {
    if (!source || source === 'Traditional use, no published source') return null;
    if (source.includes('ema.europa.eu')) return { name: 'European Medicines Agency', url: source };
    if (source.includes('nccih.nih.gov')) return { name: 'NCCIH', url: source };
    if (source.includes('nchfp.uga.edu')) return { name: 'National Center for Home Food Preservation', url: source };
    if (source.startsWith('http')) return { name: 'Source', url: source };
    return { name: source, url: null };
  };
  
  // Escape closes the detail view, the same way every other panel in the app does.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div data-testid="herb-detail" className="h-full bg-white/5 border border-white/10 rounded-xl p-4 overflow-y-auto">
      <div className="flex justify-between items-center mb-4 sticky top-0 bg-white/5 border-b border-white/10 px-4 py-2 z-10">
        <div className="flex items-center gap-3">
          <div className="w-14 h-14 rounded-lg bg-white/5 flex items-center justify-center">
            <Illustration size={44} className="text-emerald-300" />
          </div>
          <h2 className="text-lg font-bold text-white truncate">{herb.common_name}</h2>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
          <X size={20} />
        </button>
      </div>
      <div className="space-y-5">
        <p className="text-sm text-slate-400 italic">{herb.scientific_name}</p>
        <p className="text-sm text-slate-300"><strong>Plant part:</strong> {herb.plant_part}</p>
        {herb.harvest_window && (
          <div className="p-4 bg-white/5 border border-white/10 rounded-lg">
            <h4 className="text-sm font-semibold text-slate-300 mb-2">Harvest Window</h4>
            <p className="text-base text-slate-300">Peak: {formatDateRangeHuman(herb.harvest_window.peak_start_mmdd, herb.harvest_window.peak_end_mmdd)}</p>
            <p className="text-sm text-slate-400 mt-1">{herb.harvest_window.description}</p>
          </div>
        )}
        <h4 className="text-base font-semibold text-slate-300 mb-3">Traditional Preparations</h4>
        <div className="space-y-4">
          {herb.preparations?.map((prep: HerbPreparation, idx: number) => (
            <div key={idx} className="p-4 bg-white/5 border border-white/10 rounded-lg">
              <div className="flex items-center justify-between mb-3">
                <h5 className="font-medium text-white text-base capitalize">{prep.label || prep.method.replace('_', ' ')}</h5>
                <span className="px-2 py-1 text-sm rounded border"
                  style={{
                    backgroundColor: `${PREP_COLORS[prep.method] || '#34d399'}33`,
                    color: PREP_COLORS[prep.method] || '#34d399',
                    borderColor: `${PREP_COLORS[prep.method] || '#34d399'}80`,
                  }}>
                  {prep.method.replace('_', ' ')}
                </span>
              </div>
              <p className="text-sm text-slate-400 mb-3">{prep.traditional_uses}</p>
              <details className="group" open={!reducedMotion}>
                <summary className="text-sm text-emerald-400 cursor-pointer flex items-center gap-2">
                  <Scissors size={14} /> Steps
                </summary>
                <ol className="mt-3 space-y-2 text-sm text-slate-300 list-decimal list-inside pl-4">
                  {prep.steps?.map((step: string, si: number) => (
                    <li key={si} className="leading-relaxed">{step}</li>
                  ))}
                </ol>
              </details>
              <details className="group mt-3" open={!reducedMotion}>
                <summary className="text-sm text-amber-400 cursor-pointer flex items-center gap-2">
                  <ShieldAlert size={14} /> Good to know
                </summary>
                <div className="mt-3 p-3 bg-amber-500/10 border border-amber-500/20 rounded text-sm text-amber-200 space-y-2">
                  <SafetyText safety={prep.safety} />
                  {(() => {
                    const src = formatSource(prep.safety?.source);
                    return src ? (
                      <p className="pt-2 border-t border-amber-500/20">
                        <strong>Source:</strong> {src.url ? (
                          <a href={src.url} target="_blank" rel="noreferrer" className="text-sky-300 underline underline-offset-2 ml-2">{src.name}</a>
                        ) : (
                          <span className="ml-2">{src.name}</span>
                        )}
                      </p>
                    ) : null;
                  })()}
                </div>
              </details>
              <div className="mt-3 grid grid-cols-2 gap-3 text-sm text-slate-400">
                <div><span><strong>Shelf life:</strong></span> <span className="text-white ml-2">{prep.shelf_life_days} days</span></div>
                <div><span><strong>Storage:</strong></span> <span className="text-white ml-2">{prep.storage}</span></div>
              </div>
            </div>
          ))}
        </div>

        {(seedSuggestion || remedies.length > 0) && (
          <div className="space-y-3 pt-3 border-t border-white/10">
            {seedSuggestion && (
              <div className="p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                <h4 className="text-base font-semibold text-emerald-300 mb-2">Seed suggestion</h4>
                <p className="text-sm text-slate-200">{seedSuggestion.why}</p>
                {seedSuggestion.sowing_notes && <p className="text-sm text-slate-400 mt-2"><strong>Sowing:</strong> {seedSuggestion.sowing_notes}</p>}
                <div className="flex flex-wrap gap-2 mt-3 text-sm text-slate-300">
                  {seedSuggestion.difficulty && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">Difficulty: {seedSuggestion.difficulty}</span>}
                  {typeof seedSuggestion.container_friendly === 'boolean' && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">{seedSuggestion.container_friendly ? 'Container friendly' : 'Needs garden space'}</span>}
                  {typeof seedSuggestion.perennial === 'boolean' && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">{seedSuggestion.perennial ? 'Perennial' : 'Annual/biennial'}</span>}
                </div>
              </div>
            )}
            {remedies.length > 0 && (
              <div className="p-4 bg-sky-500/10 border border-sky-500/20 rounded-lg">
                <h4 className="text-base font-semibold text-sky-300 mb-3">Remedy ideas for this herb</h4>
                <div className="space-y-3">
                  {remedies.slice(0, 4).map((r, i) => (
                    <div key={`${r.herb_key}-${r.preparation}-${i}`} className="text-sm text-slate-200">
                      <span className="font-medium text-white">{r.label}</span>
                      <span className="text-slate-400 ml-2">| {r.preparation.replace('_', ' ')}</span>
                      {r.traditional_uses && <p className="text-slate-400 mt-1">{r.traditional_uses}</p>}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/* ========================= Herb Detail Modal (Phone) ========================= */

function HerbDetailModal({
  herb,
  onClose,
  reducedMotion,
  seedSuggestion,
  remedies,
}: {
  herb: HerbCatalogEntry;
  onClose: () => void;
  reducedMotion: boolean;
  seedSuggestion?: { key: string; common_name: string; why: string; difficulty?: string; sowing_notes?: string; container_friendly?: boolean; perennial?: boolean };
  remedies: Array<{ herb_key: string; common_name: string; preparation: string; label: string; traditional_uses: string; source?: string }>;
}) {
  const Illustration = (herb.key && herbIllustrations[herb.key]) || DefaultHerbIllustration;
  
  // Helper to format source as named link
  const formatSource = (source: string | undefined) => {
    if (!source || source === 'Traditional use, no published source') return null;
    if (source.includes('ema.europa.eu')) return { name: 'European Medicines Agency', url: source };
    if (source.includes('nccih.nih.gov')) return { name: 'NCCIH', url: source };
    if (source.includes('nchfp.uga.edu')) return { name: 'National Center for Home Food Preservation', url: source };
    if (source.startsWith('http')) return { name: 'Source', url: source };
    return { name: source, url: null };
  };
  
  // Escape closes the detail view, the same way every other panel in the app does.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div data-testid="herb-detail" className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={herb.common_name} className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-2xl max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <div className="flex items-center gap-3 flex-1">
            <div className="w-12 h-12 rounded-lg bg-white/5 flex items-center justify-center flex-shrink-0">
              <Illustration size={40} className="text-emerald-300" />
            </div>
            <h2 className="text-lg font-bold text-white truncate">{herb.common_name}</h2>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white flex-shrink-0">
            <X size={20} />
          </button>
        </div>
        <div className="space-y-5">
          <p className="text-sm text-slate-400 italic">{herb.scientific_name}</p>
          <p className="text-sm text-slate-300"><strong>Plant part:</strong> {herb.plant_part}</p>
          {herb.harvest_window && (
            <div className="p-4 bg-white/5 border border-white/10 rounded-lg">
              <h4 className="text-sm font-semibold text-slate-300 mb-2">Harvest Window</h4>
              <p className="text-base text-slate-300">Peak: {formatDateRangeHuman(herb.harvest_window.peak_start_mmdd, herb.harvest_window.peak_end_mmdd)}</p>
              <p className="text-sm text-slate-400 mt-1">{herb.harvest_window.description}</p>
            </div>
          )}
          <h4 className="text-base font-semibold text-slate-300 mb-3">Traditional Preparations</h4>
          <div className="space-y-4">
            {herb.preparations?.map((prep: HerbPreparation, idx: number) => (
              <div key={idx} className="p-4 bg-white/5 border border-white/10 rounded-lg">
                <div className="flex items-center justify-between mb-3">
                  <h5 className="font-medium text-white text-base capitalize">{prep.label || prep.method.replace('_', ' ')}</h5>
                  <span className="px-2 py-1 text-sm rounded border"
                    style={{
                      backgroundColor: `${PREP_COLORS[prep.method] || '#34d399'}33`,
                      color: PREP_COLORS[prep.method] || '#34d399',
                      borderColor: `${PREP_COLORS[prep.method] || '#34d399'}80`,
                    }}>
                    {prep.method.replace('_', ' ')}
                  </span>
                </div>
                <p className="text-sm text-slate-400 mb-3">{prep.traditional_uses}</p>
                <details className="group" open={!reducedMotion}>
                  <summary className="text-sm text-emerald-400 cursor-pointer flex items-center gap-2">
                    <Scissors size={14} /> Steps
                  </summary>
                  <ol className="mt-3 space-y-2 text-sm text-slate-300 list-decimal list-inside pl-4">
                    {prep.steps?.map((step: string, si: number) => (
                      <li key={si} className="leading-relaxed">{step}</li>
                    ))}
                  </ol>
                </details>
                <details className="group mt-3" open={!reducedMotion}>
                  <summary className="text-sm text-amber-400 cursor-pointer flex items-center gap-2">
                    <ShieldAlert size={14} /> Good to know
                  </summary>
                  <div className="mt-3 p-3 bg-amber-500/10 border border-amber-500/20 rounded text-sm text-amber-200 space-y-2">
                    <SafetyText safety={prep.safety} />
                    {(() => {
                      const src = formatSource(prep.safety?.source);
                      return src ? (
                        <p className="pt-2 border-t border-amber-500/20">
                          <strong>Source:</strong> {src.url ? (
                            <a href={src.url} target="_blank" rel="noreferrer" className="text-sky-300 underline underline-offset-2 ml-2">{src.name}</a>
                          ) : (
                            <span className="ml-2">{src.name}</span>
                          )}
                        </p>
                      ) : null;
                    })()}
                  </div>
                </details>
                <div className="mt-3 grid grid-cols-2 gap-3 text-sm text-slate-400">
                  <div><span><strong>Shelf life:</strong></span> <span className="text-white ml-2">{prep.shelf_life_days} days</span></div>
                  <div><span><strong>Storage:</strong></span> <span className="text-white ml-2">{prep.storage}</span></div>
                </div>
              </div>
            ))}
          </div>

          {(seedSuggestion || remedies.length > 0) && (
            <div className="space-y-3 pt-3 border-t border-white/10">
              {seedSuggestion && (
                <div className="p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                  <h4 className="text-base font-semibold text-emerald-300 mb-2">Seed suggestion</h4>
                  <p className="text-sm text-slate-200">{seedSuggestion.why}</p>
                  {seedSuggestion.sowing_notes && <p className="text-sm text-slate-400 mt-2"><strong>Sowing:</strong> {seedSuggestion.sowing_notes}</p>}
                  <div className="flex flex-wrap gap-2 mt-3 text-sm text-slate-300">
                    {seedSuggestion.difficulty && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">Difficulty: {seedSuggestion.difficulty}</span>}
                    {typeof seedSuggestion.container_friendly === 'boolean' && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">{seedSuggestion.container_friendly ? 'Container friendly' : 'Needs garden space'}</span>}
                    {typeof seedSuggestion.perennial === 'boolean' && <span className="px-3 py-1 rounded bg-white/5 border border-white/10">{seedSuggestion.perennial ? 'Perennial' : 'Annual/biennial'}</span>}
                  </div>
                </div>
              )}
              {remedies.length > 0 && (
                <div className="p-4 bg-sky-500/10 border border-sky-500/20 rounded-lg">
                  <h4 className="text-base font-semibold text-sky-300 mb-3">Remedy ideas for this herb</h4>
                  <div className="space-y-3">
                    {remedies.slice(0, 4).map((r, i) => (
                      <div key={`${r.herb_key}-${r.preparation}-${i}`} className="text-sm text-slate-200">
                        <span className="font-medium text-white">{r.label}</span>
                        <span className="text-slate-400 ml-2">| {r.preparation.replace('_', ' ')}</span>
                        {r.traditional_uses && <p className="text-slate-400 mt-1">{r.traditional_uses}</p>}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

const methodName = (method: string) => {
  const words = method.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
};

function HerbPicture({ herbKey }: { herbKey: string }) {
  const Illustration = herbIllustrations[herbKey] || DefaultHerbIllustration;
  return <Illustration size={40} className="shrink-0 text-emerald-300" />;
}

/** The note as its own sentence, then who should ask a doctor first. */
function SafetyText({ safety }: { safety: HerbPreparation['safety'] | undefined }) {
  const note = safety?.notes?.trim();
  const caution = safety?.contraindications?.trim();
  const hasCaution = !!caution && !/^none\b/i.test(caution);
  return (
    <>
      {note && <p>{note}</p>}
      {hasCaution && <p><strong>Ask your doctor first:</strong> {caution}</p>}
      {!note && !hasCaution && <p>No cautions are recorded for this preparation.</p>}
    </>
  );
}

/* ========================= Add Herbal Batch Modal ========================= */

function AddHerbalBatchModal({
  open,
  onClose,
  methods,
  onSubmit,
  isPending,
  preselectedHerbKey,
  onHerbSelected,
  reducedMotion,
  allHerbs,
}: {
  open: boolean;
  onClose: () => void;
  methods: string[];
  onSubmit: (body: HerbalBatchIn) => Promise<void>;
  isPending: boolean;
  preselectedHerbKey?: string | null;
  onHerbSelected?: () => void;
  reducedMotion: boolean;
  allHerbs: Record<string, HerbCatalogEntry>;
}) {
  const preselectedHerb = preselectedHerbKey ? allHerbs[preselectedHerbKey] : undefined;
  const defaultPrep = preselectedHerb?.preparations?.[0];
  const defaultMethod = defaultPrep?.method && methods.includes(defaultPrep.method) ? defaultPrep.method : methods[0];
  const prepLabel = defaultPrep?.label || defaultPrep?.method.replace(/_/g, ' ') || '';
  const defaultLabel = preselectedHerb
    ? (prepLabel.toLowerCase().includes(preselectedHerb.common_name.toLowerCase()) ? prepLabel : `${preselectedHerb.common_name} ${prepLabel}`.trim())
    : '';
  const defaultUnit = defaultMethod === 'tea' ? 'cups'
    : defaultMethod === 'tincture' ? 'bottles'
    : defaultMethod === 'syrup' ? 'jars'
    : defaultMethod === 'infused_oil' ? 'jars'
    : defaultMethod === 'salve' ? 'tins'
    : defaultMethod === 'oxymel' ? 'jars'
    : defaultMethod === 'glycerite' ? 'bottles'
    : defaultMethod === 'dried' ? 'grams'
    : 'jars';
  const defaultQty = defaultMethod === 'dried' ? '50' : '1';
  const defaultUseBy = (() => {
    const days = defaultPrep?.shelf_life_days;
    if (!days) return '';
    const d = new Date();
    d.setDate(d.getDate() + days);
    return d.toISOString().split('T')[0];
  })();

  const [label, setLabel] = useState(defaultLabel);
  const [method, setMethod] = useState(defaultMethod);
  const [batchDate, setBatchDate] = useState(new Date().toISOString().split('T')[0]);
  const [qtyInitial, setQtyInitial] = useState(defaultQty);
  const [qtyRemaining, setQtyRemaining] = useState('');
  const [unit, setUnit] = useState(defaultUnit);
  const [storageLocation, setStorageLocation] = useState(defaultPrep?.storage || '');
  const [useByDate, setUseByDate] = useState(defaultUseBy);
  const [notes, setNotes] = useState('');
  const [herbKey, setHerbKey] = useState(preselectedHerbKey || '');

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
    if (onHerbSelected) onHerbSelected();
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Make a batch" className={`bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto ${reducedMotion ? '' : 'animate-fade-up'}`} onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Make a batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="herbal-label" className="block text-sm text-slate-300 mb-1">Label <span className="text-red-400">*</span></label>
            <input id="herbal-label" value={label} onChange={(e) => setLabel(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          <div>
            <label htmlFor="herbal-method" className="block text-sm text-slate-300 mb-1">Method <span className="text-red-400">*</span></label>
            <select id="herbal-method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              {methods.map((m) => <option key={m} value={m}>{methodName(m)}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="herbal-herb-key" className="block text-sm text-slate-300 mb-1">Herb (optional)</label>
            <select id="herbal-herb-key" value={herbKey} onChange={(e) => setHerbKey(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Another herb or a mix</option>
              {herbKey && !allHerbs[herbKey] && <option value={herbKey}>{herbKey.replace(/_/g, ' ')}</option>}
              {Object.values(allHerbs).map((h) => <option key={h.key} value={h.key}>{h.common_name}</option>)}
            </select>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-batch-date" className="block text-sm text-slate-300 mb-1">Made on</label>
              <input id="herbal-batch-date" type="date" value={batchDate} onChange={(e) => setBatchDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-qty-initial" className="block text-sm text-slate-300 mb-1">Amount made <span className="text-red-400">*</span></label>
              <input id="herbal-qty-initial" type="number" step="0.01" min="0.01" value={qtyInitial} onChange={(e) => setQtyInitial(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-qty-remaining" className="block text-sm text-slate-300 mb-1">Amount left (optional)</label>
              <input id="herbal-qty-remaining" type="number" step="0.01" min="0" value={qtyRemaining} onChange={(e) => setQtyRemaining(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-unit" className="block text-sm text-slate-300 mb-1">Unit <span className="text-red-400">*</span></label>
              <input id="herbal-unit" value={unit} onChange={(e) => setUnit(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required placeholder="cups, ml, oz, jars" />
            </div>
          </div>
          <div>
            <label htmlFor="herbal-storage" className="block text-sm text-slate-300 mb-1">Where it is kept (optional)</label>
            <input id="herbal-storage" value={storageLocation} onChange={(e) => setStorageLocation(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-use-by" className="block text-sm text-slate-300 mb-1">Use by (optional)</label>
            <input id="herbal-use-by" type="date" value={useByDate} onChange={(e) => setUseByDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-notes" className="block text-sm text-slate-300 mb-1">Notes (optional)</label>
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

/* ========================= Edit Herbal Batch Modal ========================= */

function EditHerbalBatchModal({
  batch,
  onClose,
  onSubmit,
  isPending,
  reducedMotion,
  allHerbs,
}: {
  batch: HerbalBatch;
  onClose: () => void;
  onSubmit: (body: HerbalBatchPatch) => Promise<void>;
  isPending: boolean;
  reducedMotion: boolean;
  allHerbs: Record<string, HerbCatalogEntry>;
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
      <div role="dialog" aria-modal="true" aria-label="Edit batch" className={`bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto ${reducedMotion ? '' : 'animate-fade-up'}`} onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Edit batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="herbal-edit-label" className="block text-sm text-slate-300 mb-1">Label <span className="text-red-400">*</span></label>
            <input id="herbal-edit-label" value={label} onChange={(e) => setLabel(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          <div>
            <label htmlFor="herbal-edit-method" className="block text-sm text-slate-300 mb-1">Method <span className="text-red-400">*</span></label>
            <select id="herbal-edit-method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              {methods.map((m) => <option key={m} value={m}>{methodName(m)}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="herbal-edit-herb-key" className="block text-sm text-slate-300 mb-1">Herb (optional)</label>
            <select id="herbal-edit-herb-key" value={herbKey} onChange={(e) => setHerbKey(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Another herb or a mix</option>
              {herbKey && !allHerbs[herbKey] && <option value={herbKey}>{herbKey.replace(/_/g, ' ')}</option>}
              {Object.values(allHerbs).map((h) => <option key={h.key} value={h.key}>{h.common_name}</option>)}
            </select>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-edit-batch-date" className="block text-sm text-slate-300 mb-1">Made on</label>
              <input id="herbal-edit-batch-date" type="date" value={batchDate} onChange={(e) => setBatchDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-edit-qty-initial" className="block text-sm text-slate-300 mb-1">Amount made <span className="text-red-400">*</span></label>
              <input id="herbal-edit-qty-initial" type="number" step="0.01" min="0.01" value={qtyInitial} onChange={(e) => setQtyInitial(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="herbal-edit-qty-remaining" className="block text-sm text-slate-300 mb-1">Amount left (optional)</label>
              <input id="herbal-edit-qty-remaining" type="number" step="0.01" min="0" value={qtyRemaining} onChange={(e) => setQtyRemaining(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="herbal-edit-unit" className="block text-sm text-slate-300 mb-1">Unit <span className="text-red-400">*</span></label>
              <input id="herbal-edit-unit" value={unit} onChange={(e) => setUnit(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
          </div>
          <div>
            <label htmlFor="herbal-edit-storage" className="block text-sm text-slate-300 mb-1">Where it is kept (optional)</label>
            <input id="herbal-edit-storage" value={storageLocation} onChange={(e) => setStorageLocation(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-edit-use-by" className="block text-sm text-slate-300 mb-1">Use by (optional)</label>
            <input id="herbal-edit-use-by" type="date" value={useByDate} onChange={(e) => setUseByDate(e.target.value)} className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="herbal-edit-notes" className="block text-sm text-slate-300 mb-1">Notes (optional)</label>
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