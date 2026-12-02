import { useMemo, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Cpu, Download } from 'lucide-react';
import HubDeviceSheet from './HubDeviceSheet';
import { api } from '../../services/api';
import { useHaptics } from '../../hooks/useHaptics';
import {
  buildEspHomeDevices,
  espHomeUpdateCount,
  type EspHomeDeviceEntity,
  type EspHomeDeviceSummary,
} from '../../lib/esphomeDevices';
import { getHardware, getHardwareDevice, physicalDevices, type HardwareDevice, type PhysicalDevice } from '../../lib/hardware';

/** 44px on coarse pointers, dense on desktop (CONTRIBUTING.md, mobile parity). */
const TOUCH = 'min-h-11 pointer-coarse:min-h-11';
const HARDWARE_KEY = ['homehub-hardware'];

export interface EspHomeDevicesPanelProps {
  /** Overrides starting a Drop-In; ending one always presses hassmic's button entity. */
  onDropIn?: (device: EspHomeDeviceSummary) => void | Promise<void>;
}

function messageError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function entityDomain(entityId: string): string {
  return entityId.split('.', 1)[0] ?? '';
}

function dropInActive(device: EspHomeDeviceSummary): boolean {
  return device.dropInState === 'connected' || device.dropInState === 'calling' || device.dropInState === 'ringing';
}

function statusLabel(device: EspHomeDeviceSummary): string {
  if (!device.online) return 'Offline';
  switch (device.dropInState) {
    case 'connected': return 'Drop-In connected';
    case 'calling': return 'Calling';
    case 'ringing': return 'Ringing';
    case 'idle': return 'Ready';
    default: return device.isEcho || device.dropInEntityId ? 'Status unknown' : 'Online';
  }
}

function isEspHomeHardwareDevice(device: PhysicalDevice): boolean {
  if (device.domain === 'esphome') return true;
  return (device.views ?? []).some((view) => view.domain === 'esphome');
}

function toEntity(entity: { entity_id: string; domain: string; name?: string | null; state: { state?: string; attributes?: Record<string, unknown> } | null }): EspHomeDeviceEntity {
  return {
    entity_id: entity.entity_id,
    domain: entity.domain,
    name: entity.name ?? null,
    state: entity.state?.state ?? 'unknown',
    attributes: entity.state?.attributes ?? {},
  };
}

/**
 * ESPHome devices managed by the hub. Voice and Echo controls appear only when
 * the device exposes the matching entities.
 */
