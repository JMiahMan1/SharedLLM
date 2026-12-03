import { apiClient } from '../services/api';

/**
 * Camera state sensors (admins): a camera tells whether a door or gate is open
 * by comparing its picture with labelled reference pictures
 * (services/homehub/camera_state_sensor.py). Everything stays on the box.
 */

export interface Region { x: number; y: number; width: number; height: number }

export type OpenClosed = 'open' | 'closed';

export interface StateSensorReference {
  id: string;
  label: OpenClosed;
  created: string;
  description: string;
  thumbnail: string | null;
}

export interface StateSensorCurrent {
  state: OpenClosed | 'unknown';
  confidence: number | null;
  matched_reference: string | null;
  last_snapshot_time: string | null;
  reason: string | null;
  state_text: string;
}

export interface StateSensor {
  id: string;
  name: string;
  entity_id: string | null;
  camera_entity_id: string;
  camera_name: string;
  region: Region;
  twin_sensor_entity_id: string | null;
  poll_interval: number;
  debounce_checks: number;
  device_class: 'door' | 'garage_door' | 'opening' | 'window';
  enabled: boolean;
  references: StateSensorReference[];
  current: StateSensorCurrent | null;
}

export interface StateSensorDraft {
  name: string;
  camera_entity_id: string;
  region: Region;
  twin_sensor_entity_id: string | null;
  poll_interval: number;
  debounce_checks: number;
  device_class: StateSensor['device_class'];
  enabled: boolean;
}

export interface StateSensorSettings {
  configured: boolean;
  enabled: boolean;
  state: string | null;
  reason: string | null;
  cameras: { entity_id: string; name: string }[];
  twins: { entity_id: string; name: string }[];
  defaults: {
    region: Region;
    poll_interval: number;
    debounce_checks: number;
    device_class: StateSensor['device_class'];
    twin_sensor_entity_id: string | null;
  };
  limits: {
    poll_interval: [number, number];
    debounce_checks: [number, number];
    device_classes: StateSensor['device_class'][];
  };
  sensors: StateSensor[];
  created_id?: string;
}

export interface DetectionPreview {
  sensor_id: string;
  state: OpenClosed | 'unknown';
  confidence: number;
  matched_reference: OpenClosed | null;
  reason: string | null;
  brightness: number;
  scores: Record<string, number>;
  published_state: string | null;
}

const BASE = '/api/admin/cameras/state-sensors';
export const STATE_SENSORS_KEY = ['camera-state-sensors'];

export async function getStateSensorSettings(): Promise<StateSensorSettings> {
  return (await apiClient.get<StateSensorSettings>(BASE)).data;
}

export async function addStateSensor(draft: StateSensorDraft): Promise<StateSensorSettings> {
  return (await apiClient.post<StateSensorSettings>(BASE, draft, { timeout: 30_000 })).data;
}

export async function changeStateSensor(sensorId: string, draft: StateSensorDraft): Promise<StateSensorSettings> {
  return (await apiClient.put<StateSensorSettings>(`${BASE}/${encodeURIComponent(sensorId)}`, draft,
    { timeout: 30_000 })).data;
}

export async function deleteStateSensor(sensorId: string): Promise<StateSensorSettings> {
  return (await apiClient.delete<StateSensorSettings>(`${BASE}/${encodeURIComponent(sensorId)}`)).data;
}

export async function captureStateReference(
  sensorId: string, label: OpenClosed, description = '',
): Promise<StateSensorSettings> {
  return (await apiClient.post<StateSensorSettings>(`${BASE}/${encodeURIComponent(sensorId)}/references`,
    { label, description }, { timeout: 30_000 })).data;
}

export async function deleteStateReference(sensorId: string, referenceId: string): Promise<StateSensorSettings> {
  return (await apiClient.delete<StateSensorSettings>(
    `${BASE}/${encodeURIComponent(sensorId)}/references/${encodeURIComponent(referenceId)}`)).data;
}

