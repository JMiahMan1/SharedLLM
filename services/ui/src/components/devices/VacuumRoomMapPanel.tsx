import { useCallback, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bluetooth, MapPinned, Play } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  getVacuumRooms,
  testVacuumSegment,
  updateVacuumRooms,
  type VacuumRoomEntry,
  type VacuumSegment,
} from '../../lib/roomMap';

const VAC_KEY = ['vacuum-room-map'];
const THIS_PHONE = 'this-phone';
const TAG = 'tag';

const button = 'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg border border-white/10 px-3 text-sm text-slate-200 hover:bg-white/5 disabled:opacity-50';
const primary = 'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-4 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50';
const field = 'min-h-11 w-full rounded-lg border border-white/10 bg-black/20 px-3 text-sm text-white placeholder:text-slate-500';

const STATE_TONE: Record<string, string> = {
  docked: 'bg-emerald-500/15 text-emerald-300',
  cleaning: 'bg-blue-500/15 text-blue-300',
  returning: 'bg-amber-500/15 text-amber-300',
};

const SOURCE_TONE: Record<string, string> = {
  manual: 'bg-slate-500/15 text-slate-300',
  ble: 'bg-emerald-500/15 text-emerald-300',
  auto_name: 'bg-blue-500/15 text-blue-300',
  unmapped: 'bg-slate-900/50 text-slate-500',
};

const SOURCE_LABEL: Record<string, string> = {
  manual: 'Manual',
  ble: 'BLE learned',
  auto_name: 'Auto',
  unmapped: 'Unmapped',
};

type SegmentRowProps = {
  seg: VacuumSegment;
  areas: Array<{ area_id: string; name: string }>;
  onAreaChange: (areaId: string | null) => void;
  onTest: () => void;
  testing: Set<number>;
};

function SegmentRow({ seg, areas, onAreaChange, onTest, testing }: SegmentRowProps) {
  const currentArea = seg.mapped_area_id ?? null;
  return (
    <li key={seg.id} className="flex flex-wrap items-center gap-2 px-3 py-2" data-testid="vacuum-segment">
      <div className="min-w-0 flex-1">
        <p className="break-words text-sm font-medium text-white">{seg.name} (ID {seg.id})</p>
        <p className="text-xs text-slate-400">
          <span className={`mr-1 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${SOURCE_TONE[seg.source]}`}>
            {SOURCE_LABEL[seg.source]}
          </span>
          {seg.mapped_area_name && ` | ${seg.mapped_area_name}`}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select className={field} value={currentArea ?? ''} onChange={(e) => onAreaChange(e.target.value || null)} aria-label={`Area for ${seg.name}`}>
          <option value="">Unmapped</option>
          {areas.map((a) => (
            <option key={a.area_id} value={a.area_id}>{a.name}</option>
          ))}
        </select>
        <button type="button" className={button} disabled={testing.has(seg.id)} onClick={() => void onTest()} data-testid="vacuum-test-segment">
          {testing.has(seg.id) ? <Play size={14} className="animate-spin" /> : <Play size={14} />} Test
        </button>
      </div>
    </li>
  );
}

type VacuumRowProps = {
  vacuum: VacuumRoomEntry;
  areas: Array<{ area_id: string; name: string }>;
  selectedTracker: string;
  customTag: string;
  onAreaChange: (segId: number, areaId: string | null) => void;
  onTest: (segId: number) => void;
  onTrackerChange: (value: string) => void;
  onCustomTag: (value: string) => void;
  onAutoLearn: () => void;
  testing: Set<number>;
  saving: boolean;
};

