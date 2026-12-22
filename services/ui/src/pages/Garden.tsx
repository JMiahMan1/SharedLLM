import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Plus, Sun, Droplets, Leaf, X, ChevronRight,
  ShieldAlert, RotateCw, Flower, User, Zap, Settings, Search,
  Scissors, ShoppingCart, HeartPulse, Sprout,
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
import type { GardenPlant, GardenTodayTask, GardenTodaySummary, GardenSpecies, GardenLocation, GardenWeatherSummary, GardenCustomSpeciesIn, GardenSkylightOptions, HarvestLogIn, HarvestReadyItem, GardenIdentifyResult } from '../types/api';

/* ========================= Garden Page ========================= */

export default function Garden() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const isParent = Boolean(user?.is_admin || user?.family_role === 'mother' || user?.family_role === 'father');
  // Adults and admins log and edit pantry batches; everyone may take one out.
  const isAdult = Boolean(user?.is_admin || ['mother', 'father', 'adult_child'].includes(user?.family_role ?? ''));
  const [tab, setTab] = useState<'today' | 'plants' | 'planner' | 'pantry' | 'seedlings'>('today');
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
              onClick={() => setTab('seedlings')}
              className={`inline-flex items-center gap-1.5 px-4 py-2 min-h-11 rounded-lg text-sm font-medium transition-all shrink-0 ${
                tab === 'seedlings'
                  ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/20'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              <Sprout size={16} /> Seedlings
            </button>
            {tab !== 'planner' && tab !== 'pantry' && tab !== 'seedlings' && (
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
          <SeedlingsTab
            canEdit={isAdult}
            locations={locations}
            currentUser={user?.username ?? ''}
          />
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

/* ========================= Seedlings Tab (Phase 9) ========================= */

const STAGE_ORDER = ['sown', 'germinating', 'sprouted', 'true_leaves', 'potted_up', 'hardening_off', 'transplanted', 'failed'];

function getStageColor(stage: string) {
  switch (stage) {
    case 'sown': return 'text-slate-400';
    case 'germinating': return 'text-amber-400';
    case 'sprouted': return 'text-emerald-400';
    case 'true_leaves': return 'text-emerald-300';
    case 'potted_up': return 'text-sky-400';
    case 'hardening_off': return 'text-purple-400';
    case 'transplanted': return 'text-blue-400';
    case 'failed': return 'text-red-400';
    default: return 'text-slate-400';
  }
}

function getStageLabel(stage: string) {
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

interface SeedlingsTabProps {
  canEdit: boolean;
  locations: GardenLocation[];
  currentUser: string;
}

function SeedlingsTab({ canEdit, locations, currentUser }: SeedlingsTabProps) {
  const queryClient = useQueryClient();
  const [stageFilter, setStageFilter] = useState<string>('all');
  const [addOpen, setAddOpen] = useState(false);
  const [editStart, setEditStart] = useState<GardenSeedStart | null>(null);
  const [advisorOpen, setAdvisorOpen] = useState(false);

  // Fetch seed starts
  const seedStartsQuery = useQuery({
    queryKey: ['garden-seed-starts', stageFilter],
    queryFn: () => api.gardenListSeedStarts({ stage: stageFilter === 'all' ? null : stageFilter }),
    staleTime: 60_000,
  });

  // Fetch seed packets for adding new batch
  const packetsQuery = useQuery({
    queryKey: ['garden-seed-packets', 'owned'],
    queryFn: () => api.gardenListSeedPackets({ wishlisted: false }),
    staleTime: 60_000,
  });

  // Fetch seed advisor summary
  const advisorQuery = useQuery({
    queryKey: ['garden-seed-advisor-summary'],
    queryFn: () => api.gardenSeedAdvisorSummary(),
    staleTime: 300_000,
    enabled: advisorOpen,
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
      toast.success('Seed batch created');
      setAddOpen(false);
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const patchMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<GardenSeedStart> }) =>
      api.gardenPatchSeedStart(id, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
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
      toast.success('Stage advanced');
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
      queryClient.invalidateQueries({ queryKey: ['garden-plants'] });
      toast.success('Promoted to plant');
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.gardenDeleteSeedStart(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['garden-seed-starts'] });
      toast.success('Seed batch deleted');
    },
    onError: (err) => toast.error(failureText(err)),
  });

  const seedStarts = seedStartsQuery.data?.seed_starts ?? [];
  const packets = packetsQuery.data ?? [];
  const advisor = advisorQuery.data;

  // Group by stage
  const byStage: Record<string, GardenSeedStart[]> = {};
  for (const start of seedStarts) {
    const stage = start.stage || 'sown';
    if (!byStage[stage]) byStage[stage] = [];
    byStage[stage].push(start);
  }

  return (
    <div className="space-y-6">
      {/* Header with filters and advisor */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6">
        <div className="flex flex-wrap gap-2">
          {['all', ...STAGE_ORDER].map((stage) => (
            <button
              key={stage}
              type="button"
              onClick={() => setStageFilter(stage)}
              className={`inline-flex items-center px-3.5 py-2 min-h-11 rounded-full text-sm font-medium transition-all ${
                stageFilter === stage
                  ? 'bg-purple-600 text-white'
                  : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              {stage === 'all' ? 'All' : getStageLabel(stage)}
              {byStage[stage] && (
                <span className={`ml-2 px-1.5 py-0.5 rounded-full text-[10px] font-medium ${
                  stageFilter === stage ? 'bg-white/20 text-white' : 'bg-white/10 text-slate-400'
                }`}>
                  {byStage[stage].length}
                </span>
              )}
            </button>
          ))}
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

      {/* Sow Advisor Panel */}
      {advisorOpen && advisor && (
        <div className="mb-6 rounded-xl border border-purple-500/30 bg-purple-500/5 p-4">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <Search size={16} className="text-purple-400" />
              Seed Advisor
            </h2>
            <button
              type="button"
              onClick={() => setAdvisorOpen(false)}
              className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white"
            >
              <X size={18} />
            </button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {/* Sow Now */}
            <div className="bg-white/5 border border-white/10 rounded-lg p-4">
              <h3 className="text-xs font-semibold text-slate-400 mb-2 uppercase tracking-wider">Sow Now</h3>
              {advisor.sow_now.length === 0 ? (
                <p className="text-xs text-slate-500">No packets in window right now</p>
              ) : (
                <ul className="space-y-2">
                  {advisor.sow_now.slice(0, 5).map((s) => (
                    <li key={s.seed_packet_id} className="text-xs text-slate-300 flex items-center justify-between">
                      <span>{s.cultivar_name}</span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400">{s.recommended_method}</span>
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
                  {advisor.sow_next.slice(0, 5).map((s) => (
                    <li key={s.seed_packet_id} className="text-xs text-slate-300 flex items-center justify-between">
                      <span>{s.cultivar_name}</span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400">in {s.days_until_window}d</span>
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
                  {advisor.new_cultivar_recommendations.slice(0, 5).map((r) => (
                    <li key={r.species_ref} className="text-xs text-slate-300 flex items-center justify-between">
                      <span>{r.common_name || r.species_ref}</span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-purple-500/10 text-purple-400">{r.zone_fit_label}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Seed Starts by Stage */}
      {seedStartsQuery.isLoading ? (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-purple-500" />
          <p className="mt-3 text-sm">Loading seedlings...</p>
        </div>
      ) : seedStarts.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400">
          <Sprout size={48} className="mb-4 opacity-50" />
          <h3 className="text-lg font-medium text-slate-300">No seed batches yet</h3>
          <p className="text-sm text-slate-500 mt-1">Add your first batch to start tracking germination.</p>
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
      ) : (
        <div className="space-y-6">
          {STAGE_ORDER.map((stage) => {
            const starts = byStage[stage];
            if (!starts || starts.length === 0) return null;
            return (
              <section key={stage} className="mb-6">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div className="flex items-center gap-2">
                    <Sprout size={18} className={getStageColor(stage)} />
                    <h2 className="text-sm font-semibold text-white uppercase tracking-wider">
                      {getStageLabel(stage)}
                    </h2>
                    <span className="text-xs px-2 py-0.5 rounded-full bg-white/10 text-slate-400">
                      {starts.length}
                    </span>
                  </div>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {starts.map((start) => (
                    <SeedlingCard
                      key={start.id}
                      start={start}
                      locations={locations}
                      canEdit={canEdit}
                      onEdit={setEditStart}
                      onAdvance={(stage) => advanceMutation.mutate({ id: start.id, stage })}
                      onPromote={() => promoteMutation.mutate({
                        id: start.id,
                        body: {
                          category: 'vegetable',
                          species_ref: start.seed_packet_id ? '' : '',
                          location_id: start.location_id,
                          nickname: undefined,
                          quantity: 1,
                        }
                      })}
                      onDelete={() => deleteMutation.mutate(start.id)}
                    />
                  ))}
                </div>
              </section>
            );
          })}
        </div>
      )}

      {/* Add Batch Modal */}
      {addOpen && canEdit && (
        <AddSeedStartModal
          open={addOpen}
          onClose={() => setAddOpen(false)}
          packets={packets}
          locations={locations}
          onCreate={createMutation.mutate}
          isPending={createMutation.isPending}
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
    </div>
  );
}

/* Seedling Card Component */
function SeedlingCard({
  start,
  locations,
  canEdit,
  onEdit,
  onAdvance,
  onPromote,
  onDelete,
}: {
  start: GardenSeedStart;
  locations: GardenLocation[];
  canEdit: boolean;
  onEdit: (start: GardenSeedStart) => void;
  onAdvance: (stage: string) => void;
  onPromote: () => void;
  onDelete: () => void;
}) {
  const location = locations.find((l) => l.id === start.location_id);
  const locationName = location?.name || 'Unplaced';
  const germinationRate = start.germination_rate_pct;

  return (
    <div className="bg-white/5 border border-white/10 rounded-xl p-4 hover:border-purple-500/50 hover:bg-white/10 transition-colors pointer-coarse:min-h-[140px]">
      <div className="flex items-start justify-between mb-3">
        <div className="flex items-center gap-2">
          <Sprout size={18} className="text-slate-400 shrink-0" />
          <h3 className="font-semibold text-white truncate max-w-[200px]">
            {start.seed_packet_id ? `Packet ${start.seed_packet_id.slice(0, 8)}` : 'Home-saved'}
          </h3>
        </div>
        <span className={`text-[10px] px-2 py-0.5 rounded ${getStageColor(start.stage)} border`}>
          {getStageLabel(start.stage)}
        </span>
      </div>
      <p className="text-xs text-slate-400 mb-3 truncate">Sowed: {start.sowed_date} | Method: {start.method}</p>
      <div className="flex items-center justify-between text-xs text-slate-500 mb-3">
        <span>{locationName}</span>
        <span>{start.seeds_sown} seeds sown</span>
      </div>
      {start.sprouted_count > 0 && (
        <div className="flex items-center gap-2 text-xs text-emerald-400 mb-3">
          <span>✓ {start.sprouted_count} sprouted</span>
          {germinationRate !== null && (
            <span className="px-1.5 py-0.5 rounded text-[10px] bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              {germinationRate}%
            </span>
          )}
        </div>
      )}
      {start.expected_germ_start && (
        <div className="text-xs text-slate-500 mb-2">
          Expected germination: {start.expected_germ_start}
          {start.expected_germ_end && ` – ${start.expected_germ_end}`}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-white/5">
        {canEdit && (
          <>
            <button
              type="button"
              onClick={() => onEdit(start)}
              className="inline-flex items-center gap-1 px-3 py-1.5 min-h-10 bg-white/5 text-slate-300 rounded-lg hover:bg-white/10 border border-white/10 text-xs font-medium transition-colors"
            >
              Edit
            </button>
            {start.stage !== 'transplanted' && start.stage !== 'failed' && (
              <button
                type="button"
                onClick={() => {
                  const currentIdx = STAGE_ORDER.indexOf(start.stage);
                  if (currentIdx >= 0 && currentIdx < STAGE_ORDER.length - 1) {
                    onAdvance(STAGE_ORDER[currentIdx + 1]);
                  }
                }}
                className="inline-flex items-center gap-1 px-3 py-1.5 min-h-10 bg-emerald-500/10 text-emerald-400 rounded-lg hover:bg-emerald-500/20 border border-emerald-500/20 text-xs font-medium transition-colors"
              >
                Next Stage
              </button>
            )}
            {start.stage === 'transplanted' && (
              <button
                type="button"
                onClick={onPromote}
                className="inline-flex items-center gap-1 px-3 py-1.5 min-h-10 bg-blue-500/10 text-blue-400 rounded-lg hover:bg-blue-500/20 border border-blue-500/20 text-xs font-medium transition-colors"
              >
                Promote
              </button>
            )}
            <button
              type="button"
              onClick={onDelete}
              className="ml-auto inline-flex items-center gap-1 px-3 py-1.5 min-h-10 bg-red-500/10 text-red-400 rounded-lg hover:bg-red-500/20 border border-red-500/20 text-xs font-medium transition-colors"
            >
              Delete
            </button>
          </>
        )}
      </div>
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
}: {
  open: boolean;
  onClose: () => void;
  packets: Array<{ id: string; cultivar_name: string; species_ref: string; seeds_remaining: number }>;
  locations: GardenLocation[];
  onCreate: (body: any) => void;
  isPending: boolean;
}) {
  const [selectedPacket, setSelectedPacket] = useState<string | null>(null);
  const [locationId, setLocationId] = useState<string>('');
  const [sowedDate, setSowedDate] = useState(new Date().toISOString().split('T')[0]);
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
          <h2 className="text-xl font-bold text-white">Add Seed Batch</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-white">
            <X size={18} />
          </button>
        </div>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); handleSubmit(); }}>
          <div>
            <label htmlFor="seed-start-packet" className="block text-xs text-slate-400 mb-1">Seed Packet (optional)</label>
            <select id="seed-start-packet" value={selectedPacket || ''} onChange={(e) => setSelectedPacket(e.target.value || null)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white">
              <option value="">Home-saved / Manual entry</option>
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
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="seed-start-sowed" className="block text-xs text-slate-400 mb-1">Sowed Date</label>
              <input id="seed-start-sowed" type="date" value={sowedDate} onChange={(e) => setSowedDate(e.target.value)}
                className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white" required />
            </div>
            <div>
              <label htmlFor="seed-start-method" className="block text-xs text-slate-400 mb-1">Method</label>
              <select id="seed-start-method" value={method} onChange={(e) => setMethod(e.target.value as any)}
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
          <div>
            <label htmlFor="seed-start-medium" className="block text-xs text-slate-400 mb-1">Medium (optional)</label>
            <input id="seed-start-medium" value={medium} onChange={(e) => setMedium(e.target.value)}
              className="w-full px-3 py-2 min-h-11 bg-white/5 border border-white/10 rounded-lg text-white"
              placeholder="e.g., seed starting mix, vermiculite" />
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
          <div>
            <label htmlFor="seed-start-notes" className="block text-xs text-slate-400 mb-1">Notes</label>
            <textarea id="seed-start-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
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
          <div className="grid grid-cols-2 gap-3">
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
          <div className="grid grid-cols-2 gap-3">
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


