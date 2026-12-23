import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Plus, Sun, Droplets, Leaf, X, ChevronRight,
  ShieldAlert, RotateCw, Flower, User, Zap, Settings, Search,
  Scissors, ShoppingCart, HeartPulse,
} from 'lucide-react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'react-hot-toast';
import { api } from '../services/api';
import { saveShoppingList, readShoppingList } from '../lib/shoppingListStore';
import { createArea } from '../lib/homeSetup';
import { AREAS_KEY, FLOORS_KEY, ROOMS_KEY } from '../hooks/useRoomActions';
import { failureText } from '../lib/discoveredDevices';
import { useAuth } from '../context/AuthContext';
import { useFamilyMembers, type FamilyMember } from '../components/chat/familyDirectory';
import {
  BedGridEditor, DualSizingPanel, PlansPanel, TimelinePanel, YardMapPanel, ZoneFrostPanel,
} from '../components/garden/PlannerPanels';
import { PantryTab } from '../components/garden/PantryPanels';
import { invalidateGarden } from '../lib/gardenInvalidate';
import { PhotoInput, PhotoJournalPanel, PlantDoctorModal } from '../components/garden/PhotoJournalPanel';
import { HomeHubBindingPanel } from '../components/garden/HomeHubBindingPanel';
import { TagScanCard } from '../components/garden/TagScanCard';
import type { GardenPlant, GardenTodayTask, GardenTodaySummary, GardenSpecies, GardenLocation, GardenWeatherSummary, GardenCustomSpeciesIn, GardenSkylightOptions, HarvestLogIn, HarvestReadyItem, GardenIdentifyResult, HerbalBatch, HerbalBatchIn, HerbalBatchPatch } from '../types/api';

/* ========================= Garden Page ========================= */

