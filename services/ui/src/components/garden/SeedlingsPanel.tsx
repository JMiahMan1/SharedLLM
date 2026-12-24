import { useEffect, useState } from 'react';
import { Plus, Search, X, Sprout, AlertCircle, MoreHorizontal, Minus } from 'lucide-react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';

import { toast } from 'react-hot-toast';
import { api } from '../../services/api';
import { failureText } from '../../lib/discoveredDevices';
import { formatLocalDate } from '../../lib/utils';
import type { GardenLocation, GardenSeedStart, GardenSowNowSuggestion, GardenSowNextSuggestion, GardenNewCultivarRecommendation, GardenSpecies } from '../../types/api';

const STAGE_ORDER = [
  'sown',
  'germinating',
  'sprouted',
  'true_leaves',
  'potted_up',
  'hardening_off',
  'transplanted',
  'failed',
] as const;

/** Words, not codes: cards and the advisor show these, never indoor_tray. */
const METHOD_LABELS: Record<string, string> = {
  indoor_tray: 'Indoor Tray',
  winter_sow: 'Winter Sow',
  direct_sow: 'Direct Sow',
};

function getMethodLabel(method: string): string {
  return METHOD_LABELS[method] ?? method;
}

function getStageLabel(stage: string): string {
  switch (stage) {
    case 'sown': return 'Sown';
    case 'germinating': return 'Germinating';
    case 'sprouted': return 'Sprouted';
    case 'true_leaves': return 'True Leaves';
    case 'potted_up': return 'Potted Up';
    case 'hardening_off': return 'Hardening Off';
    case 'transplanted': return 'Transplanted';
    case 'failed': return 'Failed';
    default: return stage;
  }
}

function getStageColor(stage: string): string {
  switch (stage) {
    case 'sown': return 'text-slate-400';
    case 'germinating': return 'text-amber-400';
    case 'sprouted': return 'text-emerald-400';
    case 'true_leaves': return 'text-sky-400';
    case 'potted_up': return 'text-blue-400';
    case 'hardening_off': return 'text-purple-400';
    case 'transplanted': return 'text-teal-400';
    case 'failed': return 'text-red-400';
    default: return 'text-slate-400';
  }
}

