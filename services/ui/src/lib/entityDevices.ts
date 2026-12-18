import type { DeviceAssignment } from '../types/api';

/**
 * Minimal entity shape needed to group entities by physical device.
 * Runtime payloads from /api/dashboard/entities are HubEntity-shaped
 * (lib/dashboards.ts), which satisfies this.
 */
export interface DeviceSourceEntity {
  entity_id: string;
  domain?: string;
  name?: string;
  device_id?: string | null;
  /** Hub area the entity belongs to; resolved to a name via the rooms map. */
  area_id?: string | null;
}

export interface DeviceGroup {
  /** Device registry key, or the entity_id itself for standalone entities. */
  deviceId: string;
  entityIds: string[];
  /** Display name of the group (first entity's name) or null to fall back to deviceId. */
  name: string | null;
}

/**
 * Group entities by their physical device. Entities with a device_id join that
 * device's group; entities without one stand alone (their own group keyed by
 * entity_id) so they are still manageable on the page.
 */
export function buildDeviceGroups(entities: DeviceSourceEntity[]): Map<string, DeviceGroup> {
  const groups = new Map<string, DeviceGroup>();
  for (const entity of entities) {
    // Entities without a device_id stand alone, keyed by their own entity_id.
    const deviceId = entity.device_id || entity.entity_id;
    const group = groups.get(deviceId);
    if (group) {
      group.entityIds.push(entity.entity_id);
    } else {
      groups.set(deviceId, {
        deviceId,
        entityIds: [entity.entity_id],
        name: entity.name || null,
      });
    }
  }
  return groups;
}

/** One person's grants on a single device: which of its entities they hold. */
export interface DevicePersonAccess {
  username: string;
  granted: string[];
}

export interface DeviceAccessSummary {
  /** People with a grant for EVERY entity of the device. */
  fullUsers: string[];
  /** People with a partial (subset) set of grants on the device. */
  customUsers: DevicePersonAccess[];
}

/**
 * Classify per-entity DeviceAssignment grants for one device's entities into
 * full vs custom (partial) access. Revoked grants are ignored, and grants for
 * entities outside the device are not counted.
 */
export function classifyDevicePeople(
  assignments: Pick<DeviceAssignment, 'device_id' | 'username' | 'revoked'>[],
  deviceEntityIds: string[],
): DeviceAccessSummary {
  const deviceSet = new Set(deviceEntityIds);
  const byUser = new Map<string, Set<string>>();
  for (const assignment of assignments) {
    if (assignment.revoked) continue;
    if (!deviceSet.has(assignment.device_id)) continue;
    let grants = byUser.get(assignment.username);
    if (!grants) {
      grants = new Set();
      byUser.set(assignment.username, grants);
    }
    grants.add(assignment.device_id);
  }

  const fullUsers: string[] = [];
  const customUsers: DevicePersonAccess[] = [];
  for (const [username, grants] of byUser) {
    const isFull = deviceEntityIds.length > 0 && deviceEntityIds.every((id) => grants.has(id));
    if (isFull) {
      fullUsers.push(username);
    } else {
      customUsers.push({ username, granted: [...grants] });
    }
  }
  fullUsers.sort();
  customUsers.sort((a, b) => a.username.localeCompare(b.username));
  return { fullUsers, customUsers };
}

/** How many of the device's entities are covered by at least one custom grant. */
export function coveredEntityCount(customUsers: DevicePersonAccess[]): number {
  const covered = new Set<string>();
  for (const person of customUsers) {
    for (const entityId of person.granted) covered.add(entityId);
  }
  return covered.size;
}

function countWord(n: number): string {
  return n === 1 ? '1 person' : `${n} people`;
}

/** Card summary per spec: "Full access: N people; Custom: N people / M of K entities" or "None". */
export function deviceSummaryText(summary: DeviceAccessSummary, entityCount: number): string {
  const parts: string[] = [];
  if (summary.fullUsers.length > 0) parts.push(`Full access: ${countWord(summary.fullUsers.length)}`);
  if (summary.customUsers.length > 0) {
    parts.push(
      `Custom: ${countWord(summary.customUsers.length)} / ${coveredEntityCount(summary.customUsers)} of ${entityCount} entities`,
    );
  }
  return parts.length > 0 ? parts.join('; ') : 'None';
}

/** Friendly display name for an entity, falling back to its id. */
export function getFriendlyName(
  entityId: string,
  entities: { entity_id: string; name?: string }[],
): string {
  const entity = entities.find((e) => e.entity_id === entityId);
  return entity?.name || entityId;
}

/**
 * Whether an entity matches a search needle by entity_id, friendly name, or
 * area name (area_id resolved through the rooms map).
 */
export function entityMatchesSearch(
  entityId: string,
  entities: DeviceSourceEntity[],
  areaNames: Record<string, string>,
  needle: string,
): boolean {
  const term = needle.trim().toLowerCase();
  if (!term) return true;
  if (entityId.toLowerCase().includes(term)) return true;
  const entity = entities.find((e) => e.entity_id === entityId);
  if ((entity?.name || '').toLowerCase().includes(term)) return true;
  const areaName = entity?.area_id ? areaNames[entity.area_id] : undefined;
  return !!areaName && areaName.toLowerCase().includes(term);
}
