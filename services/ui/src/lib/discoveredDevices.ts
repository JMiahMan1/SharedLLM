import { isAxiosError } from 'axios';
import { apiClient } from '../services/api';

/**
 * Devices > New devices: what the device hub has seen on the LAN that is not
 * set up yet (services/gateway/discovery_routes.py, admins only).
 */

export interface DiscoveryInput {
  key: string;
  label: string;
  type: 'text' | 'password' | 'select';
  help?: string;
  optional?: boolean;
  /** For `select`: the choices, read from the hub's registry (zones, switches...). */
  options?: { value: string; label: string }[];
}

/** A set-up device seen at a new address (the same unique id, a new lease). */
export interface MovedDevice {
  entry_id: string;
  entry_title: string;
  old_host: string | null;
  new_host: string;
}

export interface DiscoveredDevice {
  id: string;
  integration: string;
  label: string;
  name: string | null;
  model: string | null;
  manufacturer: string | null;
  host: string | null;
  mac: string | null;
  source: string | null;
  first_seen: string | null;
  last_seen: string | null;
  known: boolean;
  entry_id: string | null;
  entry_title: string | null;
  ignored: boolean;
  new: boolean;
  adoptable: boolean;
  unsupported: string | null;
  needs: DiscoveryInput[];
  /** What the hub could tell about it that matters before adding it ("Needs its web password"). */
  note?: string | null;
  /** Set when a device that is set up now answers at another address; offer `updateAddress`. */
  moved?: MovedDevice | null;
}

export interface DiscoveredList {
  devices: DiscoveredDevice[];
  last_scan?: { at?: string; skipped?: string } | null;
}

export interface AdoptResult {
  /** `pending`: the device waits for a person (Allow on the TV); ask again with `session` after `poll_ms`. */
  status: 'adopted' | 'needs_input' | 'pending' | 'error' | 'unsupported';
  message?: string;
  error?: string | null;
  needs?: DiscoveryInput[];
  /** A pairing open on the device; sent back as `input.session`. */
  session?: string;
  step?: 'accept_on_tv' | 'accept_on_device' | string;
  poll_ms?: number;
  entry_id?: string;
  title?: string;
  name?: string;
  entities?: string[];
}

export interface AdoptRequest {
  name?: string;
  area_id?: string;
  input?: Record<string, string>;
}

const path = (id: string) => `/api/homehub/discovered/${encodeURIComponent(id)}`;

export async function getDiscovered(): Promise<DiscoveredList> {
  const resp = await apiClient.get('/api/homehub/discovered');
  return resp.data;
}

export async function scanForDevices(): Promise<DiscoveredList & { scan?: { skipped?: string } }> {
  const resp = await apiClient.post('/api/homehub/discovered/scan', {}, { timeout: 90_000 });
  return resp.data;
}

export async function adoptDevice(id: string, body: AdoptRequest): Promise<AdoptResult> {
  const resp = await apiClient.post(`${path(id)}/adopt`, body, { timeout: 240_000 });
  return resp.data;
}

export async function ignoreDevice(id: string, ignored = true): Promise<DiscoveredDevice> {
  const resp = await apiClient.post(`${path(id)}/ignore`, { ignored });
  return resp.data;
}

/** A new Wi-Fi device over Bluetooth: `method: 'ble'`, the `session` while it runs, a network for this device only. */
export interface MatterBleRequest {
  method: 'ble';
  session?: string;
  wifi_ssid?: string;
  wifi_password?: string;
}

export async function commissionMatter(code: string, name?: string, areaId?: string, ble?: MatterBleRequest): Promise<AdoptResult> {
  const resp = await apiClient.post('/api/homehub/matter/commission',
    { code, ...(name ? { name } : {}), ...(areaId ? { area_id: areaId } : {}), ...(ble || {}) },
    { timeout: 240_000 });
  return resp.data;
}

/** The hub's own words for a failed call ("already set up", "did not answer"), else a plain fallback. */
/** Add a device by its address (Integrations > Add by address). Answers like `adoptDevice`. */
export interface ManualFlow {
  domain: string;
  label: string;
  fields: DiscoveryInput[];
  /** local (on the network), service, cloud (an account) or helper. */
  kind?: 'local' | 'service' | 'cloud' | 'helper' | string;
  /** One per hub, and already set up. */
  single?: boolean;
  configured?: boolean;
}

export const FLOW_KINDS: Record<string, string> = {
  local: 'On the network',
  service: 'Servers and services',
  cloud: 'Cloud accounts',
  helper: 'Helpers',
};

