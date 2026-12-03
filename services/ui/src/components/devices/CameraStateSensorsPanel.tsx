import { useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Camera, ChevronDown, Plus, RefreshCw, Trash2, X } from 'lucide-react';
import { cameraMediaUrl } from '../../lib/cameras';
import { errorText } from '../../lib/errorText';
import { useMediaToken } from '../../lib/mediaToken';
import {
  STATE_SENSORS_KEY, addStateSensor, captureStateReference, changeStateSensor, clampRegion, deleteStateReference,
  deleteStateSensor, detectStateSensor, detectionText, draftOf, draftProblem, getStateSensorSettings, regionFromPoints,
  sensorText, type DetectionPreview, type OpenClosed, type Region, type StateSensor, type StateSensorDraft, type StateSensorSettings,
} from '../../lib/cameraStateSensors';
import { confirmDialog } from '../ui/confirmDialog';
import SetupSection from './SetupSection';
import { BTN, DANGER, INPUT } from './setupStyles';

const FIELD = 'text-xs text-slate-400';
const CARD = 'rounded-xl border border-white/10 bg-white/5 p-3 space-y-3';

type Drag =
  | { mode: 'move'; startX: number; startY: number; origin: Region }
  | { mode: 'resize'; origin: Region }
  | { mode: 'draw'; startX: number; startY: number };

/** The live picture with a rectangle to draw or adjust, in relative coordinates. */
function RegionEditor({ cameraId, region, onChange }: {
  cameraId: string; region: Region; onChange: (region: Region) => void;
}) {
  const token = useMediaToken();
  const box = useRef<HTMLDivElement>(null);
  const [tick, setTick] = useState(0);
  const [imgFailed, setImgFailed] = useState(false);
  const [failedCamera, setFailedCamera] = useState<string>('');
  const [drag, setDrag] = useState<Drag | null>(null);
  const source = cameraId ? cameraMediaUrl(token, cameraId, 'snapshot', { t: String(tick) }) : null;
  const showImage = Boolean(source) && !(imgFailed && failedCamera === cameraId);

  const point = (event: ReactPointerEvent<HTMLDivElement>) => {
    const bounds = box.current?.getBoundingClientRect();
    if (!bounds) return { x: 0, y: 0 };
    return {
      x: Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width)),
      y: Math.min(1, Math.max(0, (event.clientY - bounds.top) / bounds.height)),
    };
  };

  const down = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const at = point(event);
    const handle = (event.target as HTMLElement).dataset.handle;
    if (handle === 'resize') {
      setDrag({ mode: 'resize', origin: { ...region } });
    } else if (at.x >= region.x && at.x <= region.x + region.width
      && at.y >= region.y && at.y <= region.y + region.height) {
      setDrag({ mode: 'move', startX: at.x, startY: at.y, origin: { ...region } });
    } else {
      setDrag({ mode: 'draw', startX: at.x, startY: at.y });
      onChange(clampRegion({ x: at.x, y: at.y, width: 0.02, height: 0.02 }));
    }
  };

  const move = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag) return;
    const at = point(event);
    if (drag.mode === 'draw') {
      onChange(regionFromPoints(drag.startX, drag.startY, at.x, at.y));
    } else if (drag.mode === 'move') {
      onChange(clampRegion({ ...drag.origin, x: drag.origin.x + at.x - drag.startX, y: drag.origin.y + at.y - drag.startY }));
    } else {
      onChange(clampRegion({
        ...drag.origin, width: at.x - drag.origin.x, height: at.y - drag.origin.y,
      }));
    }
  };

  const up = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    setDrag(null);
  };

  return (
    <div className="space-y-2">
      <div ref={box} data-testid="camera-state-region"
        className="relative aspect-video w-full touch-none overflow-hidden rounded-xl border border-white/10 bg-black/40"
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
        {showImage && source ? (
          <img src={source} alt="The camera's current picture" className="h-full w-full object-cover" draggable={false}
            onError={() => { setFailedCamera(cameraId); setImgFailed(true); }} />
        ) : (
          <p className="flex h-full items-center justify-center px-4 text-center text-xs text-slate-400">
            The camera picture appears here when it is available.
          </p>
        )}
        <div className="pointer-events-none absolute border-2 border-cyan-400 bg-cyan-400/15"
          style={{
            left: `${region.x * 100}%`, top: `${region.y * 100}%`,
            width: `${region.width * 100}%`, height: `${region.height * 100}%`,
          }}>
          <span data-handle="resize"
            className="pointer-events-auto absolute -bottom-2 -right-2 h-5 w-5 cursor-nwse-resize rounded-full border-2 border-cyan-300 bg-slate-900" />
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] text-slate-400">Drag on the picture to draw the door. Drag inside to move it.</p>
        <button type="button" className={BTN} onClick={() => { setImgFailed(false); setTick((n) => n + 1); }} disabled={!cameraId}>
          <RefreshCw size={14} /> New picture
        </button>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {(['x', 'y', 'width', 'height'] as const).map((key) => (
          <label key={key} className={FIELD}>{key === 'width' ? 'Width' : key === 'height' ? 'Height' : key.toUpperCase()}
            <input className={INPUT} type="number" inputMode="decimal" step={0.01} min={0} max={1}
              value={region[key]}
              onChange={(e) => onChange(clampRegion({ ...region, [key]: Number(e.target.value) }))} />
          </label>
        ))}
      </div>
    </div>
  );
}