export default function EspHomeDevicesPanel({ onDropIn }: EspHomeDevicesPanelProps) {
  const haptics = useHaptics();
  const queryClient = useQueryClient();
  const [dndOverrides, setDndOverrides] = useState<Record<string, boolean>>({});
  const [muteOverrides, setMuteOverrides] = useState<Record<string, boolean>>({});
  const [lightRingOverrides, setLightRingOverrides] = useState<Record<string, boolean>>({});
  const [wakeWordOverrides, setWakeWordOverrides] = useState<Record<string, string>>({});
  const [wakeWord2Overrides, setWakeWord2Overrides] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [updateRequested, setUpdateRequested] = useState<string[]>([]);
  const [updatingAll, setUpdatingAll] = useState(false);
  const [openDeviceId, setOpenDeviceId] = useState<string | null>(null);

  const hardwareQuery = useQuery({
    queryKey: HARDWARE_KEY,
    queryFn: getHardware,
    retry: false,
    refetchInterval: 30_000,
  });

  const esphomeDevices = useMemo(() => {
    const raw = hardwareQuery.data?.devices ?? [];
    const physical = physicalDevices(raw).devices;
    return physical.filter(isEspHomeHardwareDevice);
  }, [hardwareQuery.data]);

  const detailQueries = useQueries({
    queries: esphomeDevices.map((device) => ({
      queryKey: ['homehub-hardware', device.id, 'esphome-section'],
      queryFn: () => getHardwareDevice(device.id),
      retry: false,
      refetchInterval: 30_000,
    })),
  });

  const entitiesByDevice = useMemo(() => {
    const out: Record<string, EspHomeDeviceEntity[]> = {};
    esphomeDevices.forEach((device, index) => {
      const detail = detailQueries[index]?.data;
      out[device.id] = (detail?.entity_list ?? []).map(toEntity);
    });
    return out;
  }, [detailQueries, esphomeDevices]);

  const devices = useMemo(
    () => buildEspHomeDevices(esphomeDevices, entitiesByDevice),
    [entitiesByDevice, esphomeDevices],
  );

  const loading = hardwareQuery.isPending || (esphomeDevices.length > 0 && detailQueries.some((q) => q.isPending));
  const loadError = hardwareQuery.isError ? messageError(hardwareQuery.error) : null;
  const updatesCount = espHomeUpdateCount(devices);
  const updatable = devices.filter((device) => device.updateAvailable && device.updateEntityId);
  const updateAllLabel = updatable.length > 0 && updatable.every((device) => device.isEcho)
    ? 'Update all Echos'
    : 'Update all';
  const areas = hardwareQuery.data?.areas ?? [];
  const openSummary = esphomeDevices.find((device) => device.id === openDeviceId) ?? null;

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: HARDWARE_KEY }),
      ...esphomeDevices.map((device) => queryClient.invalidateQueries({ queryKey: ['homehub-hardware', device.id] })),
    ]);
  };

  const runAction = async (key: string, label: string, task: () => Promise<unknown>) => {
    setActionError(null);
    setBusy(key);
    try {
      await task();
      await haptics.trigger('light');
      await refresh();
    } catch (error) {
      setActionError(`${label}: ${messageError(error)}`);
    } finally {
      setBusy(null);
    }
  };

  const toggleDnd = (device: EspHomeDeviceSummary) => {
    if (!device.dndEntityId) return;
    const next = !(dndOverrides[device.dndEntityId] ?? device.dndOn);
    void runAction(`dnd:${device.deviceId}`, `Could not change Do Not Disturb on ${device.name}`, async () => {
      await api.callHaService(entityDomain(device.dndEntityId!), next ? 'turn_on' : 'turn_off', device.dndEntityId!);
      setDndOverrides((current) => ({ ...current, [device.dndEntityId!]: next }));
    });
  };

  const muteOverridesValue = (device: EspHomeDeviceSummary): boolean =>
    device.muteEntityId ? (muteOverrides[device.muteEntityId] ?? device.muted) : device.muted;

  const toggleMute = (device: EspHomeDeviceSummary) => {
    if (!device.muteEntityId) return;
    const currentMuted = muteOverridesValue(device);
    const nextMuted = !currentMuted;
    const domain = entityDomain(device.muteEntityId);
    // hassmic microphone switch: off = muted. *_mute switches: on = muted.
    const isMicrophone = device.muteEntityId.endsWith('_microphone');
    const service = isMicrophone ? (nextMuted ? 'turn_off' : 'turn_on') : (nextMuted ? 'turn_on' : 'turn_off');
    void runAction(`mute:${device.deviceId}`, `Could not change mute on ${device.name}`, async () => {
      await api.callHaService(domain, service, device.muteEntityId!);
      setMuteOverrides((current) => ({ ...current, [device.muteEntityId!]: nextMuted }));
    });
  };

  const toggleLightRing = (device: EspHomeDeviceSummary) => {
    if (!device.lightRingEntityId) return;
    const currentOn = lightRingOverrides[device.lightRingEntityId] ?? device.lightRingOn;
    const nextOn = !currentOn;
    void runAction(`ring:${device.deviceId}`, `Could not change the light ring on ${device.name}`, async () => {
      await api.callHaService('light', nextOn ? 'turn_on' : 'turn_off', device.lightRingEntityId!);
      setLightRingOverrides((current) => ({ ...current, [device.lightRingEntityId!]: nextOn }));
    });
  };

  const changeWakeWord = (device: EspHomeDeviceSummary, option: string, secondary = false) => {    const entityId = secondary ? device.wakeWord2EntityId : device.wakeWordEntityId;
    if (!entityId || !option) return;
    const key = secondary ? 'wake2' : 'wake';
    const setter = secondary ? setWakeWord2Overrides : setWakeWordOverrides;
    void runAction(`${key}:${device.deviceId}`, `Could not change the wake word on ${device.name}`, async () => {
      await api.callHaService(entityDomain(entityId), 'select_option', entityId, { option });
      setter((current) => ({ ...current, [entityId]: option }));
    });
  };

  const toggleDropIn = (device: EspHomeDeviceSummary) => {
    const active = dropInActive(device);
    if (active && !device.endDropInEntityId) {
      // Name the gap instead of hiding it: the button stays visible and says
      // exactly which entity hassmic must publish.
      setActionError(`Home Hub has no end_drop_in button entity for ${device.name} (node ${device.node}). Publish button.${device.node}_end_drop_in to end Drop-In.`);
      return;
    }
    const entityId = device.dropInEntityId ?? device.satelliteEntityId;
    if (!active && !entityId) {
      setActionError(`Drop-In is unavailable for ${device.name}: Home Hub has published neither a drop-in sensor nor a satellite entity.`);
      return;
    }
    void runAction(`dropin:${device.deviceId}`, `Could not ${active ? 'end' : 'start'} Drop-In on ${device.name}`, async () => {
      if (active) {
        await api.callHaService('button', 'press', device.endDropInEntityId!);
      } else if (onDropIn) {
        await onDropIn(device);
      } else if (device.node) {
        // hassmic's ESPHome node exposes `<node>_drop_in`, not a hassmic domain service.
        await api.callHaService('esphome', `${device.node}_drop_in`, entityId ?? '', { target: device.node });
      }
    });
  };

  const pairBluetooth = (device: EspHomeDeviceSummary) => {
    if (!device.btPairingEntityId) return;
    void runAction(`bt-pair:${device.deviceId}`, `Could not pair the Bluetooth speaker on ${device.name}`, async () => {
      await api.callHaService('switch', 'turn_on', device.btPairingEntityId!);
    });
  };

  const disconnectBluetooth = (device: EspHomeDeviceSummary) => {
    if (!device.btDisconnectEntityId) return;
    void runAction(`bt-disconnect:${device.deviceId}`, `Could not disconnect the Bluetooth speaker on ${device.name}`, async () => {
      await api.callHaService('button', 'press', device.btDisconnectEntityId!);
    });
  };

  const installUpdate = (device: EspHomeDeviceSummary) => {
    if (!device.updateEntityId) return;
    void runAction(`update:${device.deviceId}`, `Could not install the update on ${device.name}`, async () => {
      await api.callHaService('update', 'install', device.updateEntityId!);
      setUpdateRequested((current) => [...new Set([...current, device.deviceId])]);
    });
  };

  const updateAll = async () => {
    setActionError(null);
    setUpdatingAll(true);
    try {
      await api.updateAllEchos();
      await refresh();
    } catch (error) {
      setActionError(`Could not queue updates for all ESPHome devices: ${messageError(error)}`);
    } finally {
      setUpdatingAll(false);
    }
  };

  return (
    <section className="space-y-4" aria-label="ESPHome devices">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold text-slate-100">
            <Cpu size={18} aria-hidden /> ESPHome devices
          </h2>
          <p className="text-xs text-slate-400">
            ESPHome devices managed by Home Hub, including Echo Dots and Echo Shows adopted through hassmic / echo-dot-assist.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {updatesCount >= 2 && (
            <button
              type="button"
              onClick={updateAll}
              disabled={updatingAll}
              className={`${TOUCH} rounded-xl bg-amber-500 px-3 text-sm font-semibold text-amber-950 hover:bg-amber-400 disabled:opacity-50`}
            >
              {updatingAll ? 'Queuing...' : updateAllLabel}
            </button>
          )}
          <span className="rounded-full bg-slate-800 px-3 py-1 text-xs text-slate-300" data-testid="esphome-devices-count">
            {devices.length} {devices.length === 1 ? 'device' : 'devices'}
          </span>
        </div>
      </div>

      {loading && <p role="status" className="rounded-xl bg-slate-800/60 p-4 text-sm text-slate-300">Loading Home Hub devices...</p>}
      {loadError && (
        <p role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-950/50 p-4 text-sm text-red-100">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
          Home Hub is unavailable: {loadError}
        </p>
      )}
      {actionError && (
        <p role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-950/50 p-4 text-sm text-red-100">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
          {actionError}
        </p>
      )}

      {!loading && !loadError && devices.length === 0 && (
        <div role="status" className="rounded-2xl border border-dashed border-slate-700 bg-slate-900/60 p-6 text-sm text-slate-300">
          <p className="text-base font-semibold text-slate-100">No ESPHome devices found</p>
          <p className="mt-2 max-w-2xl leading-relaxed">
            Adopt an Echo Dot with the <code className="rounded bg-slate-800 px-1">donut</code> project or an
            Echo Show with <code className="rounded bg-slate-800 px-1">crown</code>, then add the
            <code className="mx-1 rounded bg-slate-800 px-1">echo-dot-assist</code> (hassmic) node so Home Hub
            publishes its drop-in and satellite entities.
          </p>
          <p className="mt-2 max-w-2xl leading-relaxed">
            Other ESPHome devices will appear here once they are adopted in Home Hub.
          </p>
        </div>
      )}

      {devices.length > 0 && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {devices.map((device) => {
            const dndOn = dndOverrides[device.dndEntityId ?? ''] ?? device.dndOn;
            const muted = muteOverridesValue(device);
            const lightRingOn = lightRingOverrides[device.lightRingEntityId ?? ''] ?? device.lightRingOn;
            const active = dropInActive(device);
            const wakeWord = wakeWordOverrides[device.wakeWordEntityId ?? ''] ?? device.wakeWord;
            const wakeWord2 = wakeWord2Overrides[device.wakeWord2EntityId ?? ''] ?? device.wakeWord2;
            const hasVoiceControls = Boolean(device.wakeWordEntityId || device.wakeWord2EntityId || device.dndEntityId || device.muteEntityId);
            const hasDropIn = Boolean(device.dropInEntityId || device.endDropInEntityId);
            // The End control stays visible even when the end_drop_in button is
            // missing, so toggleDropIn can name the gap instead of hiding it.
            const showDropInButton = active || hasDropIn;
            return (
              <article
                key={device.deviceId}
                data-testid={`esphome-device-${device.deviceId}`}
                className="flex min-w-0 flex-col gap-3 rounded-2xl border border-slate-700/70 bg-slate-900/70 p-4 text-slate-200"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="truncate text-base font-semibold text-white">
                      {device.name}
                      {device.isEcho && <span className="ml-2 rounded-full bg-indigo-500/20 px-2 py-0.5 text-[10px] font-semibold uppercase text-indigo-200">Echo</span>}
                    </h3>
                    <p className="truncate text-[11px] text-slate-400">
                      {[device.area, device.model].filter(Boolean).join(' - ') || 'ESPHome'}
                      {device.node && <span className="ml-1 text-slate-500">node: {device.node}</span>}
                    </p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold ${
                      device.online ? 'bg-emerald-500/15 text-emerald-300' : 'bg-red-500/15 text-red-300'
                    }`}
                  >
                    {statusLabel(device)}
                  </span>
                </div>

                {device.dropInWith && (
                  <p className="text-xs text-slate-300">Drop-In with {device.dropInWith}</p>
                )}

                {device.dndEntityId && (
                  <div className={`${TOUCH} flex items-center justify-between gap-3 rounded-xl bg-slate-800/70 px-3`}>
                    <span className="text-sm">Do Not Disturb <span className="text-slate-400">({dndOn ? 'on' : 'off'})</span></span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={dndOn}
                      aria-label={`Do Not Disturb for ${device.name}`}
                      disabled={busy === `dnd:${device.deviceId}`}
                      onClick={() => toggleDnd(device)}
                      className={`${TOUCH} min-w-11 rounded-lg border border-slate-600 px-2 text-xs font-semibold disabled:opacity-50 ${
                        dndOn ? 'bg-amber-500/25 text-amber-200' : 'bg-slate-700 text-slate-300'
                      }`}
                    >
                      {dndOn ? 'On' : 'Off'}
                    </button>
                  </div>
                )}
                {device.isEcho && !device.dndEntityId && (
                  <p role="status" className="text-[11px] text-amber-300">
                    Do Not Disturb control is not exposed by Home Hub for this node.
                  </p>
                )}

                {device.muteEntityId && (
                  <div className={`${TOUCH} flex items-center justify-between gap-3 rounded-xl bg-slate-800/70 px-3`}>
                    <span className="text-sm">Mute <span className="text-slate-400">({muted ? 'on' : 'off'})</span></span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={muted}
                      aria-label={`Mute for ${device.name}`}
                      disabled={busy === `mute:${device.deviceId}`}
                      onClick={() => toggleMute(device)}
                      className={`${TOUCH} min-w-11 rounded-lg border border-slate-600 px-2 text-xs font-semibold disabled:opacity-50 ${
                        muted ? 'bg-amber-500/25 text-amber-200' : 'bg-slate-700 text-slate-300'
                      }`}
                    >
                      {muted ? 'On' : 'Off'}
                    </button>
                  </div>
                )}

                {device.lightRingEntityId && (
                  <div className={`${TOUCH} flex items-center justify-between gap-3 rounded-xl bg-slate-800/70 px-3`}>
                    <span className="text-sm">Light ring <span className="text-slate-400">({lightRingOn ? 'on' : 'off'})</span></span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={lightRingOn}
                      aria-label={`Light ring for ${device.name}`}
                      disabled={busy === `ring:${device.deviceId}`}
                      onClick={() => toggleLightRing(device)}
                      className={`${TOUCH} min-w-11 rounded-lg border border-slate-600 px-2 text-xs font-semibold disabled:opacity-50 ${
                        lightRingOn ? 'bg-amber-500/25 text-amber-200' : 'bg-slate-700 text-slate-300'
                      }`}
                    >
                      {lightRingOn ? 'On' : 'Off'}
                    </button>
                  </div>
                )}

                {device.wakeWordEntityId && (
                  <label className="block">
                    <span className="text-xs font-medium text-slate-300">Wake word</span>
                    <select
                      aria-label={`Wake word for ${device.name}`}
                      className={`${TOUCH} mt-1 w-full rounded-xl border border-slate-700 bg-slate-800 px-3 text-sm text-slate-100 disabled:opacity-50`}
                      value={wakeWord ?? ''}
                      disabled={device.wakeWordOptions.length === 0 || busy === `wake:${device.deviceId}`}
                      onChange={(event) => changeWakeWord(device, event.target.value)}
                    >
                      {device.wakeWordOptions.length === 0 && <option value="">Not reported</option>}
                      {device.wakeWordOptions.map((option) => <option key={option} value={option}>{option}</option>)}
                    </select>
                  </label>
                )}

                {device.wakeWord2EntityId && (
                  <label className="block">
                    <span className="text-xs font-medium text-slate-300">Wake word 2</span>
                    <select
                      aria-label={`Wake word 2 for ${device.name}`}
                      className={`${TOUCH} mt-1 w-full rounded-xl border border-slate-700 bg-slate-800 px-3 text-sm text-slate-100 disabled:opacity-50`}
                      value={wakeWord2 ?? ''}
                      disabled={device.wakeWord2Options.length === 0 || busy === `wake2:${device.deviceId}`}
                      onChange={(event) => changeWakeWord(device, event.target.value, true)}
                    >
                      {device.wakeWord2Options.length === 0 && <option value="">Not reported</option>}
                      {device.wakeWord2Options.map((option) => <option key={option} value={option}>{option}</option>)}
                    </select>
                  </label>
                )}

                {device.isEcho && !device.wakeWordEntityId && (
                  <p role="status" className="text-[11px] text-amber-300">
                    No wake word select entity is published for this node.
                  </p>
                )}

                {showDropInButton && (
                  <button
                    type="button"
                    aria-label={`${active ? 'End Drop In on' : 'Drop In on'} ${device.name}`}
                    onClick={() => toggleDropIn(device)}
                    disabled={busy === `dropin:${device.deviceId}`}
                    className={`${TOUCH} w-full rounded-xl px-3 text-sm font-semibold disabled:opacity-50 ${
                      active ? 'bg-red-500/20 text-red-200 hover:bg-red-500/30' : 'bg-indigo-500 text-white hover:bg-indigo-400'
                    }`}
                  >
                    {active ? 'End Drop In' : 'Drop In'}
                  </button>
                )}
                {device.isEcho && !hasDropIn && (
                  <p role="status" className="text-[11px] text-amber-300">
                    Drop-In is unavailable for {device.name}: Home Hub has published neither a drop-in sensor nor a satellite entity.
                  </p>
                )}

                <div className="rounded-xl bg-slate-800/50 p-3 text-xs text-slate-300">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>Firmware</span>
                    {device.updateAvailable
                      ? <span className="rounded-full bg-amber-500/20 px-2 py-0.5 font-semibold text-amber-200">Update available</span>
                      : <span className="text-slate-400">{device.updateEntityId ? 'Up to date' : 'Not reported'}</span>}
                  </div>
                  {device.installedVersion && <p className="mt-1 text-slate-400">Installed: {device.installedVersion}</p>}
                  {device.updateAvailable && device.latestVersion && <p className="mt-1 text-slate-400">Latest: {device.latestVersion}</p>}
                  {device.updateAvailable && device.updateEntityId && (
                    <button
                      type="button"
                      aria-label={`Install firmware update for ${device.name}`}
                      onClick={() => installUpdate(device)}
                      disabled={busy === `update:${device.deviceId}`}
                      className={`${TOUCH} mt-2 flex w-full items-center justify-center gap-2 rounded-xl bg-amber-500 px-3 text-sm font-semibold text-amber-950 hover:bg-amber-400 disabled:opacity-50`}
                    >
                      <Download size={15} aria-hidden /> Install
                    </button>
                  )}
                  {updateRequested.includes(device.deviceId) && (
                    <p role="status" className="mt-1 text-emerald-300">Install requested; the hub will report the new version.</p>
                  )}
                </div>

                <div className="mt-auto flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setOpenDeviceId(device.deviceId)}
                    className={`${TOUCH} flex-1 rounded-xl border border-slate-700 px-3 text-sm font-medium text-slate-200 hover:bg-slate-800`}
                  >
                    Device page
                  </button>
                  {device.isEcho && device.webUiUrl && (
                    <a
                      href={device.webUiUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`${TOUCH} flex flex-1 items-center justify-center rounded-xl border border-slate-700 px-3 text-sm font-medium text-slate-200 hover:bg-slate-800`}
                    >
                      Echo Settings
                    </a>
                  )}
                </div>

                {device.isEcho && !device.webUiUrl && (
                  <p role="status" className="text-[11px] text-amber-300">
                    Echo Settings URL is not published or is not a safe http(s) address.
                  </p>
                )}

                {device.btPairingEntityId && (
                  <div
                    className={`${TOUCH} flex flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-800/70 px-3 pt-2 pb-1 text-xs text-slate-300`}
                    aria-label={`Bluetooth speaker for ${device.name}`}
                  >
                    <span>Bluetooth Speaker</span>
                    {device.btPairingOn ? (
                      <span className="text-emerald-300">Paired</span>
                    ) : (
                      <button
                        type="button"
                        aria-label={`Pair Bluetooth on ${device.name}`}
                        disabled={busy === `bt-pair:${device.deviceId}`}
                        onClick={() => pairBluetooth(device)}
                        className={`${TOUCH} rounded-lg border border-slate-600 px-2 text-xs font-semibold disabled:opacity-50 ${
                          device.btPairingOn ? 'bg-amber-500/25 text-amber-200' : 'bg-slate-700 text-slate-300'
                        }`}
                      >
                        Pair
                      </button>
                    )}
                    {device.btDisconnectEntityId && (
                      <button
                        type="button"
                        aria-label={`Disconnect Bluetooth on ${device.name}`}
                        disabled={busy === `bt-disconnect:${device.deviceId}`}
                        onClick={() => disconnectBluetooth(device)}
                        className={`${TOUCH} rounded-lg border border-slate-600 px-2 text-xs font-semibold disabled:opacity-50`}
                      >
                        Disconnect
                      </button>
                    )}
                    {device.btConnectedDevice && (
                      <span className="text-[11px] text-slate-400">
                        Connected: {device.btConnectedDevice}
                      </span>
                    )}
                  </div>
                )}

                {!hasVoiceControls && !hasDropIn && (
                  <p className="text-[11px] text-slate-500">No voice controls reported for this device.</p>
                )}
              </article>
            );
          })}
        </div>
      )}

      {openDeviceId && (
        <HubDeviceSheet
          deviceId={openDeviceId}
          summary={(openSummary ?? null) as HardwareDevice | null}
          areas={areas}
          onClose={() => setOpenDeviceId(null)}
        />
      )}
    </section>
  );
}