/** The flows grouped by kind in the hub's order, leaving out one-per-hub ones already set up. */
export function groupFlows(flows: ManualFlow[]): { kind: string; label: string; flows: ManualFlow[] }[] {
  const out: { kind: string; label: string; flows: ManualFlow[] }[] = [];
  for (const f of flows) {
    if (f.single && f.configured) continue;
    const kind = f.kind || 'local';
    let group = out.find((g) => g.kind === kind);
    if (!group) {
      group = { kind, label: FLOW_KINDS[kind] || kind, flows: [] };
      out.push(group);
    }
    group.flows.push(f);
  }
  return out;
}

export async function updateAddress(findingId: string): Promise<{ status: string; new_host: string; old_host: string | null }> {
  const resp = await apiClient.post(`${path(findingId)}/update-address`, {}, { timeout: 60_000 });
  return resp.data;
}

export async function reloadEntry(entryId: string): Promise<{ entry_id: string; state: string }> {
  const resp = await apiClient.post(`/api/homehub/entries/${encodeURIComponent(entryId)}/reload`);
  return resp.data;
}

export async function setEntryDisabled(entryId: string, disabled: boolean): Promise<HubEntry> {
  const resp = await apiClient.post(`/api/homehub/entries/${encodeURIComponent(entryId)}/disable`, { disabled },
    { timeout: 60_000 });
  return resp.data;
}

export async function syncEntry(entryId: string): Promise<{ status: string; entities: string[]; devices: string[] }> {
  const resp = await apiClient.post(`/api/homehub/entries/${encodeURIComponent(entryId)}/sync`, {}, { timeout: 60_000 });
  return resp.data;
}

export async function getManualFlows(): Promise<ManualFlow[]> {
  const resp = await apiClient.get('/api/homehub/flows');
  return resp.data.flows || [];
}

export async function addByAddress(domain: string, body: AdoptRequest & { host?: string; url?: string }): Promise<AdoptResult> {
  const resp = await apiClient.post(`/api/homehub/flows/${encodeURIComponent(domain)}`, body, { timeout: 240_000 });
  return resp.data;
}

// -- Integrations: what is set up --------------------------------------------------

export interface ReconfigureField {
  key: string;
  label: string;
  type: 'text' | 'password' | 'select';
  /** Current value (never for secrets). */
  value?: string;
  /** For secrets: whether one is stored. */
  set?: boolean;
  /** For `select`: the allowed values. */
  options?: { value: string; label: string }[];
  help?: string;
}

export interface HubDevice {
  id: string;
  name: string;
  original_name: string | null;
  name_by_user: string | null;
  area_id: string | null;
  manufacturer: string | null;
  model: string | null;
  via_device_id: string | null;
  entities: string[];
  /** Settings a change asked for that the hub did not hold afterwards (the gateway's readback note). */
  not_kept?: string[];
  /** Hierarchical sub-categories, e.g. ["lighting", "recessed"]; absent from older hubs. */
  sub_categories?: string[];
  /** Cross-room logical groups (breaker/circuit names shared across rooms). */
  breaker_groups?: string[];
  /** Portable/RV hardware: preserves stable identity across network changes. */
  nomadic?: boolean;
  /** Current connectivity profile for nomadic hardware. */
  connectivity_profile?: string | null;
  /** Allowed connectivity profiles for this nomadic device. */
  connectivity_profiles?: string[];
}

export interface HubEntry {
  entry_id: string;
  domain: string;
  label: string;
  title: string;
  state: string;
  reason: string | null;
  source: string;
  disabled_by: string | null;
  devices: HubDevice[];
  entities: number;
  reconfigure: ReconfigureField[];
  /** Removing it also unpairs it on the device (HomeKit). */
  unpairs: boolean;
  /** Shared by many devices (Matter, Cast): remove devices, not the entry. */
  shared: boolean;
  /** Its driver finds devices of its own after setup; "Sync devices" registers new ones. */
  syncs?: boolean;
  /** When it last answered (ISO), while it is not loaded; null when it works or is disabled. */
  offline_since?: string | null;
  /**
   * What it needs from an admin to work again (the hub stops retrying until then): `password` when the device
   * refused its password (or wants one), `login` for an account's sign-in, `pairing` when the device forgot
   * the hub, `bindkey` for a Bluetooth sensor's key.
   */
  needs?: 'password' | 'login' | 'pairing' | 'bindkey' | null;
  /** Options a change asked for that the entry did not hold afterwards (the gateway's readback note). */
  not_kept?: string[];
  /** The entry's options as the hub holds them, when the answer is an options change. */
  options?: Record<string, unknown>;
}