/** Dates as people say them: "1 March", never "2026-03-01". */
function formatDayMonth(dateStr: string | null | undefined): string {
  if (!dateStr) return '';
  const d = new Date(`${dateStr.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
}

function daysBetween(fromStr: string, toStr: string): number {
  const from = new Date(`${fromStr.slice(0, 10)}T00:00:00`);
  const to = new Date(`${toStr.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(from.getTime()) || Number.isNaN(to.getTime())) return 0;
  return Math.round((to.getTime() - from.getTime()) / 86_400_000);
}

function todayStr(): string {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

/**
 * One sentence saying what matters now on this batch, in words. The card's
 * whole detail line is this; no raw dates, no "Method: ..." prefixes.
 */
function statusSentence(start: GardenSeedStart): string {
  const stage = start.stage || 'sown';
  const today = todayStr();
  if (stage === 'failed') return 'This batch failed.';
  if (stage === 'sown' || stage === 'germinating') {
    if (start.expected_germ_end && start.sprouted_count === 0) {
      const late = daysBetween(start.expected_germ_end, today);
      if (late > 0) return `Sprouts are ${late} day${late === 1 ? '' : 's'} late.`;
    }
    if (start.expected_germ_start && start.expected_germ_end) {
      const a = formatDayMonth(start.expected_germ_start);
      const b = formatDayMonth(start.expected_germ_end);
      return `Sprouts expected ${a} to ${b}.`;
    }
    return `Sown ${formatDayMonth(start.sowed_date)}, ${start.seeds_sown} seed${start.seeds_sown === 1 ? '' : 's'}.`;
  }
  if (stage === 'sprouted' || stage === 'true_leaves') {
    if (start.sprouted_count > 0) return `${start.sprouted_count} of ${start.seeds_sown} sprouted.`;
    return 'Waiting for sprouts.';
  }
  if (stage === 'potted_up') return `Potted up ${formatDayMonth(start.potted_up_date || start.updated_at?.slice(0, 10))}.`;
  if (stage === 'hardening_off') {
    if (start.harden_off_start) {
      const days = daysBetween(start.harden_off_start, today);
      return days > 0 ? `Hardening off for ${days} day${days === 1 ? '' : 's'}.` : 'Hardening off.';
    }
    return 'Hardening off.';
  }
  if (stage === 'transplanted') {
    if (start.plant_id) return 'Out in the garden.';
    return 'Ready to add to my plants.';
  }
  return getStageLabel(stage);
}

/** The main button names the step it takes the batch next (Point 4). */
function nextStepName(stage: string): string {
  switch (stage) {
    case 'sown':
    case 'germinating': return 'Mark as sprouted';
    case 'sprouted': return 'True leaves';
    case 'true_leaves': return 'Pot up';
    case 'potted_up': return 'Start hardening off';
    case 'hardening_off': return 'Transplant';
    default: return 'Advance stage';
  }
}

/**
 * Attention order (Point 5): batches that are late first, then those due this
 * week, then the rest. Within a band, the stage path order keeps things calm.
 */
function attentionRank(start: GardenSeedStart): number {
  const stage = start.stage || 'sown';
  if ((stage === 'sown' || stage === 'germinating') && start.expected_germ_end && start.sprouted_count === 0) {
    if (daysBetween(start.expected_germ_end, todayStr()) > 0) return 0;
  }
  if (start.expected_germ_end && start.sprouted_count === 0) {
    const until = daysBetween(todayStr(), start.expected_germ_end);
    if (until >= 0 && until <= 7) return 1;
  }
  return 2;
}

/** Where a stage sits on the path, for calm tie-breaking inside an attention band. */
function stageIndex(stage: string): number {
  const i = (STAGE_ORDER as readonly string[]).indexOf(stage);
  return i === -1 ? STAGE_ORDER.length : i;
}

/** "04-01" becomes "1 April": the advisor's window ends, said as people say them. */
function formatMmdd(mmdd: string | null | undefined): string {
  if (!mmdd) return '';
  const parts = mmdd.split('-').map(Number);
  if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) return mmdd;
  const d = new Date(new Date().getFullYear(), parts[0] - 1, parts[1]);
  if (Number.isNaN(d.getTime())) return mmdd;
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
}

/** The advisor's method codes as quiet words: "indoor tray", never "Indoor Tray |". */
function methodWords(method: string): string {
  const label = METHOD_LABELS[method] ?? method;
  return label.toLowerCase().replace(/_/g, ' ');
}

interface SeedlingsTabProps {
  canEdit: boolean;
  locations: GardenLocation[];
}

export function SeedlingsTab({ canEdit, locations }: SeedlingsTabProps) {
  const queryClient = useQueryClient();
  const [stageFilter, setStageFilter] = useState<string>('all');
  const [addOpen, setAddOpen] = useState(false);
  const [sowPacketId, setSowPacketId] = useState<string | null>(null);
  const [editStart, setEditStart] = useState<GardenSeedStart | null>(null);
  const [advisorOpen, setAdvisorOpen] = useState(false);
  // Undo after a step: the service lets us PATCH the old stage back, so the
  // offer is real. Cleared after 10 seconds, like the jars in Herbal.
  const [undoState, setUndoState] = useState<{ id: string; stage: string; sprouted_count: number } | null>(null);

  // Fetch seed starts
  const seedStartsQuery = useQuery({
    queryKey: ['garden-seed-starts', stageFilter],
    queryFn: () => api.gardenListSeedStarts({ stage: stageFilter === 'all' ? null : stageFilter }),
    staleTime: 60_000,
  });

  // All batches, for the counts on the filter buttons: they must not vanish
  // when one filter is chosen.
  const allStartsQuery = useQuery({
    queryKey: ['garden-seed-starts', 'all-counts'],
    queryFn: () => api.gardenListSeedStarts(),
    staleTime: 60_000,
  });

  // Fetch seed packets for adding new batch
  const packetsQuery = useQuery({
    queryKey: ['garden-seed-packets', 'owned'],
    queryFn: () => api.gardenListSeedPackets({ wishlisted: false }),
    staleTime: 60_000,
  });

  // Fetch seed advisor summary. Always on: the quiet "Sow now" line at the top
  // of the page needs it even while the full advisor panel stays closed.
  const advisorQuery = useQuery({
    queryKey: ['garden-seed-advisor-summary'],
    queryFn: () => api.gardenSeedAdvisorSummary(),
    staleTime: 300_000,
  });

  const createMutation = useMutation({
    mutationFn: (body: {
      seed_packet_id: string | null;
      location_id: string | null;
      sowed_date: string;
      method: string;
      seeds_sown: number;
      medium?: string | null;
      heat_mat?: boolean;
      grow_light?: boolean;
      humidity_dome?: boolean;
      expected_germ_start?: string | null;
      expected_germ_end?: string | null;
      notes?: string | null;
    }) => api.gardenCreateSeedStart(body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-packets'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
      toast.success('Seed batch created');
      setAddOpen(false);
      setSowPacketId(null);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const patchMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<GardenSeedStart> }) =>
      api.gardenPatchSeedStart(id, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-packets'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
      toast.success('Seed batch updated');
      setEditStart(null);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const advanceMutation = useMutation({
    mutationFn: ({ id, stage }: { id: string; stage: string }) =>
      api.gardenAdvanceSeedStartStage(id, stage),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-packets'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
    },
    onError: (err) => toast.error(failureText(err)),
  });

  // "Mark as sprouted" asks how many came up; the count rides along as a patch.
  const sproutedCountMutation = useMutation({
    mutationFn: ({ id, count }: { id: string; count: number }) =>
      api.gardenPatchSeedStart(id, { sprouted_count: count }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
    },
    onError: (err) => toast.error(failureText(err)),
  });

  // Undo puts the batch back where it was. The service accepts PATCH, so the
  // offer after a step is real (Point 4).
  const undoMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<GardenSeedStart> }) =>
      api.gardenPatchSeedStart(id, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
      toast.success('Undone');
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const promoteMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: {
      category: string;
      species_ref: string;
      location_id?: string | null;
      nickname?: string | null;
      quantity?: number;
    } }) => api.gardenPromoteSeedStart(id, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-packets'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
      queryClient.invalidateQueries({ queryKey: ['garden-plants'] });
      toast.success('Promoted to plant');
      setPromoteStart(null);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.gardenDeleteSeedStart(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-packets'] });
      queryClient.invalidateQueries({ queryKey: ['garden-seed-advisor-summary'] });
      toast.success('Seed batch deleted');
      setDeletingStart(null);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const seedStarts = seedStartsQuery.data?.seed_starts ?? [];
  const packets = packetsQuery.data?.seed_packets ?? [];
  const advisor = advisorQuery.data;

  // The Undo offer lasts ten seconds, then goes away on its own.
  useEffect(() => {
    if (!undoState) return;
    const timer = setTimeout(() => setUndoState(null), 10_000);
    return () => clearTimeout(timer);
  }, [undoState]);

  const handleUndo = () => {
    if (!undoState) return;
    undoMutation.mutate({
      id: undoState.id,
      body: { stage: undoState.stage, sprouted_count: undoState.sprouted_count },
    });
    setUndoState(null);
  };

  // One place advances a batch: it remembers where the batch was so Undo can
  // put it back, then moves it one step along the path.
  const handleAdvance = (start: GardenSeedStart, stage: string, sproutedCount?: number) => {
    setUndoState({ id: start.id, stage: start.stage, sprouted_count: start.sprouted_count });
    advanceMutation.mutate({ id: start.id, stage });
    if (sproutedCount !== undefined) {
      sproutedCountMutation.mutate({ id: start.id, count: sproutedCount });
    }
    toast.success('Stage advanced');
  };

  // Group by stage
  const byStage: Record<string, GardenSeedStart[]> = {};
  for (const start of seedStarts) {
    const stage = start.stage || 'sown';
    if (!byStage[stage]) byStage[stage] = [];
    byStage[stage].push(start);
  }

  // Counts on the filter buttons are over ALL batches, so choosing a filter
  // does not empty the other buttons' numbers.
  const allStarts = allStartsQuery.data?.seed_starts ?? [];
  const countsByStage: Record<string, number> = {};
  for (const start of allStarts) {
    const stage = start.stage || 'sown';
    countsByStage[stage] = (countsByStage[stage] ?? 0) + 1;
  }
  const totalCount = allStarts.length;

  // The batch waiting to be told which plant it is (promote without a packet).
  const [promoteStart, setPromoteStart] = useState<GardenSeedStart | null>(null);
  // One-tap delete asks first, like the Garden page does.
  const [deletingStart, setDeletingStart] = useState<GardenSeedStart | null>(null);

  const handlePromote = (start: GardenSeedStart) => {
    if (start.seed_packet_id) {
      // Batch has a packet - use its species and category (point 9).
      const packet = packets.find((p) => p.id === start.seed_packet_id);
      const speciesRef = (start.packet_species_ref || packet?.species_ref || '').trim();
      const category = start.packet_category || 'vegetable';
      if (speciesRef) {
        promoteMutation.mutate({
          id: start.id,
          body: {
            category,
            species_ref: speciesRef,
            location_id: start.location_id,
            quantity: start.sprouted_count || 1,
          },
        });
        return;
      }
      // Packet exists but we cannot resolve its plant - ask the person to choose.
      setPromoteStart(start);
      return;
    }
    // No packet - open form to choose plant
    setPromoteStart(start);
  };

  const handlePromoteConfirm = (species: GardenSpecies, quantity: number, locationId: string) => {
    if (!promoteStart) return;
    promoteMutation.mutate({
      id: promoteStart.id,
      body: {
        category: species.category,
        species_ref: (typeof (species as Record<string, unknown>).species_ref === 'string' && (species as Record<string, unknown>).species_ref)
        ? ((species as Record<string, unknown>).species_ref as string)
        : species.key,
        location_id: locationId || null,
        quantity,
      },
    });
  };

  return (
    <div className="space-y-6">
      {/* Header with filters and advisor */}
      <div className="flex flex-col-reverse lg:flex-row lg:items-center lg:justify-between gap-4 mb-4">
        <div className="min-w-0">
          {seedStarts.length > 0 ? (
              <div role="group" aria-label="Show batches" className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:px-0">
                {['all', ...STAGE_ORDER].map((stage) => {
                  const hasBatches = byStage[stage]?.length > 0;
                  const showStage = stage !== 'all' ? hasBatches : true;
                  if (!showStage) return null;
                  const count = stage === 'all' ? totalCount : (countsByStage[stage] ?? 0);
                  return (
                    <button
                      key={stage}
                      type="button"
                      onClick={() => setStageFilter(stage)}
                      aria-pressed={stageFilter === stage}
                      className={`inline-flex shrink-0 items-center px-3.5 py-2 min-h-11 rounded-full text-sm font-medium transition-all ${
                        stageFilter === stage ? 'bg-purple-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                      }`}
                    >
                      {stage === 'all' ? 'All' : getStageLabel(stage)}
                      <span className={`ml-2 px-1.5 py-0.5 rounded-full text-xs font-medium ${
                        stageFilter === stage ? 'bg-white/20 text-white' : 'bg-white/10 text-slate-300'
                      }`}>
                        {count}
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : (
            <div className="flex items-center px-3.5 py-2 min-h-11 rounded-full text-sm font-medium transition-all bg-white/5 text-slate-300 hover:bg-white/10">
              All
              <span className="ml-2 px-1.5 py-0.5 rounded-full text-xs font-medium bg-white/10 text-slate-400">0</span>
            </div>)}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canEdit && (
            <button
              type="button"
              onClick={() => setAddOpen(true)}
              className="inline-flex items-center gap-2 px-5 py-2.5 min-h-11 bg-purple-600 hover:bg-purple-500 text-white rounded-xl text-sm font-medium transition-colors shadow-lg shadow-purple-500/25 shrink-0"
            >
              <Plus size={16} /> Add Batch
            </button>
          )}
          <button
            type="button"
            onClick={() => setAdvisorOpen(!advisorOpen)}
            className={`inline-flex items-center gap-2 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
              advisorOpen
                ? 'bg-purple-600 text-white'
                : 'bg-white/5 text-slate-300 hover:bg-white/10'
            }`}
          >
            <Search size={16} /> Sow Advisor
          </button>
        </div>
      </div>

      {/* Sow now: a quiet line at the top of the page, never hidden behind a
          button (Point 6). Loading and error states stay; "Sow it" opens the
          form with that packet already chosen. */}
      <div className="mb-4" aria-label="Sow now">
        {advisorQuery.isLoading ? (
          <p className="text-sm text-slate-400">Checking what to sow...</p>
        ) : advisorQuery.isError ? (
          <div className="flex flex-wrap items-center gap-2 text-sm text-amber-300">
            <span>The sowing advice could not be loaded.</span>
            <button
              type="button"
              onClick={() => advisorQuery.refetch()}
              className="px-3 py-1.5 min-h-11 rounded-lg bg-white/5 border border-white/10 text-slate-200 hover:bg-white/10 text-sm font-medium"
            >
              Try again
            </button>
          </div>
        ) : advisor && advisor.sow_now.length > 0 ? (
          <>
          <h3 className="mb-2 text-sm font-semibold text-white">Good to sow now</h3>
          <ul className="space-y-2">
            {advisor.sow_now.slice(0, 3).map((s) => (
              <li key={s.seed_packet_id} className="flex items-center gap-3 rounded-xl bg-white/5 border border-white/10 px-3 py-2">
                <span className="min-w-0 flex-1 text-sm text-slate-400">
                  <span className="block break-words font-medium text-slate-200">{s.cultivar_name}</span>
                  {methodWords(s.recommended_method)}
                  {s.sow_window_end_mmdd ? `, until ${formatMmdd(s.sow_window_end_mmdd)}` : ''}
                </span>
                <button
                  type="button"
                  onClick={() => { setSowPacketId(s.seed_packet_id); setAddOpen(true); }}
                  className="shrink-0 px-4 py-1.5 min-h-11 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium transition-colors"
                >
                  Sow it
                </button>
              </li>
            ))}
          </ul>
          </>
        ) : (
          <p className="text-sm text-slate-400">
            Nothing to sow now.
            {advisor && advisor.sow_next.length > 0
              ? ` ${advisor.sow_next[0].cultivar_name} is next, in ${advisor.sow_next[0].days_until_window} day${advisor.sow_next[0].days_until_window === 1 ? '' : 's'}.`
              : ' No packets are due yet.'}
          </p>
        )}
      </div>
      {/* Sow Advisor Panel */}
      {advisorOpen && (
        <div className="mb-6 rounded-xl border border-purple-500/30 bg-purple-500/5 p-4">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <Search size={16} className="text-purple-400" />
              Seed Advisor
            </h2>
            <button
              type="button"
              onClick={() => setAdvisorOpen(false)}
              aria-label="Close advisor"
              className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white"
            >
              <X size={18} />
            </button>
          </div>
          {advisorQuery.isLoading ? (
            <div className="flex items-center gap-2 py-6 text-sm text-slate-400">
              <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-purple-500" />
              Checking your packets against the season...
            </div>
          ) : advisorQuery.isError ? (
            <div className="py-6 text-sm text-amber-300">
              The advisor could not be loaded. Try closing and opening it again.
            </div>
          ) : advisor && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {/* Sow Now */}
            <div className="bg-white/5 border border-white/10 rounded-lg p-4">
              <h3 className="text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Sow Now</h3>
              {advisor.sow_now.length === 0 ? (
                <p className="text-xs text-slate-500">No packets in window right now</p>
              ) : (
                <ul className="space-y-2">
                  {advisor.sow_now.slice(0, 5).map((s: GardenSowNowSuggestion) => (
                    <li key={s.seed_packet_id} className="text-xs text-slate-300 flex items-center justify-between gap-2">
                      <span className="min-w-0 break-words">{s.cultivar_name}</span>
                      <span className="text-right shrink-0">
                        <span className="text-xs px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400">{getMethodLabel(s.recommended_method)}</span>
                        {s.sow_window_end_mmdd && (
                          <span className="block text-xs text-slate-500 mt-0.5">until {formatMmdd(s.sow_window_end_mmdd)}</span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {/* Sow Next */}
            <div className="bg-white/5 border border-white/10 rounded-lg p-4">
              <h3 className="text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Sow Next</h3>
              {advisor.sow_next.length === 0 ? (
                <p className="text-xs text-slate-500">No packets coming up soon</p>
              ) : (
                <ul className="space-y-2">
                  {advisor.sow_next.slice(0, 5).map((s: GardenSowNextSuggestion) => (
                    <li key={s.seed_packet_id} className="text-xs text-slate-300 flex items-center justify-between gap-2">
                      <span className="min-w-0 break-words">{s.cultivar_name}</span>
                      <span className="text-xs px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400 shrink-0">in {s.days_until_window} day{s.days_until_window === 1 ? '' : 's'}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {/* New Cultivar Recommendations */}
            <div className="bg-white/5 border border-white/10 rounded-lg p-4">
              <h3 className="text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">New Cultivars</h3>
              {advisor.new_cultivar_recommendations.length === 0 ? (
                <p className="text-xs text-slate-500">No recommendations yet</p>
              ) : (
                <ul className="space-y-2">
                  {advisor.new_cultivar_recommendations.slice(0, 5).map((r: GardenNewCultivarRecommendation) => (
                    <li key={r.species_ref} className="text-xs text-slate-300 flex items-center justify-between gap-2">
                      <span className="min-w-0 break-words">{r.common_name || r.species_ref}</span>
                      <span className="text-xs px-1.5 py-0.5 rounded bg-purple-500/10 text-purple-400 shrink-0 text-right">{r.zone_fit_label}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          )}
        </div>
      )}

      {/* Seed Starts by Stage */}
      {seedStartsQuery.isLoading ? (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-purple-500" />
          <p className="mt-3 text-sm">Loading seedlings...</p>
        </div>
      ) : seedStarts.length === 0 ? (
        stageFilter !== 'all' ? (
          <div className="flex flex-col items-center justify-center py-16 text-slate-400">
            <Sprout size={48} className="mb-4 opacity-50" />
            <h3 className="text-lg font-medium text-slate-200">No batches in this stage</h3>
            <p className="text-sm text-slate-400 mt-1">
              Nothing is {getStageLabel(stageFilter).toLowerCase()} right now. Choose another stage or All.
            </p>
            <button
              type="button"
              onClick={() => setStageFilter('all')}
              className="mt-4 inline-flex items-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 border border-white/10 hover:bg-white/10 text-sm font-medium"
            >
              Show all batches
            </button>
          </div>
        ) : (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400">
          <Sprout size={48} className="mb-4 opacity-50" />
          <h3 className="text-lg font-medium text-slate-200">No seed batches yet</h3>
          <p className="text-sm text-slate-400 mt-1">Add your first batch to start tracking germination.</p>
          {canEdit && (
            <button
              type="button"
              onClick={() => setAddOpen(true)}
              className="mt-4 inline-flex items-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 text-sm font-medium"
            >
              <Plus size={16} /> Add Batch
            </button>
          )}
        </div>
        )
      ) : (
        <>
          {undoState && (
            <div className="flex items-center justify-between gap-2 p-3 mb-4 bg-amber-500/10 border border-amber-500/30 rounded-xl" role="alert">
              <span className="text-amber-200 text-sm">Stage advanced</span>
              <button
                type="button"
                onClick={handleUndo}
                className="px-3 py-1.5 min-h-11 text-sm font-medium rounded-lg bg-amber-500 text-slate-950 hover:bg-amber-400 transition-colors"
              >
                Undo
              </button>
            </div>
          )}
          {/* One grid over the full width, ordered by what needs attention
              first (Point 5): late, then due this week, then the rest. No
              per-stage headings. */}
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
            {[...seedStarts]
              .sort((a, b) => {
                const rank = attentionRank(a) - attentionRank(b);
                if (rank !== 0) return rank;
                return stageIndex(a.stage) - stageIndex(b.stage);
              })
              .map((start) => (
                <SeedlingCard
                  key={start.id}
                  start={start}
                  canEdit={canEdit}
                  onEdit={setEditStart}
                  onAdvance={(stage, sproutedCount) => handleAdvance(start, stage, sproutedCount)}
                  onPromote={() => handlePromote(start)}
                  onDelete={() => setDeletingStart(start)}
                />
              ))}
          </div>
        </>
      )}

      {/* Add Batch Modal */}
      {addOpen && canEdit && (
        <AddSeedStartModal
          open={addOpen}
          onClose={() => { setAddOpen(false); setSowPacketId(null); }}
          packets={packets}
          locations={locations}
          onCreate={createMutation.mutate}
          isPending={createMutation.isPending}
          initialPacketId={sowPacketId}
        />
      )}

      {/* Edit Batch Modal */}
      {editStart && (
        <EditSeedStartModal
          start={editStart}
          onClose={() => setEditStart(null)}
          onSave={(body) => patchMutation.mutate({ id: editStart.id, body })}
          isPending={patchMutation.isPending}
          locations={locations}
        />
      )}

      {/* Promote Modal (for batches without a packet) */}
      {promoteStart && (
        <PromoteModal
          open={!!promoteStart}
          onClose={() => setPromoteStart(null)}
          start={promoteStart}
          onConfirm={handlePromoteConfirm}
          isPending={promoteMutation.isPending}
          locations={locations}
        />
      )}

      {/* Delete Confirmation Dialog */}
      {deletingStart && (
        <DeleteConfirmDialog
          open={!!deletingStart}
          onClose={() => setDeletingStart(null)}
          onConfirm={() => {
            deleteMutation.mutate(deletingStart!.id);
          }}
          start={deletingStart}
          isPending={deleteMutation.isPending}
        />
      )}
    </div>
  );
}

/* Seedling Card Component */
/** Height of the More menu plus the bottom bar on a phone; with less room below, the menu opens upwards. */
const MENU_ROOM = 240;

function SeedlingCard({
  start,
  canEdit,
  onEdit,
  onAdvance,
  onPromote,
  onDelete,
}: {
  start: GardenSeedStart;
  canEdit: boolean;
  onEdit: (start: GardenSeedStart) => void;
  onAdvance: (stage: string, sproutedCount?: number) => void;
  onPromote: () => void;
  onDelete: () => void;
}) {
  const displayTitle = start.batch_title || start.cultivar_name || start.plant_name || (start.seed_packet_id ? 'Packet seed' : 'Home-saved');
  const locationName = start.location_name || 'Unplaced';
  const [moreOpen, setMoreOpen] = useState(false);
  const [menuUp, setMenuUp] = useState(false);
  const [pickingSprouted, setPickingSprouted] = useState(false);
  const [sproutCount, setSproutCount] = useState(start.seeds_sown);

  const stage = start.stage || 'sown';
  const isFailed = stage === 'failed';
  const needsPlant = stage === 'transplanted' && !start.plant_id;
  const asksSprouted = stage === 'sown' || stage === 'germinating';
  const nextStage = (() => {
    const i = (STAGE_ORDER as readonly string[]).indexOf(stage);
    return i >= 0 && i < STAGE_ORDER.length - 1 ? (STAGE_ORDER[i + 1] as string) : null;
  })();
  const clampCount = (n: number) => Math.max(0, Math.min(start.seeds_sown, n));

  return (
    <div data-testid="seedling-card" className="flex flex-col bg-white/5 border border-white/10 rounded-xl p-4 hover:border-purple-500/50 hover:bg-white/10 transition-colors">
      <div className="flex items-start justify-between gap-2 mb-1">
        <h3 className="font-semibold min-w-0 break-words text-white text-base">{displayTitle}</h3>
        <span className={`text-xs px-2 py-0.5 rounded border shrink-0 ${getStageColor(stage)}`}>
          {getStageLabel(stage)}
        </span>
      </div>
      {/* One sentence saying what matters now, in words (Point 3): no raw
          dates, no "Method: ..." prefixes. */}
      <p className="text-sm text-slate-300 mb-1">{statusSentence(start)}</p>
      <p className="text-sm text-slate-400 mb-3 break-words">
        {locationName} | {start.seeds_sown} seed{start.seeds_sown === 1 ? '' : 's'} sown
      </p>

      {canEdit && (
        <div className="mt-auto flex items-center gap-2 pt-3 border-t border-white/5">
          {pickingSprouted ? (
            <div role="group" aria-label="How many sprouted" className="flex flex-wrap items-center gap-2 w-full">
              <button
                type="button"
                aria-label="One fewer sprouted"
                onClick={() => setSproutCount((c) => clampCount(c - 1))}
                className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 transition-colors"
              >
                <Minus size={16} />
              </button>
              <input
                type="number"
                aria-label="Number sprouted"
                min={0}
                max={start.seeds_sown}
                value={sproutCount}
                onChange={(e) => setSproutCount(clampCount(Number(e.target.value) || 0))}
                className="w-16 px-2 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white text-center text-sm"
              />
              <button
                type="button"
                aria-label="One more sprouted"
                onClick={() => setSproutCount((c) => clampCount(c + 1))}
                className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 transition-colors"
              >
                <Plus size={16} />
              </button>
              <button
                type="button"
                onClick={() => { setPickingSprouted(false); onAdvance('sprouted', sproutCount); }}
                className="px-4 py-2 min-h-11 rounded-lg bg-purple-600 hover:bg-purple-500 text-white text-sm font-medium transition-colors"
              >
                Mark {sproutCount} sprouted
              </button>
              <button
                type="button"
                onClick={() => setPickingSprouted(false)}
                className="px-3 py-2 min-h-11 rounded-lg text-slate-400 hover:text-white text-sm font-medium transition-colors"
              >
                Cancel
              </button>
            </div>
          ) : (
            <>
              {!isFailed && (
                needsPlant ? (
                  <button
                    type="button"
                    onClick={onPromote}
                    className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 hover:bg-purple-500 text-white text-sm font-medium transition-colors"
                  >
                    Add to my plants
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => {
                      if (asksSprouted) {
                        setSproutCount(start.seeds_sown);
                        setPickingSprouted(true);
                        return;
                      }
                      if (nextStage) onAdvance(nextStage);
                    }}
                    className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 hover:bg-purple-500 text-white text-sm font-medium transition-colors"
                  >
                    {nextStepName(stage)}
                  </button>
                )
              )}
              {/* Edit, "This batch failed" and Delete live behind the More
                  menu, like the jars in Herbal (Point 4). */}
              <div className="relative">
                <button
                  type="button"
                  onClick={(e) => {
                    setMenuUp(e.currentTarget.getBoundingClientRect().bottom + MENU_ROOM > window.innerHeight);
                    setMoreOpen(!moreOpen);
                  }}
                  aria-label="More options"
                  aria-expanded={moreOpen}
                  className="p-2 min-h-11 min-w-11 rounded-lg bg-white/5 text-slate-400 hover:bg-white/10 hover:text-white border border-white/10 transition-colors"
                >
                  <MoreHorizontal size={18} />
                </button>
                {moreOpen && (
                  <>
                    <div className="fixed inset-0 z-10" onClick={() => setMoreOpen(false)} />
                    <div role="menu" className={`absolute right-0 ${menuUp ? 'bottom-full mb-1' : 'top-full mt-1'} z-20 bg-slate-900 border border-white/20 rounded-lg shadow-lg py-1 min-w-[170px] animate-fade-up`}>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => { onEdit(start); setMoreOpen(false); }}
                        className="w-full px-4 py-2 min-h-11 text-left text-sm text-slate-300 hover:bg-white/10 transition-colors"
                      >
                        Edit
                      </button>
                      {!isFailed && (
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => { onAdvance('failed'); setMoreOpen(false); }}
                          className="w-full px-4 py-2 min-h-11 text-left text-sm text-amber-300 hover:bg-amber-500/10 transition-colors"
                        >
                          This batch failed
                        </button>
                      )}
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => { onDelete(); setMoreOpen(false); }}
                        className="w-full px-4 py-2 min-h-11 text-left text-sm text-red-300 hover:bg-red-500/10 transition-colors"
                      >
                        Delete
                      </button>
                    </div>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/* Add Seed Start Modal */
function AddSeedStartModal({
  open,
  onClose,
  packets,
  locations,
  onCreate,
  isPending,
  initialPacketId,
}: {
  open: boolean;
  onClose: () => void;
  packets: Array<{ id: string; cultivar_name: string; species_ref: string; seeds_remaining: number }>;
  locations: GardenLocation[];
  onCreate: (body: {
    seed_packet_id: string | null;
    location_id: string | null;
    sowed_date: string;
    method: string;
    seeds_sown: number;
    medium?: string | null;
    heat_mat?: boolean;
    grow_light?: boolean;
    humidity_dome?: boolean;
    expected_germ_start?: string | null;
    expected_germ_end?: string | null;
    notes?: string | null;
  }) => void;
  isPending: boolean;
  /** "Sow it" opens the form with this packet already chosen (Point 6). */
  initialPacketId?: string | null;
}) {
  const [selectedPacket, setSelectedPacket] = useState<string | null>(initialPacketId ?? null);
  const [locationId, setLocationId] = useState<string>('');
  const [sowedDate, setSowedDate] = useState(() => formatLocalDate(new Date()));
  const [method, setMethod] = useState<'indoor_tray' | 'winter_sow' | 'direct_sow'>('indoor_tray');
  const [seedsSown, setSeedsSown] = useState(10);
  const [medium, setMedium] = useState('');
  const [heatMat, setHeatMat] = useState(false);
  const [growLight, setGrowLight] = useState(false);
  const [humidityDome, setHumidityDome] = useState(false);
  const [notes, setNotes] = useState('');

  const handleSubmit = () => {
    if (!sowedDate || !method || seedsSown < 1) return;
    onCreate({
      seed_packet_id: selectedPacket,
      location_id: locationId || null,
      sowed_date: sowedDate,
      method,
      seeds_sown: seedsSown,
      medium: medium || null,
      heat_mat: heatMat,
      grow_light: growLight,
      humidity_dome: humidityDome,
      expected_germ_start: null,
      expected_germ_end: null,
      notes: notes || null,
    });
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Add Seed Batch"
        className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Sow a batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); handleSubmit(); }}>
          <div>
            <label htmlFor="seed-start-packet" className="block text-xs text-slate-400 mb-1">Seed Packet (optional)</label>
            <select id="seed-start-packet" value={selectedPacket || ''} onChange={(e) => setSelectedPacket(e.target.value || null)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">My own seeds</option>
              {packets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.cultivar_name} ({p.seeds_remaining} seeds left)
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="seed-start-location" className="block text-xs text-slate-400 mb-1">Location</label>
            <select id="seed-start-location" value={locationId} onChange={(e) => setLocationId(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Unplaced</option>
              {locations.map((l) => (
                <option key={l.id} value={l.id}>{l.name}</option>
              ))}
            </select>
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-3">
            <div>
              <label htmlFor="seed-start-sowed" className="block text-xs text-slate-400 mb-1">Sowed Date</label>
              <input id="seed-start-sowed" type="date" value={sowedDate} onChange={(e) => setSowedDate(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
            <div>
              <label htmlFor="seed-start-method" className="block text-xs text-slate-400 mb-1">Method</label>
              <select id="seed-start-method" value={method} onChange={(e) => setMethod(e.target.value as 'indoor_tray' | 'winter_sow' | 'direct_sow')}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required>
                <option value="indoor_tray">Indoor Tray</option>
                <option value="winter_sow">Winter Sow</option>
                <option value="direct_sow">Direct Sow</option>
              </select>
            </div>
          </div>
          <div>
            <label htmlFor="seed-start-seeds" className="block text-xs text-slate-400 mb-1">Seeds Sown</label>
            <input id="seed-start-seeds" type="number" min="1" value={seedsSown} onChange={(e) => setSeedsSown(Number(e.target.value))}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          {/* Rarely used fields live under "More" so the save button stays
              reachable on a small screen (Point 8). */}
          <details className="rounded-lg border border-white/10 bg-white/5 px-3">
            <summary className="text-sm font-medium text-slate-300 cursor-pointer min-h-11 flex items-center hover:text-white transition-colors">
              More
            </summary>
            <div className="space-y-3 pb-3">
              <div>
                <label htmlFor="seed-start-medium" className="block text-sm text-slate-400 mb-1">Medium</label>
                <input id="seed-start-medium" value={medium} onChange={(e) => setMedium(e.target.value)}
                  className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white"
                  placeholder="e.g., seed starting mix, vermiculite" />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-1">
                <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
                  <input type="checkbox" checked={heatMat} onChange={(e) => setHeatMat(e.target.checked)}
                    className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
                  Heat mat
                </label>
                <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
                  <input type="checkbox" checked={growLight} onChange={(e) => setGrowLight(e.target.checked)}
                    className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
                  Grow light
                </label>
                <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
                  <input type="checkbox" checked={humidityDome} onChange={(e) => setHumidityDome(e.target.checked)}
                    className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
                  Humidity dome
                </label>
              </div>
              <div>
                <label htmlFor="seed-start-notes" className="block text-sm text-slate-400 mb-1">Notes</label>
                <textarea id="seed-start-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
                  className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white" />
              </div>
            </div>
          </details>
          <div className="flex gap-3">
            <button type="button" onClick={onClose}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
              disabled={isPending}>
              Cancel
            </button>
            <button type="submit" disabled={isPending}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50">
              {isPending ? 'Adding...' : 'Add Batch'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* Edit Seed Start Modal */
function EditSeedStartModal({
  start,
  onClose,
  onSave,
  isPending,
  locations,
}: {
  start: GardenSeedStart;
  onClose: () => void;
  onSave: (body: Partial<GardenSeedStart>) => void;
  isPending: boolean;
  locations: GardenLocation[];
}) {
  const [sowedDate, setSowedDate] = useState(start.sowed_date);
  const [method, setMethod] = useState(start.method);
  const [seedsSown, setSeedsSown] = useState(start.seeds_sown);
  const [medium, setMedium] = useState(start.medium || '');
  const [heatMat, setHeatMat] = useState(start.heat_mat);
  const [growLight, setGrowLight] = useState(start.grow_light);
  const [humidityDome, setHumidityDome] = useState(start.humidity_dome);
  const [locationId, setLocationId] = useState(start.location_id || '');
  const [notes, setNotes] = useState(start.notes || '');
  const [expectedGermStart, setExpectedGermStart] = useState(start.expected_germ_start || '');
  const [expectedGermEnd, setExpectedGermEnd] = useState(start.expected_germ_end || '');
  const [sproutedCount, setSproutedCount] = useState(start.sprouted_count);
  const [stage, setStage] = useState(start.stage);

  const handleSave = () => {
    onSave({
      sowed_date: sowedDate,
      method,
      seeds_sown: seedsSown,
      medium: medium || null,
      heat_mat: heatMat,
      grow_light: growLight,
      humidity_dome: humidityDome,
      location_id: locationId || null,
      notes: notes || null,
      expected_germ_start: expectedGermStart || null,
      expected_germ_end: expectedGermEnd || null,
      sprouted_count: sproutedCount,
      stage,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Edit Seed Batch"
        className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Edit Seed Batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); handleSave(); }}>
          <div>
            <label htmlFor="seed-edit-location" className="block text-xs text-slate-400 mb-1">Location</label>
            <select id="seed-edit-location" value={locationId} onChange={(e) => setLocationId(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Unplaced</option>
              {locations.map((l) => (
                <option key={l.id} value={l.id}>{l.name}</option>
              ))}
            </select>
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-3">
            <div>
              <label htmlFor="seed-edit-sowed" className="block text-xs text-slate-400 mb-1">Sowed Date</label>
              <input id="seed-edit-sowed" type="date" value={sowedDate} onChange={(e) => setSowedDate(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
            <div>
              <label htmlFor="seed-edit-method" className="block text-xs text-slate-400 mb-1">Method</label>
              <select id="seed-edit-method" value={method} onChange={(e) => setMethod(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
                <option value="indoor_tray">Indoor Tray</option>
                <option value="winter_sow">Winter Sow</option>
                <option value="direct_sow">Direct Sow</option>
              </select>
            </div>
          </div>
          <div>
            <label htmlFor="seed-edit-seeds" className="block text-xs text-slate-400 mb-1">Seeds Sown</label>
            <input id="seed-edit-seeds" type="number" min="1" value={seedsSown} onChange={(e) => setSeedsSown(Number(e.target.value))}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
          </div>
          <div>
            <label htmlFor="seed-edit-medium" className="block text-xs text-slate-400 mb-1">Medium</label>
            <input id="seed-edit-medium" value={medium} onChange={(e) => setMedium(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div className="grid grid-cols-3 gap-3">
            <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
              <input type="checkbox" checked={heatMat} onChange={(e) => setHeatMat(e.target.checked)}
                className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
              Heat Mat
            </label>
            <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
              <input type="checkbox" checked={growLight} onChange={(e) => setGrowLight(e.target.checked)}
                className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
              Grow Light
            </label>
            <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
              <input type="checkbox" checked={humidityDome} onChange={(e) => setHumidityDome(e.target.checked)}
                className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
              Humidity Dome
            </label>
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-3">
            <div>
              <label htmlFor="seed-edit-exp-start" className="block text-xs text-slate-400 mb-1">Expected Germ Start</label>
              <input id="seed-edit-exp-start" type="date" value={expectedGermStart} onChange={(e) => setExpectedGermStart(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="seed-edit-exp-end" className="block text-xs text-slate-400 mb-1">Expected Germ End</label>
              <input id="seed-edit-exp-end" type="date" value={expectedGermEnd} onChange={(e) => setExpectedGermEnd(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
          </div>
          <div>
            <label htmlFor="seed-edit-sprouted" className="block text-xs text-slate-400 mb-1">Sprouted Count</label>
            <input id="seed-edit-sprouted" type="number" min="0" max={seedsSown} value={sproutedCount} onChange={(e) => setSproutedCount(Number(e.target.value))}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="seed-edit-stage" className="block text-xs text-slate-400 mb-1">Stage</label>
            <select id="seed-edit-stage" value={stage} onChange={(e) => setStage(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              {STAGE_ORDER.map((s) => (
                <option key={s} value={s}>{getStageLabel(s)}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="seed-edit-notes" className="block text-xs text-slate-400 mb-1">Notes</label>
            <textarea id="seed-edit-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div className="flex gap-3">
            <button type="button" onClick={onClose}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
              disabled={isPending}>
              Cancel
            </button>
            <button type="submit" disabled={isPending}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50">
              {isPending ? 'Saving...' : 'Save'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* Promote Modal (for batches without a seed packet) */
function PromoteModal({
  open,
  onClose,
  start,
  onConfirm,
  isPending,
  locations,
}: {
  open: boolean;
  onClose: () => void;
  start: GardenSeedStart | null;
  onConfirm: (species: GardenSpecies, quantity: number, locationId: string) => void;
  isPending: boolean;
  locations: GardenLocation[];
}) {
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedSpecies, setSelectedSpecies] = useState<GardenSpecies | null>(null);
  const [quantity, setQuantity] = useState(start?.sprouted_count || 1);
  const [locationId, setLocationId] = useState(start?.location_id || '');

  // Search for species using the same API as the Garden page
  const searchQueryObj = useQuery({
    queryKey: ['garden-species-search', searchQuery],
    queryFn: () => api.gardenSearch({ q: searchQuery, limit: 10 }),
    enabled: searchQuery.length >= 2,
    staleTime: 60_000,
  });

  const results = searchQueryObj.data?.results ?? [];

  if (!open || !start) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Promote to Plant"
        className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Promote to Plant</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <p className="text-sm text-slate-400 mb-4">
          This batch has no seed packet. Choose which plant it is.
        </p>

        {/* Species search */}
        <div className="mb-4">
          <label htmlFor="promote-species-search" className="block text-xs text-slate-400 mb-1">Plant Species</label>
          <input
            id="promote-species-search"
            type="text"
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setSelectedSpecies(null);
            }}
            placeholder="Search for a plant (e.g., tomato, basil)..."
            className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white"
            autoFocus
          />
          {searchQueryObj.isLoading && (
            <div className="flex items-center gap-2 mt-2 text-xs text-slate-400">
              <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-purple-500" />
              Searching...
            </div>
          )}
          {results.length > 0 && (
            <ul className="mt-2 max-h-48 overflow-y-auto bg-slate-800/50 border border-white/10 rounded-lg">
              {results.map((species: GardenSpecies) => (
                <li key={species.key}>
                  <button
                    type="button"
                    onClick={() => setSelectedSpecies(species)}
                    className={`w-full text-left px-3 py-2 text-sm flex items-start justify-between gap-2 ${
                      selectedSpecies?.key === species.key
                        ? 'bg-purple-500/20 text-white'
                        : 'text-slate-300 hover:bg-white/5'
                    }`}
                  >
                    <span className="min-w-0 break-words">
                      {species.common_name || species.scientific_name || species.key}
                      {species.category && <span className="ml-2 text-xs px-1.5 py-0.5 rounded bg-white/10 text-slate-400">{species.category}</span>}
                    </span>
                    {selectedSpecies?.key === species.key && <span className="text-purple-400">✓</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {searchQuery.length >= 2 && !searchQueryObj.isLoading && results.length === 0 && (
            <p className="mt-2 text-xs text-slate-500">No species found. Try a different search.</p>
          )}
        </div>

        {/* Quantity */}
        <div className="mb-4">
          <label htmlFor="promote-quantity" className="block text-xs text-slate-400 mb-1">Number of Plants</label>
          <input
            id="promote-quantity"
            type="number"
            min="1"
            max={start.seeds_sown}
            value={quantity}
            onChange={(e) => setQuantity(Math.max(1, Number(e.target.value) || 1))}
            className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white"
          />
          <p className="mt-1 text-xs text-slate-500">Default: {start.sprouted_count} sprouted / {start.seeds_sown} sown</p>
        </div>

        {/* Location */}
        <div className="mb-4">
          <label htmlFor="promote-location" className="block text-xs text-slate-400 mb-1">Location</label>
          <select
            id="promote-location"
            value={locationId}
            onChange={(e) => setLocationId(e.target.value)}
            className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white"
          >
            <option value="">Unplaced</option>
            {locations.map((l) => (
              <option key={l.id} value={l.id}>{l.name}</option>
            ))}
          </select>
        </div>

        <div className="flex gap-3">
          <button type="button" onClick={onClose}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
            disabled={isPending}>
            Cancel
          </button>
          <button type="button" onClick={() => selectedSpecies && onConfirm(selectedSpecies, quantity, locationId)} disabled={isPending || !selectedSpecies}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50">
            {isPending ? 'Adding...' : 'Add to my plants'}
          </button>
        </div>
      </div>
    </div>
  );
}

/* Delete Confirmation Dialog */
function DeleteConfirmDialog({
  open,
  onClose,
  onConfirm,
  start,
  isPending,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  start: GardenSeedStart | null;
  isPending: boolean;
}) {
  if (!open || !start) return null;

  const displayTitle = start.batch_title || start.cultivar_name || start.plant_name || (start.seed_packet_id ? 'Packet seed' : 'Home-saved');

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="alertdialog" aria-modal="true" aria-labelledby="delete-confirm-title"
        className="bg-slate-900 border border-red-500/30 rounded-2xl p-6 w-full max-w-md"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 mb-4">
          <div className="flex-shrink-0 w-10 h-10 rounded-full bg-red-500/20 flex items-center justify-center">
            <AlertCircle size={20} className="text-red-400" />
          </div>
          <h2 id="delete-confirm-title" className="text-lg font-semibold text-white">Delete Seed Batch?</h2>
        </div>
        <p className="text-sm text-slate-300 mb-2">
          Are you sure you want to delete <strong className="text-white">{displayTitle}</strong>?
        </p>
        <p className="text-xs text-slate-500 mb-6">
          This action cannot be undone. Any germination progress and notes will be lost.
        </p>
        <div className="flex gap-3">
          <button type="button" onClick={onClose}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
            disabled={isPending}>
            Cancel
          </button>
          <button type="button" onClick={onConfirm}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-red-600 text-white hover:bg-red-500 disabled:opacity-50">
            {isPending ? 'Deleting...' : 'Delete'}
          </button>
        </div>
      </div>
    </div>
  );
}