function VacuumRow({ vacuum, areas, selectedTracker, customTag, onAreaChange, onTest, onTrackerChange, onCustomTag, onAutoLearn, testing, saving }: VacuumRowProps) {
  const live = vacuum.current_area_name || vacuum.current_room;
  const mappedSegments = useMemo(() => {
    const byArea = new Map<string, number[]>();
    vacuum.segments.forEach((s) => {
      if (s.mapped_area_id) {
        const arr = byArea.get(s.mapped_area_id) ?? [];
        arr.push(s.id);
        byArea.set(s.mapped_area_id, arr);
      }
    });
    return byArea;
  }, [vacuum.segments]);

  const areaNameById = useMemo(() => Object.fromEntries(areas.map((a) => [a.area_id, a.name])), [areas]);

  return (
    <section key={vacuum.entity_id} className="glass-panel overflow-hidden rounded-xl border border-white/10" data-testid="vacuum-row">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/5 px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="text-lg font-semibold text-white" data-testid="vacuum-name">{vacuum.name}</p>
          <p className="flex items-center gap-2 text-xs text-slate-400">
            <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${STATE_TONE[vacuum.state] ?? 'bg-slate-500/15 text-slate-300'}`}>{vacuum.state}</span>
            {live && <span className="text-slate-300">| {vacuum.current_area_name ?? vacuum.current_room}</span>}
          </p>
        </div>
        <button type="button" className={primary} disabled={saving} data-testid="vacuum-save">
          <MapPinned size={14} /> Save rooms
        </button>
      </header>

      <div className="space-y-3 p-4">
        <div className="space-y-1">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white"><Bluetooth size={14} className="text-sky-400" /> Segments</h3>
          <p className="text-xs text-slate-400">Pick the HomeHub area each segment (Room 1..Room N) belongs to, then save. Changing one segment saves the whole area map at once.</p>
        </div>

        <ul className="divide-y divide-white/5 rounded-xl border border-white/5" aria-label="Vacuum segments">
          {vacuum.segments.length === 0 && (
            <li className="px-3 py-3 text-sm text-slate-500">No segments reported by the vacuum yet.</li>
          )}
          {vacuum.segments.map((seg) => (
            <SegmentRow key={seg.id} seg={seg} areas={areas}
              onAreaChange={(areaId) => onAreaChange(seg.id, areaId)}
              onTest={() => void onTest(seg.id)}
              testing={testing} />
          ))}
        </ul>

        {[...mappedSegments.entries()].filter(([, ids]) => ids.length > 1).map(([areaId, ids]) => (
          <p key={areaId} className="rounded-lg bg-amber-500/10 p-3 text-sm text-amber-200" role="alert" data-testid="vacuum-duplicate-area">
            {areaNameById[areaId] ?? areaId} is on segments {ids.join(', ')}; each area should map to one segment only.
          </p>
        ))}
      </div>

      <div className="space-y-3 p-4 border-t border-white/5">
        <div className="space-y-1">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">BLE auto-calibration</h3>
          <p className="text-xs text-slate-400">Attach a Bluetooth tag (or ride a phone) on the vacuum. As it cleans each segment, Jarvis matches its live Bluetooth room against the segment ID automatically.</p>
        </div>

        <label className="flex items-center gap-2 cursor-pointer select-none" data-testid="vacuum-ble-auto-learn">
          <input type="checkbox" checked={vacuum.ble_auto_learn} onChange={() => void onAutoLearn()} aria-label="Auto-calibrate rooms with Bluetooth tag" />
          <span className="text-sm text-white">Auto-calibrate rooms with Bluetooth tag</span>
        </label>

        <fieldset className="space-y-2" disabled={!vacuum.ble_auto_learn || saving} data-testid="vacuum-ble-tracker">
          <label className="block text-xs text-slate-400">
            Bluetooth tag
            <select className={field} value={selectedTracker} onChange={(e) => onTrackerChange(e.target.value)} aria-label="Bluetooth tag">
              <option value="">None</option>
              <option value={THIS_PHONE}>This phone</option>
              <option value={TAG}>A tag or beacon id</option>
            </select>
          </label>
          {selectedTracker === TAG && (
            <label className="block text-xs text-slate-400">
              Tag id
              <input className={field} value={customTag} onChange={(e) => onCustomTag(e.target.value)} placeholder="uuid-major-minor" aria-label="Tag id" autoCapitalize="off" autoCorrect="off" spellCheck={false} />
            </label>
          )}
        </fieldset>

        {saving && <p className="text-xs text-slate-500">Saving...</p>}
      </div>
    </section>
  );
}

export default function VacuumRoomMapPanel() {
  const queryClient = useQueryClient();
  const rooms = useQuery({ queryKey: VAC_KEY, queryFn: getVacuumRooms, retry: false });
  const [trackerChoice, setTrackerChoice] = useState<string>('');
  const [customTag, setCustomTag] = useState('');
  const [testing, setTesting] = useState<Set<number>>(new Set());
  const [saving, setSaving] = useState<boolean>(false);

  const areas = rooms.data?.areas ?? [];
  const vacuums = rooms.data?.vacuums ?? [];

  const loadError = rooms.error;
  const loading = rooms.isLoading;

  const update = useMutation({
    mutationFn: ({ entityId, body }: { entityId: string; body: { area_map?: Record<string, number | null>; ble_tracker?: string | null; ble_auto_learn?: boolean } }) =>
      updateVacuumRooms(entityId, body),
    onSuccess: (_data, vars) => {
      setSaving(false);
      toast.success(`${vars.entityId.split('.').pop() ?? vars.entityId} rooms saved.`);
      void queryClient.invalidateQueries({ queryKey: VAC_KEY });
    },
    onError: (err) => {
      setSaving(false);
      toast.error(`Vacuum rooms did not save: ${(err as Error).message || 'Try again.'}`);
    },
  });

  const runTest = useMutation({
    mutationFn: ({ entityId, segmentId }: { entityId: string; segmentId: number }) =>
      testVacuumSegment(entityId, segmentId),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: VAC_KEY }); },
    onError: (err) => toast.error(`Test did not run: ${(err as Error).message || 'Try again.'}`),
    onSettled: () => { setTesting(new Set()); },
  });

  const onAreaChange = useCallback((segId: number, areaId: string | null) => {
    const vacuum = vacuums.find((v) => v.segments.some((s) => s.id === segId));
    if (!vacuum) return;
    const areaMap: Record<string, number | null> = { ...vacuum.area_map };
    for (const s of vacuum.segments) {
      if (s.id !== segId && s.mapped_area_id === areaId) {
        areaMap[s.name] = null;
      }
    }
    const seg = vacuum.segments.find((s) => s.id === segId);
    if (seg) areaMap[seg.name] = areaId as unknown as number | null;
    setSaving(true);
    void update.mutate({ entityId: vacuum.entity_id, body: { area_map: areaMap } });
  }, [vacuums, update]);

  const onTest = useCallback((segId: number) => {
    const vacuum = vacuums.find((v) => v.segments.some((s) => s.id === segId));
    if (!vacuum) return;
    setTesting((prev) => new Set([...prev, segId]));
    void runTest.mutate({ entityId: vacuum.entity_id, segmentId: segId });
  }, [vacuums, runTest]);

  const onTrackerChange = useCallback((value: string) => {
    const vacuum = vacuums[0];
    if (!vacuum) return;
    setTrackerChoice(value);
    setSaving(true);
    let tracker: string | null = null;
    if (value === THIS_PHONE) tracker = THIS_PHONE;
    else if (value === TAG) tracker = customTag.trim() || null;
    else tracker = value || null;
    void update.mutate({ entityId: vacuum.entity_id, body: { ble_tracker: tracker } });
  }, [vacuums, customTag, update]);

  const onCustomTag = useCallback((value: string) => {
    setCustomTag(value);
  }, []);

  const onAutoLearn = useCallback(() => {
    const vacuum = vacuums[0];
    if (!vacuum) return;
    setSaving(true);
    void update.mutate({ entityId: vacuum.entity_id, body: { ble_auto_learn: !vacuum.ble_auto_learn } });
  }, [vacuums, update]);

  const selectedTracker = (trackerChoice || '') as string;

  return (
    <section className="overflow-hidden rounded-2xl border border-white/10" data-testid="vacuum-room-map">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/5 px-4 py-3">
        <span className="flex min-w-0 items-center gap-2.5 text-base font-semibold text-white [&>svg]:h-[18px] [&>svg]:w-[18px] [&>svg]:shrink-0 [&>svg]:text-sky-400">
          <Bluetooth size={14} /> Vacuum rooms
        </span>
      </header>

      <div className="space-y-4 p-4">
        <p className="text-sm text-slate-300">
          Map each vacuum's raw segments (Room 1..Room N) to HomeHub areas, then turn on BLE auto-calibration so Jarvis re-learns the map as the vacuum cleans with a Bluetooth tag (or a phone) on board.
        </p>

        {loadError && <p className="text-sm text-amber-300/90" role="alert" data-testid="vacuum-load-error">{String(loadError)}</p>}
        {loading && <p className="text-sm text-slate-500">Loading vacuums...</p>}
        {!loading && vacuums.length === 0 && (
          <p className="text-sm text-slate-500" data-testid="vacuum-none">No vacuums found. Add a vacuum integration first.</p>
        )}

        {!loading && vacuums.map((vacuum) => (
          <VacuumRow key={vacuum.entity_id} vacuum={vacuum} areas={areas}
            selectedTracker={selectedTracker} customTag={customTag}
            onAreaChange={onAreaChange} onTest={onTest}
            onTrackerChange={onTrackerChange} onCustomTag={onCustomTag} onAutoLearn={onAutoLearn}
            testing={testing} saving={saving} />
        ))}
      </div>
    </section>
  );
}