export async function detectStateSensor(sensorId: string): Promise<DetectionPreview> {
  return (await apiClient.post<DetectionPreview>(`${BASE}/${encodeURIComponent(sensorId)}/detect`,
    undefined, { timeout: 30_000 })).data;
}

const clamp = (value: number, low: number, high: number): number => Math.min(high, Math.max(low, value));

/** A region kept inside the picture with a usable size. */
export function clampRegion(region: Region): Region {
  const width = clamp(Number.isFinite(region.width) ? region.width : 0.1, 0.02, 1);
  const height = clamp(Number.isFinite(region.height) ? region.height : 0.1, 0.02, 1);
  return {
    x: round(clamp(Number.isFinite(region.x) ? region.x : 0, 0, 1 - width)),
    y: round(clamp(Number.isFinite(region.y) ? region.y : 0, 0, 1 - height)),
    width: round(width),
    height: round(height),
  };
}

/** The region a drag from one point to another draws. */
export function regionFromPoints(ax: number, ay: number, bx: number, by: number): Region {
  return clampRegion({
    x: Math.min(ax, bx), y: Math.min(ay, by),
    width: Math.abs(bx - ax), height: Math.abs(by - ay),
  });
}

function round(value: number): number {
  return Math.round(value * 1000) / 1000;
}

export function draftOf(sensor: StateSensor | null, defaults: StateSensorSettings['defaults'],
  camera?: string): StateSensorDraft {
  if (sensor) {
    return {
      name: sensor.name, camera_entity_id: sensor.camera_entity_id, region: { ...sensor.region },
      twin_sensor_entity_id: sensor.twin_sensor_entity_id, poll_interval: sensor.poll_interval,
      debounce_checks: sensor.debounce_checks, device_class: sensor.device_class, enabled: sensor.enabled,
    };
  }
  return {
    name: '', camera_entity_id: camera ?? '', region: { ...defaults.region },
    twin_sensor_entity_id: defaults.twin_sensor_entity_id, poll_interval: defaults.poll_interval,
    debounce_checks: defaults.debounce_checks, device_class: defaults.device_class, enabled: true,
  };
}

/** What is wrong with a draft, or null when it can be saved. */
export function draftProblem(draft: StateSensorDraft, limits?: StateSensorSettings['limits']): string | null {
  if (!draft.name.trim()) return 'Give the sensor a name.';
  if (!draft.camera_entity_id) return 'Choose the camera that can see the door.';
  if (draft.region.width < 0.02 || draft.region.height < 0.02) return 'Draw a larger region around the door.';
  const poll = limits?.poll_interval ?? [5, 3600];
  if (!Number.isFinite(draft.poll_interval) || draft.poll_interval < poll[0] || draft.poll_interval > poll[1]) {
    return `Check it every ${poll[0]} to ${poll[1]} seconds.`;
  }
  const checks = limits?.debounce_checks ?? [1, 10];
  if (!Number.isInteger(draft.debounce_checks) || draft.debounce_checks < checks[0] || draft.debounce_checks > checks[1]) {
    return `The debounce must be ${checks[0]} to ${checks[1]} checks.`;
  }
  return null;
}

/** "Open (92%)", "Unknown: too dark". */
export function detectionText(preview: {
  state: OpenClosed | 'unknown'; confidence: number | null; reason: string | null;
}): string {
  if (preview.state === 'unknown') return preview.reason ? `Unknown: ${preview.reason}` : 'Unknown';
  const label = preview.state === 'open' ? 'Open' : 'Closed';
  return `${label} (${Math.round((preview.confidence ?? 0) * 100)}%)`;
}

/** One line on a configured sensor. */
export function sensorText(sensor: StateSensor): string {
  const current = sensor.current;
  if (!current) return sensor.enabled ? 'Waiting for its first picture.' : 'Turned off.';
  if (!sensor.enabled) return 'Turned off.';
  const refs = `${sensor.references.length} reference${sensor.references.length === 1 ? '' : 's'}`;
  return `${detectionText(current)}. ${refs}.`;
}