export default function Garden() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const isParent = Boolean(user?.is_admin || user?.family_role === 'mother' || user?.family_role === 'father');
  // Adults and admins log and edit pantry batches; everyone may take one out.
  const isAdult = Boolean(user?.is_admin || ['mother', 'father', 'adult_child'].includes(user?.family_role ?? ''));
  const [tab, setTab] = useState<'today' | 'plants' | 'planner' | 'pantry' | 'herbal'>('today');
  const [mineOnly, setMineOnly] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [digestOpen, setDigestOpen] = useState(false);
  // Supplies the Pantry tab wants on the shopping list (opens the picker).
  const [pantrySupplies, setPantrySupplies] = useState<string[] | null>(null);
  // A scanned NFC pot sticker or QR code lands here as `?tag=<tag_id>`.
  const [searchParams, setSearchParams] = useSearchParams();
  const tagId = searchParams.get('tag');

  const todayQuery = useQuery({
    queryKey: ['garden-today', mineOnly ? 'mine' : 'all'],
    // The server filters by assignee (mine = mine or unassigned); the page must
    // ask for that, not fetch everything and pretend.
    queryFn: () => api.gardenToday({ mine: mineOnly }),
    staleTime: 60_000,
  });

  const profileQuery = useQuery({
    queryKey: ['garden-profile'],
    queryFn: () => api.gardenGetProfile(),
    staleTime: 300_000,
  });

  const plantsQuery = useQuery({
    queryKey: ['garden-plants'],
    queryFn: () => api.gardenListPlants(),
    staleTime: 60_000,
  });

  const locationsQuery = useQuery({
    queryKey: ['garden-locations'],
    queryFn: () => api.gardenListLocations(),
    staleTime: 300_000,
  });

  const streaksQuery = useQuery({
    queryKey: ['garden-streaks'],
    queryFn: () => api.gardenStreaks(),
    staleTime: 300_000,
  });

  // Phase 4: harvest
  const harvestReadyQuery = useQuery({
    queryKey: ['garden-harvest-ready'],
    queryFn: () => api.gardenHarvestReady(),
    staleTime: 60_000,
    retry: false,
  });
  const [harvestOpen, setHarvestOpen] = useState<HarvestReadyItem | null>(null);

  const today = todayQuery.data;
  const plants = plantsQuery.data ?? [];
  const locations = locationsQuery.data ?? [];
  const streaks = streaksQuery.data;
  const streak = streaks?.current_streak ?? 0;

  return (
    <div className="flex flex-col h-full w-full bg-slate-950 text-slate-200">
      <div className="flex-1 overflow-y-auto p-4 md:p-6">
        {tagId && (
          <TagScanCard
            tagId={tagId}
            onDismiss={() => {
              const next = new URLSearchParams(searchParams);
              next.delete('tag');
              setSearchParams(next, { replace: true });
            }}
          />
        )}
        <div className="mb-6 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-2xl font-bold text-white">Garden</h1>
              {streak > 0 && (
                <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-amber-500/10 border border-amber-500/20">
                  <Zap size={12} className="text-amber-400" />
                  <span className="text-xs font-semibold text-amber-300">{streak}-day streak</span>
                </div>
              )}
            </div>
            <p className="text-slate-400 text-sm">
              {plants.length} plant{plants.length !== 1 ? 's' : ''} | {today?.due_count ?? 0} due today
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setTab('today')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'today'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <Sun size={16} /> Today
            </button>
            <button
              type="button"
              onClick={() => setTab('plants')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'plants'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <Leaf size={16} /> Plants
            </button>
            <button
              type="button"
              onClick={() => setTab('planner')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'planner'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <Scissors size={16} /> Planner
            </button>
            <button
              type="button"
              onClick={() => setTab('pantry')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'pantry'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <ShoppingCart size={16} /> Pantry
            </button>
            <button
              type="button"
              onClick={() => setTab('herbal')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'herbal'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <Leaf size={16} className="text-green-400" /> Herbal
            </button>
            {tab !== 'planner' && tab !== 'pantry' && tab !== 'herbal' && (
              <div className="inline-flex items-center shrink-0 border border-white/10 rounded-lg overflow-hidden">
                <button
                  type="button"
                  onClick={() => setMineOnly(false)}
                  className={`px-3 py-2 min-h-11 text-xs font-medium transition-all ${
                    !mineOnly
                      ? 'bg-purple-600/30 text-white'
                      : 'text-slate-300 hover:bg-white/10'
                  }`}
                >
                  All
                </button>
                <button
                  type="button"
                  onClick={() => setMineOnly(true)}
                  className={`px-3 py-2 min-h-11 text-xs font-medium transition-all ${
                    mineOnly
                      ? 'bg-purple-600/30 text-white'
                      : 'text-slate-300 hover:bg-white/10'
                  }`}
                >
                  Mine
                </button>
              </div>
            )}
            {isAdult && (
              <button
                type="button"
                onClick={() => setAddOpen(true)}
                className="inline-flex items-center gap-2 px-5 py-2.5 min-h-11 bg-purple-600 hover:bg-purple-500 text-white rounded-xl text-sm font-medium transition-colors shadow-lg shadow-purple-500/25 shrink-0"
              >
                <Plus size={16} /> Add Plant
              </button>
            )}
            {isParent && (
              <button
                type="button"
                onClick={() => setDigestOpen(true)}
                className="inline-flex items-center gap-2 px-5 py-2.5 min-h-11 bg-white/10 hover:bg-white/20 text-slate-300 rounded-xl text-sm font-medium transition-colors border border-white/10 shrink-0"
              >
                <Settings size={16} /> Digest Settings
              </button>
            )}
          </div>
        </div>

        {tab === 'today' ? (
          <TodayTab
            today={today}
            locations={locations}
            mineOnly={mineOnly}
            currentUser={user?.username ?? ''}
            weather={today?.weather ?? null}
            harvestReady={harvestReadyQuery.data?.ready}
            onLogHarvest={setHarvestOpen}
          />
        ) : tab === 'plants' ? (
          <PlantsTab plants={plants} locations={locations} mineOnly={mineOnly} currentUser={user?.username ?? ''} />
        ) : tab === 'planner' ? (
          <PlannerTab locations={locations} canEdit={isParent} />
        ) : tab === 'pantry' ? (
          <PantryTab
            canEdit={isAdult}
            onAddSupplies={setPantrySupplies}
            onOpenRecipes={() => navigate('/recipes')}
          />
        ) : (
          <HerbalTab canEdit={isAdult} />
        )}

        <AddPlantModal
          open={addOpen && isAdult}
          onClose={() => setAddOpen(false)}
          locations={locations}
        />
        {isParent && (
          <DigestSettingsModal
            open={digestOpen}
            onClose={() => setDigestOpen(false)}
            initialDigestTime={profileQuery.data?.daily_digest_time ?? ''}
          />
        )}
        {pantrySupplies && (
          <AddSuppliesModal
            title="Preservation supplies"
            supplies={pantrySupplies}
            suggested={pantrySupplies}
            onClose={() => setPantrySupplies(null)}
          />
        )}
        {harvestOpen && (
          <LogHarvestModal
            open={true}
            onClose={() => setHarvestOpen(null)}
            plant={harvestOpen}
          />
        )}
      </div>
    </div>
  );
}

/* ========================= Weather Banner (Phase 3) ========================= */

function WeatherBanner({ weather }: { weather: GardenWeatherSummary | null }) {
  if (!weather) return null;
  const { rain_skipped, frost_alerts, heat_advisory, wind_advisory, summary } = weather;
  const relevant =
    rain_skipped.length > 0 ||
    frost_alerts.length > 0 ||
    heat_advisory !== null ||
    wind_advisory !== null;
  if (!relevant) return null;

  return (
    <div className="mb-4 rounded-xl border border-amber-500/30 bg-amber-500/10 p-4">
      {summary && (
        <p className="text-xs text-amber-300 mb-2">{summary}</p>
      )}
      {rain_skipped.length > 0 && (
        <div className="mb-3">
          <h3 className="text-xs font-semibold text-amber-400 mb-1">Rain skip: watering postponed</h3>
          <p className="text-sm text-amber-200 mb-1">
            {rain_skipped.map((r) => r.nickname).join(", ")}: skipped ({rain_skipped[0]?.rain_in ?? 0} in rain).
            Next care due tomorrow.
          </p>
        </div>
      )}
      {frost_alerts.length > 0 && (
        <div className="mb-3">
          <h3 className="text-xs font-semibold text-amber-400 mb-1">Frost alert: cover or bring inside</h3>
          <p className="text-sm text-amber-200 mb-1">
            {frost_alerts.map((a) => a.advice).join(" ")}
          </p>
        </div>
      )}
      {heat_advisory && (
        <div className="mb-3">
          <h3 className="text-xs font-semibold text-amber-400 mb-1">Heat advisory</h3>
          <p className="text-sm text-amber-200 mb-1">
            High {heat_advisory.high_f}°F forecast: {heat_advisory.advice}
          </p>
        </div>
      )}
      {wind_advisory && (
        <div className="mb-3">
          <h3 className="text-xs font-semibold text-amber-400 mb-1">High wind alert</h3>
          <p className="text-sm text-amber-200 mb-1">
            {wind_advisory.advice} ({wind_advisory.names.join(', ')})
          </p>
        </div>
      )}
    </div>
  );
}

/* ========================= Today Tab ========================= */

function TodayTab({
  today,
  locations,
  mineOnly,
  currentUser,
  weather,
  harvestReady,
  onLogHarvest,
}: {
  today: GardenTodaySummary | undefined;
  locations: GardenLocation[];
  mineOnly: boolean;
  currentUser: string;
  weather: GardenWeatherSummary | null;
  harvestReady: HarvestReadyItem[] | undefined;
  onLogHarvest: (item: HarvestReadyItem) => void;
}) {
  const queryClient = useQueryClient();

  const logCareMutation = useMutation({
    mutationFn: ({ plantId, action }: { plantId: string; action: string }) =>
      api.gardenLogCare(plantId, { action }),
    onSuccess: (_data, variables) => {
      invalidateGarden(queryClient, { plantId: variables.plantId });
      toast.success('Care logged');
    },
    onError: () => toast.error('Failed to log care'),
  });

  const snoozeMutation = useMutation({
    mutationFn: ({ plantId }: { plantId: string }) => api.gardenSnooze(plantId, { still_damp: true }),
    onSuccess: (_data, variables) => {
      invalidateGarden(queryClient, { plantId: variables.plantId });
      toast.success('Snoozed until tomorrow');
    },
    onError: () => toast.error('Failed to snooze'),
  });

  const waterAllMutation = useMutation({
    mutationFn: (locationId: string) => api.gardenWaterAll(locationId),
    onSuccess: () => {
      invalidateGarden(queryClient);
      toast.success('Room watered');
    },
    onError: () => toast.error('Failed to water room'),
  });

  if (!today) return <div className="text-slate-400">Loading garden today...</div>;

  const renderTask = (task: GardenTodayTask) => (
    <div
      key={task.plant_id + '-' + task.action}
      className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 px-4 py-3 rounded-xl bg-white/5 border border-white/10 mb-2"
    >
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1">
          <span className="font-semibold text-white">{task.nickname || task.common_name}</span>
          {task.common_name && task.nickname && (
            <span className="text-xs text-slate-400">{task.common_name}</span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400 mb-1">
          <Droplets size={12} className="shrink-0" />
          <span>{task.care_cue}</span>
          {task.location_name && (
            <span>| {task.location_name}</span>
          )}
          {task.toxicity_level && task.toxicity_level !== 'non_toxic' && (
            <span className="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/10 text-amber-400 border border-amber-500/20">
              {task.toxicity_level}
            </span>
          )}
          {task.assigned_to && (
            <span className="px-1.5 py-0.5 rounded text-[10px] bg-purple-500/10 text-purple-400 border border-purple-500/20">
              {task.assigned_to}
            </span>
          )}
        </div>
        {task.overdue ? (
          <div className="text-xs text-red-400 font-medium mb-1">Overdue | {task.next_due_at}</div>
        ) : (
          <div className="text-xs text-emerald-400">Due {task.next_due_at}</div>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2 shrink-0">
        <button
          type="button"
          onClick={() => logCareMutation.mutate({ plantId: task.plant_id, action: task.action })}
          className="px-3 py-1.5 min-h-11 bg-emerald-500/10 text-emerald-400 rounded-lg hover:bg-emerald-500/20 border border-emerald-500/20 text-xs font-medium transition-colors"
        >
          Done
        </button>
        <button
          type="button"
          onClick={() => snoozeMutation.mutate({ plantId: task.plant_id })}
          className="px-3 py-1.5 min-h-11 bg-amber-500/10 text-amber-400 rounded-lg hover:bg-amber-500/20 border border-amber-500/20 text-xs font-medium transition-colors"
        >
          Still damp
        </button>
      </div>
    </div>
  );

  const byRoom = today.by_room ?? {};
  const roomEntries = Object.entries(byRoom);

  // Phase 4: Ready to Harvest strip
  const readyItems = harvestReady ?? [];
  const readyNotInCooldown = readyItems.filter((r) => !r.in_cooldown);

  // Apply mineOnly filter to room entries: show plants assigned to current user or unassigned.
  const filteredEntries = mineOnly
    ? roomEntries.map(([roomName, tasks]) => [
        roomName,
        (tasks as GardenTodayTask[]).filter((t) => t.assigned_to === currentUser || !t.assigned_to),
      ] as [string, GardenTodayTask[]])
    : roomEntries.map(([name, tasks]) => [name, tasks as GardenTodayTask[]] as [string, GardenTodayTask[]]);

  return (
    <div className="space-y-6">
      <WeatherBanner weather={weather} />

      {/* Phase 4: Ready to Harvest strip */}
      {readyItems.length > 0 && (
        <section className="mb-6">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-2">
              <Scissors size={18} className="text-emerald-400" />
              <h2 className="text-sm font-semibold text-white uppercase tracking-wider">
                Ready to Harvest
              </h2>
              <span className="text-xs px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400">
                {readyItems.length}
              </span>
            </div>
            {readyNotInCooldown.length > 0 && (
              <button
                type="button"
                onClick={() => onLogHarvest(readyNotInCooldown[0])}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 min-h-11 bg-emerald-500/10 text-emerald-400 rounded-lg hover:bg-emerald-500/20 border border-emerald-500/20 text-xs font-medium transition-colors shrink-0"
              >
                <Leaf size={12} /> Log Harvest
              </button>
            )}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {readyItems.map((item) => (
              <div
                key={item.plant_id}
                className={`p-3 rounded-xl border ${item.in_cooldown ? 'border-amber-500/30 bg-amber-500/5' : 'border-emerald-500/30 bg-emerald-500/5'}`}
              >
                <div className="flex items-start justify-between gap-2 mb-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-white">{item.nickname || item.common_name}</span>
                    {item.in_cooldown && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-400 border border-amber-500/30">
                        Cooldown
                      </span>
                    )}
                  </div>
                  <span className={`text-[10px] px-1.5 py-0.5 rounded shrink-0 ${item.in_cooldown ? 'bg-amber-500/20 text-amber-400 border border-amber-500/30' : 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30'}`}>
                    {item.category}
                  </span>
                </div>
                <p className="text-xs text-slate-400 mb-2">{item.common_name}</p>
                {item.culinary_aliases.length > 0 && (
                  <p className="text-xs text-slate-500 mb-2">
                    {item.culinary_aliases.slice(0, 3).join(', ')}{item.culinary_aliases.length > 3 ? '...' : ''}
                  </p>
                )}
                {item.in_cooldown && item.cooldown_until && (
                  <p className="text-xs text-amber-300 mb-2">
                    Ready again {new Date(item.cooldown_until).toLocaleDateString()}
                  </p>
                )}
                {!item.in_cooldown && (
                  <button
                    type="button"
                    onClick={() => onLogHarvest(item)}
                    className="w-full px-3 py-2 min-h-11 bg-emerald-500/10 text-emerald-400 rounded-lg hover:bg-emerald-500/20 border border-emerald-500/20 text-xs font-medium transition-colors"
                  >
                    Log Harvest
                  </button>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {today.due_count === 0 && readyItems.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400">
          <Flower size={48} className="mb-4 opacity-50" />
          <h3 className="text-lg font-medium text-slate-300">All caught up</h3>
          <p className="text-sm text-slate-500 mt-1">No plants need care today. Add some plants to get started.</p>
        </div>
      ) : (
        <>
          {filteredEntries.map(([roomName, tasks]) => {
            if (tasks.length === 0) return null;
            const room = locations.find((l) => l.name === roomName);
            return (
              <section key={roomName} className="mb-6">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div className="flex items-center gap-2">
                    <Droplets size={18} className="text-emerald-400" />
                    <h2 className="text-sm font-semibold text-white uppercase tracking-wider">
                      {roomName}
                    </h2>
                    <span className="text-xs px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400">
                      {tasks.length}
                    </span>
                  </div>
                  {room?.id && (
                    <button
                      type="button"
                      onClick={() => waterAllMutation.mutate(room.id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 min-h-11 bg-emerald-500/10 text-emerald-400 rounded-lg hover:bg-emerald-500/20 border border-emerald-500/20 text-xs font-medium transition-colors shrink-0"
                    >
                      <Droplets size={12} /> Water room
                    </button>
                  )}
                </div>
                <div className="space-y-0">{tasks.map(renderTask)}</div>
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}

/* ========================= Plants Tab ========================= */

function PlantsTab({ plants, locations, mineOnly, currentUser }: { plants: GardenPlant[]; locations: GardenLocation[]; mineOnly: boolean; currentUser: string }) {
  const [filter, setFilter] = useState<'all' | 'houseplant' | 'herb' | 'outdoor'>('all');

  const locationMap = new Map(locations.map((l) => [l.id, l.name]));

  const FILTERS: Array<'all' | 'houseplant' | 'herb' | 'outdoor'> = ['all', 'houseplant', 'herb', 'outdoor'];

  const filtered = plants.filter((p) => {
    if (mineOnly && p.assigned_to !== currentUser && p.assigned_to != null && p.assigned_to !== '') return false;
    if (filter === 'outdoor') return ['vegetable', 'fruit', 'flower'].includes(p.category);
    if (filter !== 'all' && p.category !== filter) return false;
    return true;
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            onClick={() => setFilter(f)}
            className={`inline-flex items-center px-3.5 py-2 min-h-11 rounded-full text-sm font-medium transition-all ${
              filter === f
                ? 'bg-purple-600 text-white'
                : 'bg-white/5 text-slate-300 hover:bg-white/10'
            }`}
          >
            {f.charAt(0).toUpperCase() + f.slice(1)}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {filtered.length === 0 ? (
          <div className="col-span-full flex flex-col items-center justify-center py-16 text-slate-400">
            <Flower size={48} className="mb-4 opacity-50" />
            <h3 className="text-lg font-medium text-slate-300">No plants yet</h3>
            <p className="text-sm text-slate-500 mt-1">Add your first plant to start tracking care.</p>
          </div>
        ) : (
          filtered.map((plant) => (
            <PlantCard key={plant.id} plant={plant} locationName={locationMap.get(plant.location_id || '')} />
          ))
        )}
      </div>
    </div>
  );
}

/** "Due today" / "Overdue | 2 days" / "Next care: Mar 4" for a plant's next rule. */
function formatNextCare(nextDueAt: string | null | undefined): string | null {
  if (!nextDueAt) return null;
  const due = new Date(nextDueAt);
  if (Number.isNaN(due.getTime())) return null;
  const now = new Date();
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOfDay(due) - startOfDay(now)) / 86_400_000);
  if (days === 0) return 'Due today';
  if (days < 0) return `Overdue | ${Math.abs(days)} day${Math.abs(days) === 1 ? '' : 's'}`;
  return `Next care: ${due.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
}

function PlantCard({ plant, locationName }: { plant: GardenPlant; locationName: string | undefined }) {
  const navigate = useNavigate();
  const family = useFamilyMembers();
  const caregiverName = plant.assigned_to
    ? family.find((m) => m.username.toLowerCase() === plant.assigned_to!.toLowerCase())?.display_name ?? plant.assigned_to
    : null;
  const skylightName = plant.skylight_assignee
    ? family.find((m) => m.username.toLowerCase() === plant.skylight_assignee!.toLowerCase())?.display_name ?? plant.skylight_assignee
    : null;
  const nextCare = formatNextCare(plant.next_due_at);
  const overdue = (nextCare ?? '').startsWith('Overdue');

  const getStatusColor = () => {
    switch (plant.status) {
      case 'active': return 'text-emerald-400';
      case 'dormant': return 'text-amber-400';
      case 'archived': return 'text-slate-500';
      default: return 'text-slate-400';
    }
  };

  return (
    <div
      onClick={() => navigate(`/garden/plants/${plant.id}`)}
      data-focus-id={`plant-${plant.id}`}
      className="group bg-white/5 border border-white/10 rounded-xl p-4 hover:border-purple-500/50 hover:bg-white/10 transition-colors cursor-pointer pointer-coarse:min-h-[140px]"
    >
      <div className="flex items-start justify-between mb-3">
        <div className="flex items-center gap-2">
          <Flower size={18} className="text-slate-400 shrink-0" />
          <h3 className="font-semibold text-white truncate max-w-[200px]">{plant.nickname || plant.species_ref}</h3>
        </div>
        <span className={`text-[10px] px-2 py-0.5 rounded ${getStatusColor()} border`}>
          {plant.status}
        </span>
      </div>
      <p className="text-xs text-slate-400 mb-3 truncate">{plant.species?.common_name || plant.species_ref}</p>
      <div className="flex items-center justify-between text-xs text-slate-500 mb-3">
        <span>{locationName || 'Unplaced'}</span>
        <span>{plant.category}</span>
      </div>
      {caregiverName && (
        <div className="flex items-center gap-2 text-xs text-slate-400 mb-3">
          <User size={12} />
          <span>Assigned: {caregiverName}</span>
        </div>
      )}
      {plant.skylight_sync_enabled && (
        <div className="flex items-center gap-2 text-xs text-sky-300/80 mb-3" title="This plant's watering is a Skylight chore">
          <RotateCw size={12} />
          <span>Skylight{skylightName ? ` | ${skylightName}` : ''}</span>
        </div>
      )}
      <div className="flex items-center gap-2 pt-3 border-t border-white/5 flex-wrap">
        <Droplets size={14} className={overdue ? 'text-amber-400' : 'text-slate-400'} />
        <span className={`text-sm ${overdue ? 'text-amber-300' : 'text-slate-300'}`}>
          {nextCare ?? 'No care scheduled'}
        </span>
        {typeof plant.live_moisture_pct === 'number' && (
          <span
            className={`ml-auto text-[11px] px-2 py-0.5 rounded-full border ${
              plant.live_moisture_pct < 30
                ? 'bg-amber-500/15 border-amber-500/30 text-amber-200'
                : 'bg-sky-500/15 border-sky-500/30 text-sky-200'
            }`}
            title="Live soil moisture from Home Hub"
          >
            💧 {plant.live_moisture_pct}%
          </span>
        )}
      </div>
    </div>
  );
}

/* ========================= Planner Tab (Phase 5) ========================= */

function PlannerTab({
  locations, canEdit,
}: {
  locations: GardenLocation[];
  /** Parents and admins may bind a bed's hardware. */
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();

  // Zone & frost profile (loaded on mount; never auto-detect).
  const profileQuery = useQuery({
    queryKey: ['garden-profile'],
    queryFn: () => api.gardenGetProfile(),
    staleTime: 300_000,
    retry: false,
  });

  const plansQuery = useQuery({
    queryKey: ['garden-plans'],
    queryFn: () => api.gardenListPlans(),
    staleTime: 120_000,
    retry: false,
  });
  const plans = plansQuery.data?.plans ?? [];

  const speciesQuery = useQuery({
    queryKey: ['garden-species', 'planner'],
    queryFn: () => api.gardenListSpecies({ limit: 500 }),
    staleTime: 600_000,
    retry: false,
  });

  const [activePlanId, setActivePlanId] = useState<string | null>(null);
  const [openBed, setOpenBed] = useState<GardenLocation | null>(null);
  // A bed tapped before any plan exists: offer to make one rather than ignore it.
  const [planPromptBed, setPlanPromptBed] = useState<GardenLocation | null>(null);

  const createPlanMutation = useMutation({
    mutationFn: () => {
      const year = new Date().getFullYear();
      return api.gardenCreatePlan({ name: `${year} Garden`, season: 'spring_summer', year });
    },
    onSuccess: (plan) => {
      setActivePlanId(plan.id);
      void queryClient.invalidateQueries({ queryKey: ['garden-plans'] });
      toast.success(`${plan.name} created`);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  // A plan that no longer exists falls back to the first (during render).
  const firstPlanId = plans[0]?.id ?? null;
  if (!plans.some((plan) => plan.id === activePlanId) && activePlanId !== firstPlanId) {
    setActivePlanId(firstPlanId);
  }

  const bedLocations = locations.filter((location) =>
    // Every outdoor place a plan can plant in -- a trellis and an orchard are
    // as plantable as a raised bed, and used to be invisible here.
    ['raised_bed', 'in_ground', 'container', 'trellis', 'greenhouse', 'orchard'].includes(location.kind),
  );
  const activePlan = plans.find((plan) => plan.id === activePlanId) ?? null;

  return (
    <div className="space-y-6">
      <ZoneFrostPanel profile={profileQuery.data} />

      <DualSizingPanel
        familySize={profileQuery.data?.family_size ?? null}
        species={speciesQuery.data?.results ?? []}
      />

      <PlansPanel
        plans={plans}
        activePlanId={activePlanId}
        onSelect={setActivePlanId}
        onChanged={() => void queryClient.invalidateQueries({ queryKey: ['garden-plans'] })}
      />

      <YardMapPanel
        beds={bedLocations}
        onOpenBed={(bed) => {
          // Planting needs a plan; say so instead of doing nothing at all.
          if (!activePlanId) {
            setPlanPromptBed(bed);
            return;
          }
          setOpenBed(bed);
        }}
      />

      {planPromptBed && !activePlanId && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 pointer-coarse:p-5">
          <p className="text-sm text-amber-200">
            Create a seasonal plan to start planting <span className="font-semibold">{planPromptBed.name}</span>.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => {
                setPlanPromptBed(null);
                void createPlanMutation.mutate();
              }}
              disabled={createPlanMutation.isPending}
              className="inline-flex items-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-amber-500 text-slate-950 text-sm font-medium hover:bg-amber-400 disabled:opacity-50"
            >
              <Plus size={16} /> Create a plan
            </button>
            <button
              type="button"
              onClick={() => setPlanPromptBed(null)}
              className="inline-flex items-center px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 text-sm hover:bg-white/10"
            >
              Not now
            </button>
          </div>
        </div>
      )}

      {activePlanId && openBed && (
        <BedGridEditor
          key={openBed.id}
          planId={activePlanId}
          bed={openBed}
          canEdit={canEdit}
          species={speciesQuery.data?.results ?? []}
          onClose={() => setOpenBed(null)}
        />
      )}

      {activePlanId && activePlan && (
        <TimelinePanel planId={activePlanId} planYear={activePlan.year} />
      )}
    </div>
  );
}

/* ========================= Add Supplies to Shopping List (Phase 4) ========================= */

/** Garden/preservation supplies to offer adding to the shopping list. */
const GARDEN_SUPPLIES = [
  'Potting mix',
  'Seeds',
  'Compost',
  'Fertilizer',
  'Mulch',
  'Plant labels',
  'Watering can',
  'Pruning shears',
];

/** The supplies this plant suggests, most relevant first. */
function suppliesFor(plant: GardenPlant): string[] {
  const species = plant.species;
  const supplies = [...GARDEN_SUPPLIES];
  if (plant.category === 'herb' && species?.herb_preservation_tips) {
    supplies.push('Herb drying supplies');
  }
  if (['vegetable', 'fruit'].includes(plant.category)) {
    supplies.push('Canning jars', 'Freezer bags');
  }
  return supplies;
}

/** The first few are pre-ticked: the ones this plant most likely needs. */
function suggestedSupplies(plant: GardenPlant): string[] {
  const supplies = suppliesFor(plant);
  const likely = [supplies[0], supplies[3], plant.category === 'houseplant' ? 'Plant labels' : 'Seeds'];
  return [...new Set(likely.filter(Boolean))];
}

async function addSuppliesToShoppingList(chosen: string[]) {
  const supplies = chosen;

  try {
    const existing = await readShoppingList();
    let content = '';
    if (existing.exists && existing.text) {
      content = existing.text;
    }
    const lines = content.split('\n');
    const already = new Set(lines.map(l => l.replace(/^-\s*\[[ xX]\]\s*/, '').trim()).filter(Boolean));
    const toAdd = supplies.filter(s => !already.has(s));
    if (toAdd.length === 0) {
      toast.success('All supplies already on the list');
      return;
    }
    const newLines = [...lines.filter(l => l.trim()), ...toAdd.map(s => `- [ ] ${s}`), ''];
    await saveShoppingList(newLines.join('\n'), existing.exists);
    toast.success(`Added ${toAdd.length} supply(ies) to shopping list`);
  } catch {
    toast.error('Could not add supplies to shopping list');
  }
}

/* ========================= Edit Plant ========================= */

function EditPlantModal({ plant, onClose }: { plant: GardenPlant; onClose: () => void }) {
  const queryClient = useQueryClient();
  const locationsQuery = useQuery({
    queryKey: ['garden-locations'],
    queryFn: () => api.gardenListLocations(),
    staleTime: 300_000,
  });
  const [nickname, setNickname] = useState(plant.nickname ?? '');
  const [locationId, setLocationId] = useState(plant.location_id ?? '');
  const [potSize, setPotSize] = useState(plant.pot_size_in != null ? String(plant.pot_size_in) : '');
  const [potMaterial, setPotMaterial] = useState(plant.pot_material ?? '');
  const [hasDrainage, setHasDrainage] = useState(plant.has_drainage);
  const [windowDirection, setWindowDirection] = useState(plant.window_direction ?? '');
  const [distance, setDistance] = useState(plant.distance_from_window != null ? String(plant.distance_from_window) : '');
  const [notes, setNotes] = useState(plant.notes ?? '');

  const save = useMutation({
    mutationFn: () => api.gardenPatchPlant(plant.id, {
      nickname: nickname.trim() || null,
      location_id: locationId || null,
      pot_size_in: potSize ? Number(potSize) : null,
      pot_material: potMaterial || null,
      has_drainage: hasDrainage,
      window_direction: windowDirection || null,
      distance_from_window: distance ? Number(distance) : null,
      notes: notes.trim() || null,
    }),
    onSuccess: () => {
      for (const key of [['garden-plant', plant.id], ['garden-plants'], ['garden-today']]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      toast.success('Plant updated');
      onClose();
    },
    onError: (err) => toast.error(failureText(err)),
  });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Edit Plant"
        className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold text-white">Edit Plant</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
          <div>
            <label htmlFor="garden-edit-nickname" className="block text-xs text-slate-400 mb-1">Personal name</label>
            <input id="garden-edit-nickname" value={nickname} onChange={(e) => setNickname(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div>
            <label htmlFor="garden-edit-room" className="block text-xs text-slate-400 mb-1">Room</label>
            <select id="garden-edit-room" value={locationId} onChange={(e) => setLocationId(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Unplaced</option>
              {(locationsQuery.data ?? []).map((place) => (
                <option key={place.id} value={place.id}>{place.name}</option>
              ))}
            </select>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="garden-edit-pot-size" className="block text-xs text-slate-400 mb-1">Pot size (in)</label>
              <input id="garden-edit-pot-size" type="number" min="0" value={potSize} onChange={(e) => setPotSize(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
            <div>
              <label htmlFor="garden-edit-pot-material" className="block text-xs text-slate-400 mb-1">Pot material</label>
              <select id="garden-edit-pot-material" value={potMaterial} onChange={(e) => setPotMaterial(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
                <option value="">-</option>
                <option value="terracotta">Terracotta</option>
                <option value="plastic">Plastic</option>
                <option value="ceramic">Ceramic</option>
                <option value="fabric">Fabric</option>
              </select>
            </div>
          </div>
          <label className="flex items-center gap-2 min-h-11 text-sm text-slate-300">
            <input type="checkbox" checked={hasDrainage} onChange={(e) => setHasDrainage(e.target.checked)}
              className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
            Has drainage
          </label>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="garden-edit-window" className="block text-xs text-slate-400 mb-1">Window</label>
              <select id="garden-edit-window" value={windowDirection} onChange={(e) => setWindowDirection(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
                <option value="">-</option>
                {['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw'].map((dir) => (
                  <option key={dir} value={dir}>{dir.toUpperCase()}</option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="garden-edit-distance" className="block text-xs text-slate-400 mb-1">Distance (ft)</label>
              <input id="garden-edit-distance" type="number" min="0" value={distance} onChange={(e) => setDistance(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" />
            </div>
          </div>
          <div>
            <label htmlFor="garden-edit-notes" className="block text-xs text-slate-400 mb-1">Notes</label>
            <textarea id="garden-edit-notes" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white" />
          </div>
          <div className="flex gap-3">
            <button type="button" onClick={onClose}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10">
              Cancel
            </button>
            <button type="submit" disabled={save.isPending}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50">
              {save.isPending ? 'Saving...' : 'Save'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* ========================= Supplies picker ========================= */

function SuppliesPickerModal({ plant, onClose }: { plant: GardenPlant; onClose: () => void }) {
  return (
    <AddSuppliesModal
      title="Add Supplies"
      supplies={suppliesFor(plant)}
      suggested={suggestedSupplies(plant)}
      onClose={onClose}
    />
  );
}

/** Pick from any supply list and put the ticked ones on the family shopping list. */
function AddSuppliesModal({
  title, supplies, suggested, onClose,
}: {
  title: string;
  supplies: string[];
  suggested: string[];
  onClose: () => void;
}) {
  const [chosen, setChosen] = useState<string[]>(suggested);
  const [busy, setBusy] = useState(false);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Add supplies to the shopping list"
        className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-2">
          <h2 className="text-xl font-bold text-white">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <p className="text-xs text-slate-400 mb-4">Tick what you need; it goes on the family shopping list.</p>
        <div className="space-y-1">
          {supplies.map((item) => {
            const id = `supply-${item.replace(/\s+/g, '-').toLowerCase()}`;
            const checked = chosen.includes(item);
            return (
              <label key={item} htmlFor={id} className="flex items-center gap-3 min-h-11 px-2 rounded-lg hover:bg-white/5 text-sm text-slate-200">
                <input id={id} type="checkbox" checked={checked}
                  onChange={(e) => setChosen((prev) => e.target.checked ? [...prev, item] : prev.filter((s) => s !== item))}
                  className="rounded bg-slate-800 border-slate-600 text-purple-600 focus:ring-purple-500" />
                {item}
              </label>
            );
          })}
        </div>
        <div className="mt-5 flex gap-3">
          <button type="button" onClick={onClose}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10">
            Cancel
          </button>
          <button type="button" disabled={busy || chosen.length === 0}
            onClick={async () => {
              setBusy(true);
              try {
                await addSuppliesToShoppingList(chosen);
                onClose();
              } finally {
                setBusy(false);
              }
            }}
            className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-amber-500 text-slate-950 font-medium hover:bg-amber-400 disabled:opacity-50">
            {busy ? 'Adding...' : `Add ${chosen.length} item${chosen.length === 1 ? '' : 's'}`}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ========================= Skylight Plant Chore (two-way care sync) ========================= */

function SkylightChorePanel({
  plant,
  options,
  family,
}: {
  plant: GardenPlant;
  options: GardenSkylightOptions;
  family: FamilyMember[];
}) {
  const queryClient = useQueryClient();
  const displayName = (username: string | null | undefined) =>
    (username && family.find((m) => m.username.toLowerCase() === username.toLowerCase())?.display_name) || username || '';
  const [assignee, setAssignee] = useState(() => options.eligible_assignees.find((a) => a.is_self)?.username ?? options.eligible_assignees[0]?.username ?? '');
  const [title, setTitle] = useState(`Water ${plant.nickname || plant.species?.common_name || 'plant'}`);
  const [repeat, setRepeat] = useState('weekly');

  const refresh = () => {
    for (const key of [['garden-skylight-options', plant.id], ['garden-plant', plant.id], ['garden-plants']]) {
      void queryClient.invalidateQueries({ queryKey: key });
    }
  };

  const create = useMutation({
    mutationFn: () => api.gardenCreateSkylightChore(plant.id, {
      assignee_username: assignee,
      title: title.trim(),
      repeat,
    }),
    onSuccess: (data) => {
      toast.success(`Skylight chore assigned to ${data.chore.skylight_name}`);
      refresh();
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const remove = useMutation({
    mutationFn: () => api.gardenDeleteSkylightChore(plant.id),
    onSuccess: () => {
      toast.success('Skylight chore removed');
      refresh();
    },
    onError: (err) => toast.error(failureText(err)),
  });

  if (plant.skylight_sync_enabled) {
    return (
      <div className="bg-white/5 border border-white/10 rounded-xl p-4">
        <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Skylight Chore</h3>
        <p className="text-sm text-slate-300">
          Assigned to <span className="text-white font-medium">{displayName(plant.skylight_assignee)}</span> on the Skylight chore chart.
        </p>
        <p className="mt-1 text-xs text-slate-400">Checking it off in Skylight automatically logs watering here.</p>
        <button
          type="button"
          onClick={() => remove.mutate()}
          disabled={remove.isPending}
          className="mt-3 inline-flex items-center px-4 py-2 min-h-11 rounded-lg bg-red-500/10 text-red-300 hover:bg-red-500/20 border border-red-500/20 text-sm disabled:opacity-50"
        >
          {remove.isPending ? 'Removing...' : 'Remove from Skylight'}
        </button>
      </div>
    );
  }

  return (
    <div className="bg-white/5 border border-white/10 rounded-xl p-4">
      <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Skylight Chore</h3>
      {!options.skylight_configured ? (
        <p className="text-sm text-slate-400">
          Skylight is not connected yet. Add it on Devices &gt; Integrations, then this plant's watering can appear on the family chore chart.
        </p>
      ) : (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (assignee) create.mutate();
          }}
        >
          <div>
            <label htmlFor="garden-skylight-assignee" className="block text-xs text-slate-400 mb-1">Assign Skylight chore to</label>
            <select
              id="garden-skylight-assignee"
              value={assignee}
              onChange={(e) => setAssignee(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {options.eligible_assignees.map((who) => (
                <option key={who.username} value={who.username} disabled={!who.skylight_name}>
                  {who.display_name}{who.is_self ? ' (You)' : ''}{who.family_role ? ` (${who.family_role})` : ''}
                  {who.skylight_name ? '' : ' (not on the Skylight chart)'}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="garden-skylight-title" className="block text-xs text-slate-400 mb-1">Chore title</label>
            <input
              id="garden-skylight-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="garden-skylight-repeat" className="block text-xs text-slate-400 mb-1">Repeat</label>
            <select
              id="garden-skylight-repeat"
              value={repeat}
              onChange={(e) => setRepeat(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              <option value="weekly">weekly</option>
              <option value="FREQ=DAILY;INTERVAL=3">every 3 days</option>
              <option value="daily">daily</option>
              <option value="once">once</option>
            </select>
          </div>
          <button
            type="submit"
            disabled={create.isPending || !assignee}
            className="inline-flex items-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50 text-sm font-medium"
          >
            {create.isPending ? 'Adding...' : 'Assign as Skylight Chore'}
          </button>
        </form>
      )}
    </div>
  );
}



export function PlantDetail() {
  const { id } = useParams();
  const { user } = useAuth();
  // `?journal=1` is where a scanned tag's "Add photo" lands: bring the journal
  // into view instead of leaving the person at the top of a long page.
  const [searchParams] = useSearchParams();
  const wantsJournal = searchParams.get('journal') === '1';
  const canEdit = Boolean(user?.is_admin || ['mother', 'father', 'adult_child'].includes(user?.family_role ?? ''));
  // Re-assigning care is a parent/admin decision (services/garden agrees); the
  // adult looking after the plant can still log care and link its chore.
  const canAssign = Boolean(user?.is_admin || ['mother', 'father'].includes(user?.family_role ?? ''));
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const family = useFamilyMembers();
  const [harvestOpen, setHarvestOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [suppliesOpen, setSuppliesOpen] = useState(false);
  const [doctorOpen, setDoctorOpen] = useState(false);

  const plantQuery = useQuery({
    queryKey: ['garden-plant', id],
    queryFn: () => api.gardenGetPlant(id!),
    enabled: !!id,
  });

  const plant = plantQuery.data;

  useEffect(() => {
    // Waits for the plant: arriving from a tag card, the page is still loading
    // when the effect first runs, and there is no journal to scroll to yet.
    if (!wantsJournal || !plant) return;
    const node = document.getElementById('garden-journal');
    node?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [wantsJournal, plant?.id]);

  const skylightQuery = useQuery({
    queryKey: ['garden-skylight-options', id],
    queryFn: () => api.gardenSkylightOptions(id!),
    enabled: !!id && !!plant,
    retry: false,
  });

  const assignMutation = useMutation({
    mutationFn: (body: Parameters<typeof api.gardenAssignPlant>[1]) => api.gardenAssignPlant(id!, body),
    onSuccess: () => {
      for (const key of [
        ['garden-plant', id],
        ['garden-plants'],
        ['garden-today'],
        ['garden-skylight-options', id],
      ]) void queryClient.invalidateQueries({ queryKey: key });
      toast.success('Assignment updated');
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: () => api.gardenDeletePlant(id!),
    onSuccess: () => {
      for (const key of [['garden-plants'], ['garden-today'], ['garden-streaks']]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      toast.success('Plant deleted');
      navigate('/garden');
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const logsQuery = useQuery({
    queryKey: ['garden-plant-logs', id],
    queryFn: () => api.gardenGetPlantLogs(id!),
    enabled: !!id,
  });

  const logs = logsQuery.data?.logs ?? [];

  // Phase 4: harvest log for this plant.
  const harvestsQuery = useQuery({
    queryKey: ['garden-harvests', id],
    queryFn: () => api.gardenListHarvests({ plant_id: id }),
    enabled: !!id,
  });
  const harvests = harvestsQuery.data?.harvests ?? [];

  if (plantQuery.isLoading) return <div className="p-4 text-slate-400">Loading plant...</div>;
  if (!plant) return <div className="p-4 text-slate-400">Plant not found</div>;

  return (
    <div className="p-4 md:p-6 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">{plant.nickname || plant.species_ref}</h1>
          <p className="text-slate-400 text-sm">{plant.species?.common_name || plant.species_ref}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canEdit && (
            <>
              <button
                type="button"
                onClick={() => setEditOpen(true)}
                className="inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 shrink-0"
              >
                <Settings size={16} /> Edit Plant
              </button>
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg bg-red-500/10 text-red-300 hover:bg-red-500/20 border border-red-500/20 shrink-0"
              >
                <X size={16} /> Delete
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => navigate('/garden')}
            className="inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 shrink-0"
          >
            <X size={16} /> Back
          </button>
        </div>
      </div>

      {confirmDelete && (
        <div role="alertdialog" aria-label="Delete plant" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4">
          <p className="text-sm text-red-200">
            Delete {plant.nickname || plant.species?.common_name || plant.species_ref}? Its care history is removed with it.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => deleteMutation.mutate()}
              disabled={deleteMutation.isPending}
              className="inline-flex items-center px-4 py-2 min-h-11 rounded-lg bg-red-600 text-white text-sm font-medium hover:bg-red-500 disabled:opacity-50"
            >
              {deleteMutation.isPending ? 'Deleting...' : 'Yes, delete it'}
            </button>
            <button
              type="button"
              onClick={() => setConfirmDelete(false)}
              className="inline-flex items-center px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 text-sm hover:bg-white/10"
            >
              Keep it
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
        <div className="bg-white/5 border border-white/10 rounded-xl p-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Care Sheet</h3>
          <div className="space-y-3 text-sm text-slate-300">
            <div className="flex justify-between">
              <span>Watering:</span>
              <span className="text-white">{plant.species?.watering_method || '-'}</span>
            </div>
            <div className="flex justify-between">
              <span>Dryness cue:</span>
              <span className="text-white">{plant.species?.dryness_cue || '-'}</span>
            </div>
            <div className="flex justify-between">
              <span>Water quality:</span>
              <span className="text-white">{plant.species?.water_quality || '-'}</span>
            </div>
            <div className="flex justify-between">
              <span>Light:</span>
              <span className="text-white">{plant.species?.light_level || '-'}</span>
            </div>
            <div className="flex justify-between">
              <span>Misting:</span>
              <span className="text-white">{plant.species?.misting_rule || '-'}</span>
            </div>
            {plant.category === 'herb' && plant.species?.pinching_bolting_notes && (
              <div className="flex justify-between">
                <span>Pinching / Bolting:</span>
                <span className="text-emerald-400">{plant.species.pinching_bolting_notes}</span>
              </div>
            )}
            {plant.category === 'herb' && plant.species?.herb_preservation_tips && (
              <div className="flex justify-between">
                <span>Preservation:</span>
                <span className="text-amber-400">{plant.species.herb_preservation_tips}</span>
              </div>
            )}
          </div>
        </div>

        <div className="bg-white/5 border border-white/10 rounded-xl p-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Toxicity</h3>
          <div className="flex items-center gap-2">
            <ShieldAlert size={16} />
            <span className="text-sm text-slate-300">
              {plant.species?.toxicity_level || 'Unknown'}{plant.species?.toxicity_notes ? `: ${plant.species.toxicity_notes}` : ''}
            </span>
          </div>
          <div className="mt-3">
            <h4 className="text-xs font-semibold text-slate-500 mb-1">Common pests</h4>
            <p className="text-sm text-slate-300">{plant.species?.common_pests || '-'}</p>
          </div>
        </div>

        <div className="bg-white/5 border border-white/10 rounded-xl p-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Pot & Placement</h3>
          <div className="space-y-3 text-sm text-slate-300">
            <div className="flex justify-between">
              <span>Pot:</span>
              <span className="text-white">{plant.pot_size_in} in {plant.pot_material || ''}</span>
            </div>
            <div className="flex justify-between">
              <span>Drainage:</span>
              <span className={plant.has_drainage ? 'text-emerald-400' : 'text-red-400'}>
                {plant.has_drainage ? 'Yes' : 'No (water sparingly)'}
              </span>
            </div>
            <div className="flex justify-between">
              <span>Window:</span>
              <span className="text-white">{plant.window_direction || '-'}</span>
            </div>
            <div className="flex justify-between">
              <span>Distance:</span>
              <span className="text-white">{plant.distance_from_window != null ? plant.distance_from_window + ' ft' : '-'}</span>
            </div>
          </div>
        </div>
      </div>

      {(canEdit || plant.assigned_to) && (
        <div className="bg-white/5 border border-white/10 rounded-xl p-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Care Assignment</h3>
          {canAssign ? (
            <div className="flex flex-wrap items-center gap-3">
              <label htmlFor="garden-assigned-to" className="text-xs text-slate-400 w-24">Assigned to</label>
              <select
                id="garden-assigned-to"
                value={plant.assigned_to || ''}
                onChange={(e) => assignMutation.mutate({ assigned_to: e.target.value || null })}
                className="flex-1 min-w-[12rem] px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
              >
                <option value="">Unassigned</option>
                {family.map((member) => (
                  <option key={member.username} value={member.username}>
                    {member.display_name}{member.family_role ? ` (${member.family_role})` : ''}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <p className="text-sm text-slate-300">
              Cared for by{' '}
              <span className="text-white font-medium">
                {family.find((m) => m.username.toLowerCase() === (plant.assigned_to ?? '').toLowerCase())?.display_name
                  ?? plant.assigned_to}
              </span>
              <span className="block text-xs text-slate-400 mt-1">
                A parent or admin can change who looks after this plant.
              </span>
            </p>
          )}
        </div>
      )}

      {skylightQuery.data?.can_assign_skylight && (
        <SkylightChorePanel plant={plant} options={skylightQuery.data} family={family} />
      )}

      <div className="bg-white/5 border border-white/10 rounded-xl p-4">
        <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Quick Care</h3>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {['water', 'fertilize', 'mist', 'rotate'].map((action) => (
            <button
              key={action}
              type="button"
              onClick={() => {
                api.gardenLogCare(plant.id, { action }).then(() => {
                  queryClient.invalidateQueries({ queryKey: ['garden-today'] });
                  queryClient.invalidateQueries({ queryKey: ['garden-plants'] });
                  queryClient.invalidateQueries({ queryKey: ['garden-plant-logs', id] });
                  toast.success(`${action} logged`);
                }).catch(() => toast.error('Failed to log care'));
              }}
              className="inline-flex items-center justify-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 text-sm transition-colors"
            >
              <RotateCw size={14} className="shrink-0" />
              {action.charAt(0).toUpperCase() + action.slice(1)}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setDoctorOpen(true)}
            className="col-span-2 sm:col-span-2 inline-flex items-center justify-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-sky-500/10 text-sky-300 hover:bg-sky-500/20 border border-sky-500/20 text-sm transition-colors"
          >
            <HeartPulse size={14} className="shrink-0" />
            <span>Plant Doctor</span>
          </button>
          {['herb', 'vegetable', 'fruit'].includes(plant.category) && (
            <button
              type="button"
              onClick={() => setHarvestOpen(true)}
              className="col-span-2 sm:col-span-2 inline-flex items-center justify-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20 border border-emerald-500/20 text-sm transition-colors"
            >
              <Scissors size={14} className="shrink-0" />
              <span>Log Harvest</span>
              {plant.regrowth_cooldown_days && plant.last_harvested_at && (
                <span className="text-[10px] text-emerald-200">
                  ({plant.regrowth_cooldown_days}d cooldown)
                </span>
              )}
            </button>
          )}
          <button
            type="button"
            onClick={() => setSuppliesOpen(true)}
            className="col-span-2 sm:col-span-2 inline-flex items-center justify-center gap-2 px-4 py-2 min-h-11 rounded-lg bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 border border-amber-500/20 text-sm transition-colors"
          >
            <ShoppingCart size={14} className="shrink-0" />
            <span>Add Supplies to Shopping List</span>
          </button>
        </div>
      </div>

      {/* Bindings and valve runs are `_require_parent_or_admin` on the server, so an
          adult child sees the readings and nothing they would get a 403 for. */}
      <HomeHubBindingPanel targetKind="plant" targetId={plant.id} canEdit={canAssign} />

      <div id="garden-journal" className="scroll-mt-20">
        <PhotoJournalPanel plant={plant} canDeleteAny={canEdit} currentUser={user?.username ?? ''} />
      </div>

      <div className="bg-white/5 border border-white/10 rounded-xl p-4">
        <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Recent Harvests</h3>
        <div className="h-48 overflow-y-auto space-y-2">
          {harvests.length === 0 ? (
            <p className="text-xs text-slate-500 italic">No harvests yet</p>
          ) : (
            harvests.map((h) => (
              <div key={h.id} className="flex items-center gap-2 text-xs text-slate-300 pb-1 border-b border-white/5">
                <span className="text-slate-500">{new Date(h.harvested_at).toLocaleDateString()}</span>
                <span className="text-white">{h.quantity} {h.unit}</span>
                <span className="ml-2 px-1 py-0.5 rounded text-[10px] bg-amber-500/10 text-amber-400 border border-amber-500/20">
                  {h.disposition}
                </span>
                {h.notes && <span className="ml-2 text-slate-400">- {h.notes}</span>}
              </div>
            ))
          )}
        </div>
      </div>

      <div className="bg-white/5 border border-white/10 rounded-xl p-4">
        <h3 className="text-sm font-semibold text-slate-300 mb-3 uppercase tracking-wider">Care Log</h3>
        <div className="h-64 overflow-y-auto space-y-2">
          {logs.length === 0 ? (
            <p className="text-xs text-slate-500 italic">No care logs yet</p>
          ) : (
            logs.map((log) => (
              <div key={log.id} className="flex items-center gap-2 text-xs text-slate-300 pb-1 border-b border-white/5">
                <span className="text-slate-500">{new Date(log.created_at).toLocaleDateString()}</span>
                <span className="text-white">{log.action}</span>
                {log.performed_by && <span className="ml-2 text-slate-500">by {log.performed_by}</span>}
                {log.notes && <span className="ml-2 text-slate-400">- {log.notes}</span>}
              </div>
            ))
          )}
        </div>
      </div>
      {editOpen && <EditPlantModal plant={plant} onClose={() => setEditOpen(false)} />}
      {suppliesOpen && <SuppliesPickerModal plant={plant} onClose={() => setSuppliesOpen(false)} />}
      {doctorOpen && <PlantDoctorModal plant={plant} onClose={() => setDoctorOpen(false)} />}
      {harvestOpen && (
        <HarvestModal
          open={harvestOpen}
          onClose={() => setHarvestOpen(false)}
          plant={plant}
        />
      )}
    </div>
  );
}

/* ========================= Log Harvest Modal (Phase 4) ========================= */

function HarvestModal({
  open,
  onClose,
  plant,
}: {
  open: boolean;
  onClose: () => void;
  plant: GardenPlant;
}) {
  const [quantity, setQuantity] = useState('');
  const [unit, setUnit] = useState('count');
  const [disposition, setDisposition] = useState('fresh');
  const [notes, setNotes] = useState('');

  const saveMutation = useMutation({
    mutationFn: async () => {
      await api.gardenLogHarvest(plant.id!, {
        plant_id: plant.id!,
        quantity: parseFloat(quantity) || 1,
        unit,
        disposition,
        notes: notes || undefined,
      });
    },
    onSuccess: () => {
      onClose();
      setQuantity('');
      setUnit('count');
      setDisposition('fresh');
      setNotes('');
      toast.success('Harvest logged');
    },
    onError: () => toast.error('Failed to log harvest'),
  });

  const units = ['count', 'bunch', 'leaf', 'oz', 'lb', 'pint', 'quart', 'piece'];
  const dispositions = ['fresh', 'canned', 'frozen', 'dried', 'fermented', 'shared'];

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Log Harvest" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-6">
          <h2 className="text-xl font-bold text-white">Log Harvest</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={20} />
          </button>
        </div>

        <div className="space-y-4">
          <div>
            <label htmlFor="detail-harvest-qty" className="block text-xs text-slate-400 mb-1">Quantity</label>
            <input
              id="detail-harvest-qty"
              type="number"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              placeholder="e.g. 2"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="detail-harvest-unit" className="block text-xs text-slate-400 mb-1">Unit</label>
            <select
              id="detail-harvest-unit"
              value={unit}
              onChange={(e) => setUnit(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {units.map((u) => (
                <option key={u} value={u}>{u}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="detail-harvest-disposition" className="block text-xs text-slate-400 mb-1">Disposition</label>
            <select
              id="detail-harvest-disposition"
              value={disposition}
              onChange={(e) => setDisposition(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {dispositions.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="detail-harvest-notes" className="block text-xs text-slate-400 mb-1">Notes (optional)</label>
            <input
              id="detail-harvest-notes"
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g. first basil of the season"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <p className="text-xs text-slate-500">
            Species: <span className="text-white">{plant.species?.common_name || plant.species_ref}</span>
          </p>

          <div className="mt-4 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2.5 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => saveMutation.mutate()}
              disabled={!quantity || parseFloat(quantity) <= 0}
              className="flex-1 px-4 py-2.5 rounded-lg bg-emerald-500 text-white hover:bg-emerald-400 disabled:opacity-50"
            >
              {saveMutation.isPending ? 'Logging...' : 'Log Harvest'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ========================= Digest Settings Modal (parent+ only) ========================= */

function DigestSettingsModal({
  open,
  onClose,
  initialDigestTime,
}: {
  open: boolean;
  onClose: () => void;
  initialDigestTime: string;
}) {
  const queryClient = useQueryClient();
  const [digestTime, setDigestTime] = useState(initialDigestTime);

  // Follows the saved time when it changes (set during render, not in an effect).
  const [digestOf, setDigestOf] = useState(initialDigestTime);
  if (initialDigestTime !== digestOf) {
    setDigestOf(initialDigestTime);
    setDigestTime(initialDigestTime);
  }

  const saveMutation = useMutation({
    mutationFn: async (time: string) => {
      await api.gardenUpdateProfile({ daily_digest_time: time });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['garden-profile'] });
      toast.success('Digest time saved');
      onClose();
    },
    onError: () => toast.error('Failed to save digest time'),
  });

  const testMutation = useMutation({
    mutationFn: async () => {
      await api.gardenNoticesTest({});
    },
    onSuccess: () => toast.success('Test digest sent'),
    onError: () => toast.error('Failed to send test digest'),
  });

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Digest Settings" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-6">
          <h2 className="text-xl font-bold text-white">Digest Settings</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={20} />
          </button>
        </div>

        <div className="space-y-4">
          <div>
            <label htmlFor="garden-digest-time" className="block text-xs text-slate-400 mb-1">Morning digest time</label>
            <input
              id="garden-digest-time"
              type="time"
              value={digestTime}
              onChange={(e) => setDigestTime(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>

          <div className="pt-3 border-t border-white/10">
            <button
              type="button"
              onClick={() => testMutation.mutate()}
              disabled={testMutation.isPending}
              className="w-full px-4 py-2.5 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              {testMutation.isPending ? 'Sending...' : 'Send test digest'}
            </button>
          </div>

          <div className="mt-4 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2.5 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
              disabled={saveMutation.isPending || testMutation.isPending}
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => saveMutation.mutate(digestTime)}
              disabled={saveMutation.isPending || !digestTime}
              className="flex-1 px-4 py-2.5 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              {saveMutation.isPending ? 'Saving...' : 'Save'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ========================= Log Harvest Modal (Phase 4) ========================= */

function LogHarvestModal({
  open,
  onClose,
  plant,
}: {
  open: boolean;
  onClose: () => void;
  plant: HarvestReadyItem | null;
}) {
  const queryClient = useQueryClient();
  const [quantity, setQuantity] = useState('1');
  const [unit, setUnit] = useState('bunch');
  const [disposition, setDisposition] = useState('fresh');
  const [notes, setNotes] = useState('');

  const units = ['bunch', 'lb', 'oz', 'pint', 'quart', 'piece', 'count'];
  const dispositions = ['fresh', 'canned', 'frozen', 'dried', 'fermented', 'shared'];

  const logHarvestMutation = useMutation({
    mutationFn: async ({ plantId, body }: { plantId: string; body: HarvestLogIn }) => {
      return api.gardenLogHarvest(plantId, body);
    },
    onSuccess: (_data, { plantId }) => {
      // A harvest changes the plant, today's list, what is ready, the streak and
      // this plant's harvest history -- all of them, not just some.
      for (const queryKey of [
        ['garden-harvests', plantId],
        ['garden-today'],
        ['garden-harvest-ready'],
        ['garden-plants'],
        ['garden-plant', plantId],
        ['garden-streaks'],
      ]) queryClient.invalidateQueries({ queryKey });
      onClose();
      setQuantity('1');
      setNotes('');
      toast.success('Harvest logged');
    },
    onError: () => toast.error('Failed to log harvest'),
  });

  if (!open || !plant) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Log Harvest" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-6">
          <h2 className="text-xl font-bold text-white">Log Harvest</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={20} />
          </button>
        </div>

        <div className="space-y-4">
          <div>
            <span className="block text-xs text-slate-400 mb-1">Plant</span>
            <p className="text-sm text-white font-medium">{plant.nickname || plant.common_name}</p>
            <p className="text-xs text-slate-500">{plant.category} | {plant.species_ref}</p>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="ready-harvest-qty" className="block text-xs text-slate-400 mb-1">Quantity</label>
              <input
                id="ready-harvest-qty"
                type="number"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
              />
            </div>
            <div>
              <label htmlFor="ready-harvest-unit" className="block text-xs text-slate-400 mb-1">Unit</label>
              <select
                id="ready-harvest-unit"
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
                className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
              >
                {units.map((u) => (
                  <option key={u} value={u}>
                    {u.charAt(0).toUpperCase() + u.slice(1)}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="ready-harvest-disposition" className="block text-xs text-slate-400 mb-1">Disposition</label>
            <select
              id="ready-harvest-disposition"
              value={disposition}
              onChange={(e) => setDisposition(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {dispositions.map((d) => (
                <option key={d} value={d}>
                  {d.charAt(0).toUpperCase() + d.slice(1)}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="ready-harvest-notes" className="block text-xs text-slate-400 mb-1">Notes (optional)</label>
            <textarea
              id="ready-harvest-notes"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={3}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
              placeholder="e.g. Used for pesto, shared with neighbor..."
            />
          </div>

          {plant.herb_preservation_tips && (
            <div className="pt-3 border-t border-white/10">
              <p className="text-xs text-amber-300 mb-1">Herb preservation tip:</p>
              <p className="text-xs text-slate-300">{plant.herb_preservation_tips}</p>
            </div>
          )}

          <div className="mt-4 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2.5 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => {
                logHarvestMutation.mutate({
                  plantId: plant.plant_id,
                  body: {
                    plant_id: plant.plant_id,
                    quantity: parseFloat(quantity) || 1,
                    unit,
                    disposition,
                    notes: notes || undefined,
                  },
                });
              }}
              className="flex-1 px-4 py-2.5 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              Log Harvest
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ========================= Add Plant Modal (fast-add) ========================= */

function AddPlantModal({
  open,
  onClose,
  locations,
}: {
  open: boolean;
  onClose: () => void;
  locations: GardenLocation[];
}) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  // Only a parent/admin may hand a new plant to someone else (services/garden
  // enforces it too); everyone else adds their own.
  const canAssign = Boolean(user?.is_admin || ['mother', 'father'].includes(user?.family_role ?? ''));
  const family = useFamilyMembers();
  const identifyMutation = useMutation({
    mutationFn: (file: File) => api.gardenIdentifyPhoto(file),
    onSuccess: (result) => setIdentify(result),
    onError: (error: unknown) => {
      const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast.error(detail || 'That photo could not be read');
    },
    onSettled: () => setIdentifying(false),
  });
  const [caregiver, setCaregiver] = useState('');
  // Snap-to-add: the photo's identification, and the catalog rows it matched.
  const [identify, setIdentify] = useState<GardenIdentifyResult | null>(null);
  const [identifying, setIdentifying] = useState(false);
  const [query, setQuery] = useState('');
  const [speciesResults, setSpeciesResults] = useState<GardenSpecies[]>([]);
  const [selectedSpecies, setSelectedSpecies] = useState<GardenSpecies | null>(null);
  const [nickname, setNickname] = useState('');
  const [locationId, setLocationId] = useState<string>('');
  const [showNewRoom, setShowNewRoom] = useState(false);
  const [newRoomName, setNewRoomName] = useState('');
  const [showTuning, setShowTuning] = useState(false);
  const [potSize, setPotSize] = useState<string>('');
  const [potMaterial, setPotMaterial] = useState<string>('');
  const [windowDirection, setWindowDirection] = useState<string>('');
  const [distanceFromWindow, setDistanceFromWindow] = useState<string>('');
  const [creating, setCreating] = useState(false);
  // Phase 3: unknown species lookup flow
  const [lookupMode, setLookupMode] = useState(false);
  const [lookupDraft, setLookupDraft] = useState<GardenSpecies | null>(null);
  const [lookupWarnings, setLookupWarnings] = useState<string[]>([]);
  const [lookupError, setLookupError] = useState<string | null>(null);

  const starterSpeciesQuery = useQuery({
    queryKey: ['garden-starter-species'],
    queryFn: async () => {
      if (typeof api.gardenListSpecies !== 'function') return [];
      const resp = await api.gardenListSpecies({ category: 'houseplant', limit: 15 });
      return resp?.results ?? [];
    },
    enabled: open,
    staleTime: 5 * 60_000,
  });

  const searchMutation = useMutation({
    mutationFn: async (q: string) => {
      const resp = await api.gardenSearch({ q, limit: 10 });
      return resp.results;
    },
    onSuccess: (results) => setSpeciesResults(results),
    onError: () => setSpeciesResults([]),
  });

  const lookupMutation = useMutation({
    mutationFn: async (q: string) => {
      setLookupMode(true);
      setLookupDraft(null);
      setLookupWarnings([]);
      setLookupError(null);
      const resp = await api.gardenSpeciesLookup({ name: q });
      setLookupWarnings(resp.warnings);
      setLookupDraft(resp.species);
      return resp;
    },
    onError: () => {
      setLookupMode(false);
      setLookupDraft(null);
      setLookupError('Jarvis could not look up that plant right now. You can still add it as a custom plant below.');
      toast.error('Species lookup failed');
    },
  });

  const startManualCustomDraft = (rawName: string) => {
    const clean = rawName.trim();
    if (!clean) return;
    const slug = clean
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '')
      .slice(0, 60) || 'custom_plant';
    setLookupError(null);
    setLookupMode(true);
    setLookupWarnings(['Custom entry with default 7-day watering cadence; you can tune it after adding.']);
    setLookupDraft({
      key: `custom_${slug}`,
      category: 'houseplant',
      common_name: clean,
      scientific_name: null,
      family: null,
      light_level: 'bright_indirect',
      watering_interval_days: 7,
      winter_multiplier: 1.3,
      watering_method: 'top_drain',
      dryness_cue: 'Top inch of soil feels dry',
      water_quality: null,
      humidity_band: 'medium',
      misting_rule: null,
      soil_mix: 'Standard indoor potting mix',
      temp_min_f: 60,
      temp_max_f: 80,
      cold_draft_sensitive: 0,
      toxicity_level: 'unknown',
      toxicity_notes: null,
      common_pests: null,
      symptoms: null,
      grooming_propagation: null,
      fertilizing: null,
      repot_interval_months: null,
      description: 'Custom plant added manually.',
      preservation_methods: null,
      usda_acidity_class: null,
      frost_tolerance: 'tender',
      usda_zone_min: null,
      usda_zone_max: null,
      days_to_maturity: null,
      tall_trellis: null,
      culinary_aliases: null,
      pinching_bolting_notes: null,
      regrowth_cadence: null,
      herb_preservation_tips: null,
    });
  };

  const saveCustomMutation = useMutation({
    mutationFn: async () => {
      if (!lookupDraft) throw new Error('No draft to save');
      const body: GardenCustomSpeciesIn = {
        key: lookupDraft.key,
        category: lookupDraft.category,
        common_name: lookupDraft.common_name,
        scientific_name: lookupDraft.scientific_name ?? undefined,
        family: lookupDraft.family ?? undefined,
        description: lookupDraft.description ?? undefined,
        watering_interval_days: lookupDraft.watering_interval_days ?? undefined,
        winter_multiplier: lookupDraft.winter_multiplier ?? undefined,
        watering_method: lookupDraft.watering_method ?? undefined,
        dryness_cue: lookupDraft.dryness_cue ?? undefined,
        water_quality: lookupDraft.water_quality ?? undefined,
        light_level: lookupDraft.light_level ?? undefined,
        temp_min_f: lookupDraft.temp_min_f ?? undefined,
        temp_max_f: lookupDraft.temp_max_f ?? undefined,
        cold_draft_sensitive: Boolean(lookupDraft.cold_draft_sensitive),
        humidity_band: lookupDraft.humidity_band ?? undefined,
        misting_rule: lookupDraft.misting_rule ?? undefined,
        soil_mix: lookupDraft.soil_mix ?? undefined,
        fertilizing: lookupDraft.fertilizing ?? undefined,
        repot_interval_months: lookupDraft.repot_interval_months ?? undefined,
        grooming_propagation: lookupDraft.grooming_propagation ?? undefined,
        common_pests: lookupDraft.common_pests ?? undefined,
        symptoms: lookupDraft.symptoms ?? undefined,
        frost_tolerance: lookupDraft.frost_tolerance ?? undefined,
        usda_zone_min: lookupDraft.usda_zone_min ?? undefined,
        usda_zone_max: lookupDraft.usda_zone_max ?? undefined,
        days_to_maturity: lookupDraft.days_to_maturity ?? undefined,
        tall_trellis: lookupDraft.tall_trellis ?? undefined,
        toxicity_level: lookupDraft.toxicity_level ?? undefined,
        toxicity_notes: lookupDraft.toxicity_notes ?? undefined,
        preservation_methods: lookupDraft.preservation_methods ?? undefined,
        usda_acidity_class: lookupDraft.usda_acidity_class ?? undefined,
        source: 'wiki_ai_draft',
      };
      const resp = await api.gardenSaveCustomSpecies(body);
      setSelectedSpecies({ ...lookupDraft, key: resp.key } as GardenSpecies);
      setLookupMode(false);
      setLookupDraft(null);
      toast.success('Species saved');
      return resp;
    },
    onError: () => {
      toast.error('Failed to save custom species');
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!selectedSpecies) throw new Error('No species selected');
      const body: Partial<GardenPlant> = {
        category: selectedSpecies.category || 'houseplant',
        species_ref: selectedSpecies.key,
        location_id: locationId || undefined,
        nickname: nickname || undefined,
      };
      if (canAssign && caregiver) body.assigned_to = caregiver;
      if (potSize) body.pot_size_in = parseFloat(potSize);
      if (potMaterial) body.pot_material = potMaterial;
      if (windowDirection) body.window_direction = windowDirection;
      if (distanceFromWindow) body.distance_from_window = parseFloat(distanceFromWindow);
      const resp = await api.gardenCreatePlant(body);
      return resp;
    },
    onSuccess: () => {
      setCreating(false);
      onClose();
      queryClient.invalidateQueries({ queryKey: ['garden-plants'] });
      queryClient.invalidateQueries({ queryKey: ['garden-today'] });
      queryClient.invalidateQueries({ queryKey: ['garden-locations'] });
      toast.success('Plant added');
      setQuery('');
      setSpeciesResults([]);
      setSelectedSpecies(null);
      setNickname('');
      setCaregiver('');
      setLocationId('');
      setShowNewRoom(false);
      setShowTuning(false);
      setPotSize('');
      setPotMaterial('');
      setWindowDirection('');
      setDistanceFromWindow('');
      setNewRoomName('');
      setLookupMode(false);
      setLookupDraft(null);
      setLookupWarnings([]);
      setLookupError(null);
    },
    onError: () => {
      setCreating(false);
      toast.error('Failed to add plant');
    },
  });

  const handleSearch = (e: React.ChangeEvent<HTMLInputElement>) => {
    const q = e.target.value;
    setQuery(q);
    setLookupError(null);
    if (q.trim().length >= 2) {
      searchMutation.mutate(q.trim());
    } else {
      setSpeciesResults([]);
    }
  };

  const visibleSpecies: GardenSpecies[] =
    query.trim().length >= 2 ? speciesResults : (starterSpeciesQuery.data ?? []);
  // A plain boolean, so narrowing does not turn `selectedSpecies` into `null`
  // inside the list below (which made every row's props `never`).
  const showSpeciesList = selectedSpecies === null && visibleSpecies.length > 0;

  const suggestName = () => {
    if (selectedSpecies?.common_name) {
      const base = selectedSpecies.common_name.split(' ')[0];
      setNickname(`Sir ${base}`);
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Add Plant" className="bg-slate-900 border border-white/20 rounded-2xl p-6 w-full max-w-md max-h-[90vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-6">
          <h2 className="text-xl font-bold text-white">Add Plant</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={20} />
          </button>
        </div>

        <div className="space-y-4">
          {/* Snap-to-add: a photo of the plant (or its seed packet) identifies it
              and pre-fills the form. Nothing is created until the person says so. */}
          <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-slate-300">Know what it is? Let the camera tell us.</span>
              <PhotoInput
                id="garden-identify-photo"
                label={identifying ? 'Looking...' : 'Snap / Upload Photo to Identify'}
                onPick={(file) => {
                  setIdentifying(true);
                  identifyMutation.mutate(file);
                }}
                disabled={identifying}
              />
            </div>
            {identify && (
              <div className="space-y-2" aria-live="polite">
                <p className="text-sm text-white">
                  {identify.identified.common_name || 'Not sure what this is'}
                  {identify.identified.scientific_name ? (
                    <span className="text-xs text-slate-400 italic"> | {identify.identified.scientific_name}</span>
                  ) : null}
                  <span className="ml-2 text-[10px] px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300">
                    {identify.identified.confidence} confidence
                  </span>
                  {identify.identified.is_seed_packet && (
                    <span className="ml-1 text-[10px] px-2 py-0.5 rounded-full bg-white/10 text-slate-300">seed packet</span>
                  )}
                </p>
                {identify.matches.length > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {identify.matches.map((match) => (
                      <button
                        key={match.key}
                        type="button"
                        onClick={() => setSelectedSpecies(match)}
                        className="px-3 py-2 min-h-11 rounded-lg bg-emerald-600/20 border border-emerald-500/40 text-emerald-200 text-xs hover:bg-emerald-600/30"
                      >
                        Use {match.common_name}
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="text-[11px] text-amber-200">
                    Not in the catalog yet. Type the name below and Jarvis can draft a care profile for it.
                  </p>
                )}
              </div>
            )}
          </div>

          <div>
            <label htmlFor="garden-add-species" className="block text-xs text-slate-400 mb-1">Search species</label>
            <input
              id="garden-add-species"
              type="text"
              value={query}
              onChange={handleSearch}
              placeholder="e.g. Monstera, Basil, Snake Plant"
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>

          {searchMutation.isPending && query.trim().length >= 2 && (
            <p className="text-xs text-slate-400">Searching catalog...</p>
          )}

          {/* Once a species is picked the list collapses: the form below is the
              next step, and a wall of 15 buttons on a phone hid it. */}
          {showSpeciesList && (
            <div className="max-h-48 overflow-y-auto space-y-1">
              {query.trim().length < 2 && (
                <p className="text-[11px] uppercase tracking-wider text-slate-400 mb-1">
                  Popular species
                </p>
              )}
              {visibleSpecies.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => setSelectedSpecies(s)}
                  className="w-full text-left px-3 py-2 rounded-lg text-sm transition-colors bg-white/5 text-slate-300 hover:bg-white/10"
                >
                  <div className="font-medium text-white">{s.common_name}</div>
                  <div className="text-xs text-slate-400">{s.scientific_name || ''}</div>
                </button>
              ))}
            </div>
          )}

          {lookupMutation.isPending && (
            <p className="text-xs text-purple-300">Looking up "{query.trim()}"...</p>
          )}

          {lookupError && (
            <p className="text-xs text-amber-300">{lookupError}</p>
          )}

          {query.trim().length >= 2 && !searchMutation.isPending && speciesResults.length === 0 && !lookupMode && !lookupDraft && (
            <div className="space-y-2">
              <button
                type="button"
                onClick={() => lookupMutation.mutate(query.trim())}
                disabled={creating || lookupMutation.isPending}
                className="w-full flex items-center text-left px-3 py-2 rounded-lg text-sm text-purple-400 border border-purple-500/30 hover:bg-purple-500/10 hover:text-purple-300 transition-colors"
              >
                <Search size={14} className="mr-2 shrink-0" />
                Ask Jarvis to look up "{query.trim()}"
              </button>
              <button
                type="button"
                onClick={() => startManualCustomDraft(query)}
                disabled={creating}
                className="w-full text-left px-3 py-2 rounded-lg text-xs text-slate-300 border border-white/10 hover:bg-white/10 transition-colors"
              >
                Or add "{query.trim()}" as a custom plant
              </button>
            </div>
          )}

          {lookupMode && lookupDraft && (
            <div className="space-y-3 p-3 bg-white/5 rounded-xl border border-white/10">
              <h3 className="text-xs font-semibold text-amber-400 uppercase tracking-wider mb-1">
                Review drafted species
              </h3>
              <p className="text-xs text-slate-400 mb-2">
                {lookupDraft.common_name}{lookupDraft.scientific_name ? ` (${lookupDraft.scientific_name})` : ''}
              </p>
              {lookupWarnings.length > 0 && (
                <p className="text-xs text-amber-300 mb-2">
                  {lookupWarnings.join('; ')}
                </p>
              )}
              <button
                type="button"
                onClick={() => saveCustomMutation.mutate()}
                disabled={creating || saveCustomMutation.isPending}
                className="w-full px-3 py-2 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50 text-sm transition-colors"
              >
                {saveCustomMutation.isPending ? 'Saving...' : 'Save & Select Species'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setLookupMode(false);
                  setLookupDraft(null);
                  setLookupWarnings([]);
                }}
                className="w-full text-xs text-slate-500 hover:text-slate-300 underline"
              >
                Cancel
              </button>
            </div>
          )}

          {selectedSpecies && (
            <div className="space-y-4">
              <div className="p-3 bg-white/5 rounded-xl border border-white/10">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-white font-medium truncate">{selectedSpecies.common_name}</div>
                    <span className="text-xs text-slate-500 truncate">{selectedSpecies.scientific_name}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedSpecies(null);
                      setQuery('');
                      setSpeciesResults([]);
                    }}
                    className="text-xs text-purple-400 hover:text-purple-300 underline min-h-11 px-2"
                  >
                    Change
                  </button>
                </div>
                <p className="text-xs text-slate-400 mt-1">{selectedSpecies.description || ''}</p>
              </div>

              <div>
                <label htmlFor="garden-add-nickname" className="block text-xs text-slate-400 mb-1">Personal name (optional)</label>
                <input
                  id="garden-add-nickname"
                  type="text"
                  value={nickname}
                  onChange={(e) => setNickname(e.target.value)}
                  placeholder="e.g. Monty"
                  className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                />
                <button
                  type="button"
                  onClick={suggestName}
                  className="mt-2 text-xs text-purple-400 hover:text-purple-300 underline"
                >
                  Suggest a name
                </button>
              </div>

              {canAssign && (
                <div>
                  <label htmlFor="garden-add-caregiver" className="block text-xs text-slate-400 mb-1">Caregiver</label>
                  <select
                    id="garden-add-caregiver"
                    value={caregiver}
                    onChange={(e) => setCaregiver(e.target.value)}
                    className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                  >
                    <option value="">Unassigned</option>
                    {family.map((member) => (
                      <option key={member.username} value={member.username}>
                        {member.display_name}{member.family_role ? ` (${member.family_role})` : ''}
                      </option>
                    ))}
                  </select>
                  <p className="mt-1 text-[11px] text-slate-400">
                    Adding a plant for another adult assigns them its care, and they can manage it from their own garden.
                  </p>
                </div>
              )}

              <div>
                <label htmlFor="garden-add-room" className="block text-xs text-slate-400 mb-1">Room</label>
                <div className="flex gap-2">
                  <select
                    id="garden-add-room"
                    value={locationId}
                    onChange={(e) => setLocationId(e.target.value)}
                    className="flex-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                  >
                    <option value="">Choose a room</option>
                    {locations.map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => setShowNewRoom((prev) => !prev)}
                    className="px-2 py-2 bg-white/5 border border-white/10 rounded-lg text-purple-400 hover:bg-white/10 hover:text-purple-300 focus:outline-none focus:ring-2 focus:ring-purple-500"
                    title="Add a new room"
                  >
                    +
                  </button>
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  Rooms come from Home Hub, so a room added here appears on the Rooms page too.{' '}
                  <Link to="/devices#devices-areas" className="text-purple-400 hover:text-purple-300 underline">
                    Manage rooms in Home Hub
                  </Link>
                </p>
                {showNewRoom && (
                  <div className="mt-2 flex gap-2">
                    <input
                      type="text"
                      value={newRoomName}
                      onChange={(e) => setNewRoomName(e.target.value)}
                      placeholder="Room name"
                      aria-label="New room name"
                      className="flex-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        const name = newRoomName.trim();
                        if (!name) return;
                        setCreating(true);
                        try {
                          // Rooms are Home Hub's areas (GET/POST /api/homehub/areas),
                          // the same list the Rooms page shows: one room, one place
                          // to change it -- never a second Garden-only list.
                          const area = await createArea({ name });
                          setNewRoomName('');
                          setShowNewRoom(false);
                          setLocationId(area.area_id);
                          for (const queryKey of [['garden-locations'], AREAS_KEY, FLOORS_KEY, ROOMS_KEY]) {
                            void queryClient.invalidateQueries({ queryKey });
                          }
                          toast.success(`${area.name} was added in Home Hub.`);
                        } catch (err) {
                          toast.error(failureText(err));
                        } finally {
                          setCreating(false);
                        }
                      }}
                      disabled={creating || !newRoomName.trim()}
                      className="px-3 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-500 disabled:opacity-50"
                    >
                      Add
                    </button>
                  </div>
                )}
              </div>

              <button
                type="button"
                onClick={() => setShowTuning(!showTuning)}
                className="w-full text-xs text-purple-400 hover:text-purple-300 underline flex items-center justify-between"
              >
                <span>Pot & window spot (optional)</span>
                <ChevronRight size={14} />
              </button>

              {showTuning && (
                <div className="space-y-3 pt-3 border-t border-white/10">
                  <div>
                    <label htmlFor="garden-add-pot-size" className="block text-xs text-slate-400 mb-1">Pot size (in)</label>
                    <input
                      id="garden-add-pot-size"
                      type="number"
                      value={potSize}
                      onChange={(e) => setPotSize(e.target.value)}
                      className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                    />
                  </div>
                  <div>
                    <label htmlFor="garden-add-pot-material" className="block text-xs text-slate-400 mb-1">Pot material</label>
                    <select
                      id="garden-add-pot-material"
                      value={potMaterial}
                      onChange={(e) => setPotMaterial(e.target.value)}
                      className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                    >
                      <option value="">Standard</option>
                      <option value="terracotta">Terracotta</option>
                      <option value="plastic">Plastic</option>
                      <option value="ceramic">Ceramic</option>
                      <option value="fabric">Fabric</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="garden-add-window-direction" className="block text-xs text-slate-400 mb-1">Window direction</label>
                    <select
                      id="garden-add-window-direction"
                      value={windowDirection}
                      onChange={(e) => setWindowDirection(e.target.value)}
                      className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                    >
                      <option value="">Any</option>
                      <option value="n">North</option>
                      <option value="s">South</option>
                      <option value="e">East</option>
                      <option value="w">West</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="garden-add-window-distance" className="block text-xs text-slate-400 mb-1">Distance from window (ft)</label>
                    <input
                      id="garden-add-window-distance"
                      type="number"
                      value={distanceFromWindow}
                      onChange={(e) => setDistanceFromWindow(e.target.value)}
                      className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {!selectedSpecies && (
            <p className="text-xs text-slate-400">
              Select a species above to enable Add Plant.
            </p>
          )}

          <div className="mt-6 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              disabled={creating}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => {
                if (!selectedSpecies) return;
                setCreating(true);
                createMutation.mutate();
              }}
              disabled={creating || !selectedSpecies}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              {creating ? 'Adding...' : 'Add Plant'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ========================= Herbal Batch Modals ========================= */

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
  const [herbKey, setHerbKey] = useState('');
  const [label, setLabel] = useState('');
  const [method, setMethod] = useState(methods[0]);
  const [batchDate, setBatchDate] = useState(() => new Date().toISOString().split('T')[0]);
  const [qtyInitial, setQtyInitial] = useState('');
  const [unit, setUnit] = useState('');
  const [storageLocation, setStorageLocation] = useState('');
  const [useByDate, setUseByDate] = useState('');
  const [error, setError] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    if (!label.trim() || !qtyInitial) {
      setError('Label and quantity are required');
      return;
    }
    const qty = parseFloat(qtyInitial);
    if (isNaN(qty) || qty <= 0) {
      setError('Quantity must be a positive number');
      return;
    }
    if (!unit.trim()) {
      setError('Unit is required');
      return;
    }
    if (!methods.includes(method)) {
      setError('Invalid preparation method');
      return;
    }
    try {
      await onSubmit({
        herb_key: herbKey.trim() || undefined,
        label: label.trim(),
        method,
        batch_date: batchDate || undefined,
        qty_initial: qty,
        qty_remaining: qty,
        unit: unit.trim(),
        storage_location: storageLocation.trim() || undefined,
        use_by_date: useByDate || undefined,
        notes: undefined,
      });
      onClose();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to create herbal batch';
      setError(msg);
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div className="w-full max-w-md bg-slate-900 rounded-2xl border border-white/10 p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <h3 className="text-lg font-semibold text-white mb-4">Add Herbal Batch</h3>
        <form onSubmit={handleSubmit} className="space-y-3">
          {error && (
            <div className="text-sm text-red-300 bg-red-500/10 border border-red-500/20 rounded-lg p-3" role="alert">
              {error}
            </div>
          )}
          <div>
            <label htmlFor="herb-batch-herb-key" className="block text-xs text-slate-400 mb-1">Herb Key (from catalog)</label>
            <input
              id="herb-batch-herb-key"
              type="text"
              value={herbKey}
              onChange={(e) => setHerbKey(e.target.value)}
              placeholder="e.g., chamomile, lavender, peppermint"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-label" className="block text-xs text-slate-400 mb-1">Label</label>
            <input
              id="herb-batch-label"
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="e.g., Chamomile tea batch #1"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-method" className="block text-xs text-slate-400 mb-1">Method</label>
            <select
              id="herb-batch-method"
              value={method}
              onChange={(e) => setMethod(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            >
              {methods.map((m) => (
                <option key={m} value={m}>
                  {m.replace('_', ' ')}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="herb-batch-batch-date" className="block text-xs text-slate-400 mb-1">Batch Date (YYYY-MM-DD)</label>
            <input
              id="herb-batch-batch-date"
              type="date"
              value={batchDate}
              onChange={(e) => setBatchDate(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-qty" className="block text-xs text-slate-400 mb-1">Quantity</label>
            <input
              id="herb-batch-qty"
              type="number"
              step="0.01"
              min="0.01"
              value={qtyInitial}
              onChange={(e) => setQtyInitial(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-unit" className="block text-xs text-slate-400 mb-1">Unit</label>
            <input
              id="herb-batch-unit"
              type="text"
              value={unit}
              onChange={(e) => setUnit(e.target.value)}
              placeholder="cups, ml, oz, jars, tins, bottles"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-storage" className="block text-xs text-slate-400 mb-1">Storage Location (optional)</label>
            <input
              id="herb-batch-storage"
              type="text"
              value={storageLocation}
              onChange={(e) => setStorageLocation(e.target.value)}
              placeholder="e.g., Pantry shelf A"
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="herb-batch-use-by" className="block text-xs text-slate-400 mb-1">Use By Date (optional)</label>
            <input
              id="herb-batch-use-by"
              type="date"
              value={useByDate}
              onChange={(e) => setUseByDate(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div className="mt-6 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending || !label.trim() || !qtyInitial}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              {isPending ? 'Creating...' : 'Add Batch'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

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
  const [label, setLabel] = useState(batch.label);
  const [qtyRemaining, setQtyRemaining] = useState(String(batch.qty_remaining));
  const [storageLocation, setStorageLocation] = useState(batch.storage_location ?? '');
  const [error, setError] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    if (!label.trim()) {
      setError('Label is required');
      return;
    }
    const qty = parseFloat(qtyRemaining);
    if (isNaN(qty) || qty < 0) {
      setError('Quantity must be a non-negative number');
      return;
    }
    try {
      await onSubmit({
        label: label.trim() || undefined,
        qty_remaining: qty,
        storage_location: storageLocation.trim() || undefined,
      });
      onClose();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to update herbal batch';
      setError(msg);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div className="w-full max-w-md bg-slate-900 rounded-2xl border border-white/10 p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <h3 className="text-lg font-semibold text-white mb-4">Edit Herbal Batch</h3>
        <form onSubmit={handleSubmit} className="space-y-3">
          {error && (
            <div className="text-sm text-red-300 bg-red-500/10 border border-red-500/20 rounded-lg p-3" role="alert">
              {error}
            </div>
          )}
          <div>
            <label htmlFor="edit-herb-batch-label" className="block text-xs text-slate-400 mb-1">Label</label>
            <input
              id="edit-herb-batch-label"
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="edit-herb-batch-qty" className="block text-xs text-slate-400 mb-1">Quantity Remaining</label>
            <input
              id="edit-herb-batch-qty"
              type="number"
              step="0.01"
              min="0"
              value={qtyRemaining}
              onChange={(e) => setQtyRemaining(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div>
            <label htmlFor="edit-herb-batch-storage" className="block text-xs text-slate-400 mb-1">Storage Location</label>
            <input
              id="edit-herb-batch-storage"
              type="text"
              value={storageLocation}
              onChange={(e) => setStorageLocation(e.target.value)}
              className="w-full px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
            />
          </div>
          <div className="mt-6 flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-white/5 text-slate-300 hover:bg-white/10 border border-white/10"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isPending}
              className="flex-1 px-4 py-2.5 min-h-11 rounded-lg bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-50"
            >
              {isPending ? 'Saving...' : 'Save Changes'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/* ========================= Herbal Tab ========================= */

function HerbalTab({ canEdit }: { canEdit: boolean }) {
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
  const [selectedHerb, setSelectedHerb] = useState<any>(null);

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
              {Object.entries(preparationMethodsQuery.data).map(([key, method]: [string, any]) => (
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
            {Object.values(herbs).map((herb: any) => (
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
                  {herb.preparations?.map((p: any) => p.method).join(', ')}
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
          {windows.map((window: any) => {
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
          {suggestions.map((seed: any) => (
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
            {suggestions.map((suggestion: any, idx: number) => (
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
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setSubTab(tab.id as any)}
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

/* Herb Detail Modal */
function HerbDetailModal({ herb, onClose }: { herb: any; onClose: () => void }) {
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
            {herb.preparations?.map((prep: any, idx: number) => (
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
                  <div><span>Shelf life:</span> <span className="text-white ml-1">{prep.shelf_life_days} days</span></div>
                  <div><span>Storage:</span> <span className="text-white ml-1">{prep.storage}</span></div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