const NEEDS_TEXT: Record<string, string> = {
  password: 'Needs its web password',
  login: 'Needs its login again',
  pairing: 'Needs pairing again',
  bindkey: 'Needs its encryption key',
};

/** The plain words for what a failing entry needs, or null. */
export function entryNeedsText(entry: { needs?: string | null }): string | null {
  return (entry.needs && NEEDS_TEXT[entry.needs]) || null;
}

/** The fields of an entry that say how to reach its device (address and password), for a device's settings. */
export function connectionFields(entry: HubEntry | null | undefined): ReconfigureField[] {
  if (!entry || entry.shared || entry.devices.length > 1) return [];
  return entry.reconfigure.filter((f) => f.key === 'host' || f.key === 'password');
}

export interface HubArea {
  area_id: string;
  name: string;
}

export interface EntriesList {
  entries: HubEntry[];
  areas: HubArea[];
}

export interface RemoveResult {
  status: 'removed';
  entry_id?: string;
  unpaired?: boolean | null;
  warning?: string;
}

export interface BuilderLink {
  configured: boolean;
  url?: string;
  state?: string;
  reason?: string | null;
  entry_id?: string;
  title?: string;
}

/**
 * Connections that are not working (any state but loaded, and not switched
 * off on purpose), worst first: a failed setup before one still starting.
 * This is how an admin sees at a glance that, say, the music server or a
 * camera hub has dropped.
 */
export function entriesNeedingAttention<T extends { state: string; disabled_by?: string | null; title: string }>(entries: T[]): T[] {
  const rank = (state: string) => (/error|failed/.test(state) ? 0 : state === 'not_loaded' ? 1 : 2);
  return entries
    .filter((e) => e.state !== 'loaded' && !e.disabled_by)
    .sort((a, b) => rank(a.state) - rank(b.state) || a.title.localeCompare(b.title));
}

/** "Not answering for 3 days" from an entry's offline_since; empty when it is not known. */
export function offlineSince(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return '';
  const minutes = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
  if (Number.isNaN(minutes)) return '';
  if (minutes < 2) return 'Not answering since just now';
  const [n, unit] = minutes < 90 ? [minutes, 'minute'] : minutes < 36 * 60 ? [Math.round(minutes / 60), 'hour']
    : [Math.round(minutes / 1440), 'day'];
  return `Not answering for ${n} ${unit}${n === 1 ? '' : 's'}`;
}

export async function getEntries(): Promise<EntriesList> {
  const resp = await apiClient.get('/api/homehub/entries');
  return resp.data;
}

export async function reconfigureEntry(entryId: string, body: { title?: string; data?: Record<string, string> }): Promise<HubEntry> {
  const resp = await apiClient.patch(`/api/homehub/entries/${encodeURIComponent(entryId)}`, body, { timeout: 60_000 });
  return resp.data;
}

export async function removeEntry(entryId: string, force = false): Promise<RemoveResult> {
  const resp = await apiClient.delete(`/api/homehub/entries/${encodeURIComponent(entryId)}`,
    { params: force ? { force: true } : undefined, timeout: 60_000 });
  return resp.data;
}

export async function updateHubDevice(deviceId: string,
  body: { name_by_user?: string | null; area_id?: string | null; labels?: string[]; hidden?: boolean;
    sub_categories?: string[]; breaker_groups?: string[]; nomadic?: boolean;
    connectivity_profiles?: string[]; connectivity_profile?: string | null }): Promise<HubDevice> {
  const resp = await apiClient.patch(`/api/homehub/devices/${encodeURIComponent(deviceId)}`, body);
  return resp.data;
}

export async function removeHubDevice(deviceId: string, force = false): Promise<RemoveResult> {
  const resp = await apiClient.delete(`/api/homehub/devices/${encodeURIComponent(deviceId)}`,
    { params: force ? { force: true } : undefined, timeout: 60_000 });
  return resp.data;
}

export async function getBuilderLink(): Promise<BuilderLink> {
  const resp = await apiClient.get('/api/homehub/esphome-builder');
  return resp.data;
}

/** HTTP status of a failed call (502 from the hub means "could not reach the device"). */
export function failureStatus(err: unknown): number | undefined {
  return isAxiosError(err) ? err.response?.status : undefined;
}

export function failureText(err: unknown): string {
  if (isAxiosError(err)) {
    const data = err.response?.data as { detail?: string; message?: string } | undefined;
    return data?.message || data?.detail || 'That did not work. Try again.';
  }
  return 'That did not work. Try again.';
}
