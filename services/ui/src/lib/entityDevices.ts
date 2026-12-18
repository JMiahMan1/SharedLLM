import type { HubEntity, PickerEntity } from './dashboards';

export interface DeviceEntityInfo {
  entities: string[];
  deviceId: string;
  name?: string;
  friendlyName?: string;
  ownerUsername?: string;
  owner?: string;
}

/**
 * Build a map from entity_id to device info.
 * This aggregates all entities belonging to the same device.
 */
export function getEntitiesWithDeviceGroups(entities: PickerEntity[]): Map<string, DeviceEntityInfo> {
  const result = new Map<string, DeviceEntityInfo>();
  const deviceToEntities = new Map<string, string[]>();

  for (const entity of entities) {
    const deviceId = entity.device_id || entity.entity_id.split('.')[0];
    if (!deviceToEntities.has(deviceId)) {
      deviceToEntities.set(deviceId, []);
    }
    deviceToEntities.get(deviceId)!.push(entity.entity_id);
  }

  for (const [deviceId, entityIds] of deviceToEntities) {
    result.set(deviceId, {
      entities: entityIds,
      deviceId,
      name: entityIdToDeviceKind(deviceId),
    });
  }

  return result;
}

/**
 * Get the DeviceEntry for a given entity (from Home Assistant's device registry).
 * This returns device info including owner information for hub devices.
 */
export interface DeviceEntry {
  id: string;
  entity_id?: string | null;
  device_id?: string;
  name?: string;
  model?: string;
  manufacturer?: string;
  labels?: string[];
  hub_device_id?: string | null;
  kind?: 'voice_satellite' | 'speaker' | 'tv' | string;
  owner_username?: string | null;
  owner_name?: string | null;
  room?: string | null;
  hub_area?: string | null;
  last_seen_at?: string | null;
  archived_at?: string | null;
}

export interface HubDevice {
  device_key: string;
  kind: 'voice_satellite' | 'speaker' | 'tv';
  label: string;
  entity_ids: string[];
  owner_username: string | null;
  owner_name: string | null;
  room: string | null;
  hub_area: string | null;
  manufacturer: string | null;
  model: string | null;
  last_seen_at: string | null;
  archived_at: string | null;
}

export function getEntityDevice(entityId: string): DeviceEntry | null {
  // This function is a placeholder - the actual device lookup happens
  // through the device registry API which has a different structure
  return null;
}

export function entityIdToDeviceKind(deviceId: string): string {
  const parts = deviceId.split('.');
  if (parts.length >= 1) {
    return parts[0];
  }
  return 'unknown';
}

export function getFriendlyName(entityId: string, entities: PickerEntity[]): string | null {
  const entity = entities.find(e => e.entity_id === entityId);
  return entity?.friendly_name || entityId;
}