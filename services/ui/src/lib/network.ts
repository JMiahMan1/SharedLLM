/**
 * Admin > Network: what the control plane's router monitor reports
 * (services/control_plane/router_monitor.py, docs/NETWORK.md).
 */

export interface NetworkClient {
  mac: string;
  name: string;
  ip: string | null;
  signal: number | null;
  rx_mbps: number;
  tx_mbps: number;
  /** Share of the channel's time this device used since the last check. */
  airtime_pct: number | null;
  connected_s: number | null;
}

export interface NetworkRadio {
  device: string;
  ssid: string | null;
  band: string;
  channel: number | null;
  busy_pct: number | null;
  clients: NetworkClient[];
}

export interface NetworkEvent {
  time: number;
  title: string;
  body: string;
  tag: string;
}

export interface NetworkStatus {
  configured: boolean;
  connected?: boolean;
  error?: string | null;
  checked_at?: number;
  internet?: boolean;
  router?: { model?: string; hostname?: string; version?: string; uptime?: number; memory_free_pct?: number | null; load1?: number };
  wan?: { up: boolean; uptime: number };
  radios?: NetworkRadio[];
  pools?: { network: string; size: number; used: number }[];
  conntrack?: { count?: number; max?: number };
  events?: NetworkEvent[];
}

export interface RouterLogLine {
  id: number;
  time: number;
  level: string;
  msg: string;
}

export interface NetworkUsageRow {
  mac: string;
  name: string;
  ip: string | null;
  /** The local network the device's address is on (lan, devices, kids...). */
  network: string | null;
  down: number;
  up: number;
  bytes: number;
}

export interface NetworkUsage {
  hours: number;
  /** "nlbw": every device, wired too; "wifi": Wi-Fi devices only. */
  source: 'nlbw' | 'wifi';
  devices: NetworkUsageRow[];
  networks: { name: string; down: number; up: number }[];
  /** Household traffic per hour (up to two days) or per day. */
  series: { t: string; down: number; up: number }[];
  bucket: 'hour' | 'day';
}

export interface InternetOutage {
  start: number;
  /** null while it is still going on. */
  end: number | null;
  minutes: number;
}

/** Kinds the device registry accepts (services/control_plane/network_devices.py). */
export const NETWORK_DEVICE_KINDS = [
  'phone', 'tablet', 'laptop', 'desktop', 'tv', 'streaming', 'speaker',
  'smart_home', 'camera', 'printer', 'console', 'network', 'wearable',
  'other', 'unknown',
] as const;
export type NetworkDeviceKind = (typeof NETWORK_DEVICE_KINDS)[number];

/** One row of the device registry, joined with the monitor's live IP/online state. */
export interface NetworkDevice {
  mac: string;
  alias: string | null;
  kind: NetworkDeviceKind | null;
  make: string | null;
  model: string | null;
  os: string | null;
  owner: string | null;
  notes: string | null;
  first_seen: number | null;
  last_seen: number | null;
  private_mac: boolean;
  /** manual, oui, user_agent, dns or hostname. */
  kind_source: string | null;
  make_source: string | null;
  model_source: string | null;
  os_source: string | null;
  ip: string | null;
  online: boolean;
  band: string | null;
}

/** One safety-guard violation on a proposed OpenWrt config (services/gateway/openwrt_config.py). */
export interface OpenWrtGuardViolation {
  rule: string;
  message: string;
  path: string;
}

/** The dry-run result for a proposed OpenWrt network config: what would change, and what must not happen. */
export interface OpenWrtPreviewResult {
  router: string;
  /** Unified diff text, file by file, of current -> proposed. */
  diff: string;
  /** False when any guard violation was raised; the change is refused. */
  ok: boolean;
  violations: OpenWrtGuardViolation[];
}

/** Only the hand-set fields the registry will accept; '' clears one back to detection. */
export interface NetworkDeviceFields {
  alias?: string | null;
  kind?: NetworkDeviceKind | '' | null;
  make?: string | null;
  model?: string | null;
  os?: string | null;
  owner?: string | null;
  notes?: string | null;
}

/** "3 days", "5 hrs", "12 min" for an uptime in seconds. */
export function formatUptime(seconds: number | undefined): string {
  if (!seconds || seconds < 0) return '';
  const mins = Math.floor(seconds / 60);
  if (mins < 60) return `${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 48) return `${hours} hr${hours === 1 ? '' : 's'}`;
  return `${Math.floor(hours / 24)} days`;
}

/** How a radio's channel load reads: calm, busy or congested. */
export function busyLevel(pct: number | null | undefined): 'calm' | 'busy' | 'congested' | 'unknown' {
  if (pct == null) return 'unknown';
  if (pct >= 80) return 'congested';
  if (pct >= 60) return 'busy';
  return 'calm';
}

/** A Wi-Fi signal in dBm as words people know. */
export function signalLabel(dbm: number | null | undefined): string {
  if (dbm == null) return '';
  if (dbm >= -55) return 'Excellent';
  if (dbm >= -67) return 'Good';
  if (dbm >= -75) return 'Fair';
  return 'Weak';
}
