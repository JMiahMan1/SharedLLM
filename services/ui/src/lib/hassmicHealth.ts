/**
 * A hassmic Echo's health and diagnostics, as HomeHub builds it (services/homehub/hassmic_health.py) and the
 * gateway proxies it (`/api/homehub/devices/{id}/hassmic`). One snapshot per Echo, read from state the hub
 * already holds, so reading it costs the Echo nothing: the section polls nothing and asks again only when
 * somebody presses refresh.
 */
import { apiClient } from '../services/api';
import type { HardwareDetail } from './hardware';

/** `ok` and `degraded` mean the Echo is connected; `offline` means the hub cannot reach it at all. */
export type HealthSeverity = 'ok' | 'degraded' | 'offline' | 'unknown';

export interface HealthReason {
  source: string;
  text: string;
}

export interface HassmicHealth {
  supported: boolean;
  device_id?: string | null;
  entry_id?: string | null;
  name?: string | null;
  severity?: HealthSeverity;
  reasons?: string[];
  checked_at?: string | null;
  reachable?: boolean;
  firmware?: { version?: string | null; model?: string | null };
  online_updates?: { available?: boolean | null; installed_version?: string | null; latest_version?: string | null };
  wake?: {
    engine?: string | null;
    engine_label?: string | null;
    online_updates?: string | null;
    installed_models?: string[];
    wanted_models?: string[];
    missing_models?: string[];
    sensitivity?: string | null;
    sensitivity_label?: string | null;
    sensitivity_reason?: string | null;
    models_reason?: string | null;
    last_detection?: { at?: string | null; wake_word?: string | null; probability?: number | null } | null;
  };
  arbitration?: { in_network?: boolean; logged_in?: boolean };
  microphone?: {
    state?: string | null;
    reason?: string | null;
    dead_since?: string | null;
    last_automatic_reboot?: string | null;
  };
  network?: { host?: string | null; port?: number | null; has_web_login?: boolean };
  restarts?: {
    supported?: boolean;
    connected?: boolean | null;
    last?: {
      at?: string | null; kind?: string | null; summary?: string | null;
      cause?: string | null; downtime_s?: number | null;
    } | null;
    counts_24h?: Record<string, number> | null;
    reset_reason?: string | null;
    uptime?: number | null;
    missing_sensors?: string[];
  };
  errors?: HealthReason[];
  /** Only on the answer to a refresh: the hub asked the Echo again in the background. */
  refreshing?: boolean;
}

export const hassmicHealthKey = (deviceId: string) => ['hassmic-health', deviceId];

export async function getHassmicHealth(deviceId: string): Promise<HassmicHealth> {
  const resp = await apiClient.get(`/api/homehub/devices/${encodeURIComponent(deviceId)}/hassmic`);
  return resp.data as HassmicHealth;
}

/** Ask the hub to reconcile with the Echo now; the hub answers at once and does the work in the background. */
export async function refreshHassmicHealth(deviceId: string): Promise<HassmicHealth> {
  const resp = await apiClient.post(`/api/homehub/devices/${encodeURIComponent(deviceId)}/hassmic/refresh`);
  return resp.data as HassmicHealth;
}

/** The word the status chip shows for a severity. */
export const SEVERITY_TEXT: Record<HealthSeverity, string> = {
  ok: 'OK',
  degraded: 'Needs attention',
  offline: 'Offline',
  unknown: 'Not read yet',
};

/** The chip's colours: healthy, something to fix, unreachable, or not known yet. */
export const SEVERITY_TONE: Record<HealthSeverity, string> = {
  ok: 'border-emerald-400/30 bg-emerald-500/15 text-emerald-100',
  degraded: 'border-amber-400/30 bg-amber-500/15 text-amber-100',
  offline: 'border-rose-400/30 bg-rose-500/15 text-rose-100',
  unknown: 'border-slate-400/30 bg-slate-500/15 text-slate-200',
};

/** Whether a device is a hassmic Echo: its firmware says so, or it has the entities HomeHub publishes for one. */
export function isHassmicEcho(device: Pick<HardwareDetail, 'model' | 'model_id' | 'manufacturer' | 'entity_list'>): boolean {
  const words = [device.model, device.model_id, device.manufacturer].filter((v): v is string => Boolean(v));
  if (words.some((w) => /hassmic|echo-dot-assist/i.test(w))) return true;
  return device.entity_list.some((e) => /_wake_word_(sensitivity|detections|models)$/.test(e.entity_id));
}

/** "2 restarts, 1 drop in 24 h", or null when nothing happened. */
export function restartCountsText(counts: Record<string, number> | null | undefined): string | null {
  if (!counts) return null;
  const parts = Object.entries(counts)
    .filter(([, n]) => typeof n === 'number' && n > 0)
    .map(([kind, n]) => `${n} ${kind}${n === 1 ? '' : 's'}`);
  return parts.length ? `${parts.join(', ')} in 24 h` : null;
}