export default function CameraStateSensorsPanel() {
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: STATE_SENSORS_KEY, queryFn: getStateSensorSettings, retry: false });
  const [draft, setDraft] = useState<StateSensorDraft | null>(null);
  const [sensorId, setSensorId] = useState<string | null>(null);
  const [preview, setPreview] = useState<DetectionPreview | null>(null);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);

  const save = useMutation({
    mutationFn: (change: { sensorId: string | null; draft: StateSensorDraft }) => (
      change.sensorId ? changeStateSensor(change.sensorId, change.draft) : addStateSensor(change.draft)),
    onSuccess: (data) => queryClient.setQueryData(STATE_SENSORS_KEY, data),
  });

  const data = settings.data;
  const sensors = Array.isArray(data?.sensors) ? data.sensors : [];
  const cameras = Array.isArray(data?.cameras) ? data.cameras : [];
  const twins = Array.isArray(data?.twins) ? data.twins : [];
  const current = sensorId ? sensors.find((s) => s.id === sensorId) : undefined;
  const shown = preview ?? current?.current ?? null;

  const store = (next: StateSensorSettings) => queryClient.setQueryData(STATE_SENSORS_KEY, next);

  const openEditor = (sensor: StateSensor | null = null) => {
    if (!data) return;
    if (!sensor && !cameras.length) {
      toast.error('Add a camera first. It shows up here once it is set up.');
      return;
    }
    setSensorId(sensor?.id ?? null);
    setDraft(draftOf(sensor, data.defaults, cameras[0]?.entity_id));
    setPreview(null);
    setTried(false);
  };

  const persist = async (): Promise<string | null> => {
    if (!draft || !data) return null;
    const problem = draftProblem(draft, data.limits);
    setTried(true);
    if (problem) {
      toast.error(problem);
      return null;
    }
    setBusy(true);
    try {
      const next = await save.mutateAsync({ sensorId, draft });
      const savedId = sensorId ?? next.created_id ?? null;
      if (savedId) {
        setSensorId(savedId);
        const saved = next.sensors.find((s) => s.id === savedId);
        if (saved) setDraft(draftOf(saved, next.defaults));
      }
      toast.success('Saved.');
      return savedId;
    } catch (err) {
      toast.error(errorText(err));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const capture = async (label: OpenClosed) => {
    const savedId = await persist();
    if (!savedId) return;
    setBusy(true);
    try {
      const next = await captureStateReference(savedId, label, `Captured ${new Date().toLocaleString()}`);
      store(next);
      setPreview(await detectStateSensor(savedId));
      toast.success(`Saved a ${label} reference.`);
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const check = async () => {
    const savedId = await persist();
    if (!savedId) return;
    setBusy(true);
    try {
      setPreview(await detectStateSensor(savedId));
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const forget = async (referenceId: string) => {
    if (!sensorId) return;
    try {
      store(await deleteStateReference(sensorId, referenceId));
      toast.success('Reference removed.');
    } catch (err) {
      toast.error(errorText(err));
    }
  };

  const remove = async (target: string) => {
    const sensor = data?.sensors.find((s) => s.id === target);
    if (!sensor) return;
    const ok = await confirmDialog({
      title: `Delete ${sensor.name}?`,
      body: 'Its reference pictures and history stay with the sensor until it is deleted. This removes both.',
      confirmLabel: 'Delete sensor', danger: true,
    });
    if (!ok) return;
    try {
      store(await deleteStateSensor(target));
      setDraft(null);
      setSensorId(null);
      setPreview(null);
      toast.success(`${sensor.name} was deleted.`);
    } catch (err) {
      toast.error(errorText(err));
    }
  };

  const problem = draft ? draftProblem(draft, data?.limits) : null;
  const openNeedsPicture = Boolean(draft && !draft.name.trim());

  return (
    <SetupSection title="Camera state sensors" icon={Camera} testId="camera-state-sensors"
      aside={<button type="button" className={BTN} onClick={() => openEditor()}><Plus size={14} /> Add camera state sensor</button>}>
      <div className="space-y-4 p-4">
        <p className="text-xs text-slate-400">
          A camera tells whether a door, gate or shutter is open by comparing its picture with labelled reference
          pictures. Nothing leaves HomeHub. Pick the camera, draw the door, then capture pictures with it open and
          closed, in daylight and at night.
        </p>

        {settings.isError && (
          <p className="text-sm text-rose-300">The camera state sensors could not be loaded. {errorText(settings.error)}</p>
        )}

        {data && sensors.length === 0 && !draft && (
          <p className="rounded-xl border border-dashed border-white/10 p-4 text-sm text-slate-400">
            No camera state sensors yet. Add one to see whether a door is open even when its wired sensor is stuck.
          </p>
        )}

        {data && sensors.length > 0 && (
          <ul className="space-y-2" data-testid="camera-state-sensor-list">
            {sensors.map((sensor) => (
              <li key={sensor.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-white/10 bg-white/5 p-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-white">{sensor.name}</p>
                  <p className="text-[11px] text-slate-400">
                    {sensor.camera_name}
                    {sensor.entity_id ? `, ${sensor.entity_id}` : ''}
                    {sensor.references.length ? `, ${sensor.references.length} reference${sensor.references.length === 1 ? '' : 's'}` : ', not calibrated'}
                  </p>
                  <p className="text-xs text-slate-300">{sensorText(sensor)}</p>
                </div>
                <button type="button" className={BTN} onClick={() => openEditor(sensor)}>Adjust</button>
                <button type="button" className={DANGER} aria-label={`Delete ${sensor.name}`} onClick={() => void remove(sensor.id)}>
                  <Trash2 size={14} />
                </button>
              </li>
            ))}
          </ul>
        )}

        {draft && data && (
          <form className={CARD} data-testid="camera-state-editor" aria-label={sensorId ? 'Adjust camera state sensor' : 'Add camera state sensor'}
            onSubmit={(e) => { e.preventDefault(); void persist(); }}>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className={FIELD}>Name
                <input className={INPUT} value={draft.name} maxLength={80} placeholder="Garage door"
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label className={FIELD}>Camera
                <select className={INPUT} value={draft.camera_entity_id}
                  onChange={(e) => setDraft({ ...draft, camera_entity_id: e.target.value })}>
                  <option value="">Choose a camera</option>
                  {cameras.map((camera) => <option key={camera.entity_id} value={camera.entity_id}>{camera.name}</option>)}
                </select>
              </label>
              <label className={FIELD}>It is a
                <select className={INPUT} value={draft.device_class}
                  onChange={(e) => setDraft({ ...draft, device_class: e.target.value as StateSensorDraft['device_class'] })}>
                  <option value="door">Door</option>
                  <option value="garage_door">Garage door</option>
                  <option value="opening">Opening</option>
                  <option value="window">Window</option>
                </select>
              </label>
              <label className={FIELD}>Wired contact to compare (optional)
                <select className={INPUT} value={draft.twin_sensor_entity_id ?? ''}
                  onChange={(e) => setDraft({ ...draft, twin_sensor_entity_id: e.target.value || null })}>
                  <option value="">None</option>
                  {twins.map((twin) => <option key={twin.entity_id} value={twin.entity_id}>{twin.name}</option>)}
                </select>
              </label>
              <label className={FIELD}>Check every (seconds)
                <input className={INPUT} type="number" inputMode="numeric" min={data.limits.poll_interval[0]}
                  max={data.limits.poll_interval[1]} value={draft.poll_interval}
                  onChange={(e) => setDraft({ ...draft, poll_interval: Number(e.target.value) })} />
              </label>
              <label className={FIELD}>Checks before it changes
                <input className={INPUT} type="number" inputMode="numeric" min={data.limits.debounce_checks[0]}
                  max={data.limits.debounce_checks[1]} value={draft.debounce_checks}
                  onChange={(e) => setDraft({ ...draft, debounce_checks: Number(e.target.value) })} />
              </label>
            </div>

            <RegionEditor cameraId={draft.camera_entity_id} region={draft.region}
              onChange={(region) => setDraft({ ...draft, region })} />

            <div className="flex flex-wrap gap-2">
              <button type="button" className={BTN} disabled={busy} onClick={() => void capture('open')}>Capture as Open</button>
              <button type="button" className={BTN} disabled={busy} onClick={() => void capture('closed')}>Capture as Closed</button>
              <button type="button" className={BTN} disabled={busy} onClick={() => void check()}>
                <ChevronDown size={14} /> Check now
              </button>
            </div>

            {shown && (
              <p className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-3 text-sm text-white" data-testid="camera-state-preview">
                Current: {detectionText(shown)}
                {shown.reason && shown.state !== 'unknown' ? ` (${shown.reason})` : ''}
              </p>
            )}

            {current?.references.length ? (
              <ul className="flex flex-wrap gap-2" aria-label="Reference pictures">
                {current.references.map((reference) => (
                  <li key={reference.id} className="relative w-24 rounded-lg border border-white/10 bg-black/20 p-1">
                    {reference.thumbnail
                      ? <img src={reference.thumbnail} alt={`${reference.label} reference`} className="h-16 w-full rounded object-cover" />
                      : <div className="h-16 w-full rounded bg-slate-800" />}
                    <p className="text-center text-[11px] capitalize text-slate-300">{reference.label}</p>
                    <button type="button" aria-label={`Delete the ${reference.label} reference`}
                      className="absolute -right-1 -top-1 flex h-6 w-6 items-center justify-center rounded-full border border-white/20 bg-slate-900 text-slate-300"
                      onClick={() => void forget(reference.id)}><X size={12} /></button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-amber-200">Capture at least one Open and one Closed picture before it can tell.</p>
            )}

            {tried && problem && <p className="text-xs text-rose-300">{problem}</p>}
            {openNeedsPicture && <p className="text-xs text-slate-400">Saving creates the sensor; capture a picture once its name and camera are set.</p>}

            <div className="flex flex-wrap items-center justify-end gap-2">
              {sensorId && (
                <button type="button" className={DANGER} onClick={() => void remove(sensorId)}>
                  <Trash2 size={14} /> Delete sensor
                </button>
              )}
              <button type="button" className={BTN} onClick={() => { setDraft(null); setSensorId(null); setPreview(null); }}>
                Cancel
              </button>
              <button type="submit" className="min-h-11 rounded-lg bg-cyan-500 px-4 text-sm font-medium text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
                disabled={busy || save.isPending}>
                {busy ? 'Working...' : 'Save'}
              </button>
            </div>
          </form>
        )}
      </div>
    </SetupSection>
  );
}
