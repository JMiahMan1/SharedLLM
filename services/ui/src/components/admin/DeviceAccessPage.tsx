import { FC, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Info, RefreshCw, ShieldCheck, Users } from 'lucide-react';
import { api } from '../../services/api';
import { getEntities } from '../../lib/dashboards';
import {
  buildDeviceGroups,
  classifyDevicePeople,
  coveredEntityCount,
  type DeviceAccessSummary,
  type DeviceGroup,
  type DeviceSourceEntity,
} from '../../lib/entityDevices';
import type { UserProfile } from '../../types/api';
import { DeviceAccessSheet } from './DeviceAccessSheet';

/**
 * Device-first access overview.
 *
 * "Full access" on a card is a convenience summary over existing per-entity
 * DeviceAssignment grants: a person has a grant for every entity that belongs
 * to the device. Entity-level exceptions are people with only a subset. The
 * sheet manages the underlying per-entity grants; nothing here adds new
 * roles, defaults, or future-entity inheritance.
 *
 * Entities come from /api/dashboard/entities (lib/dashboards.getEntities),
 * whose runtime payload is HubEntity-shaped and carries `device_id`, which is
 * what groups entities into devices. The PickerEntity return type is a looser
 * historical alias, hence the cast.
 */

/** Household members who can be granted device access (not system/test accounts). */
function grantablePeople(users: UserProfile[]): UserProfile[] {
  return users.filter((u) => !u.is_system_default && !u.is_test_account);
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

export const DeviceAccessPage: FC<{ users: UserProfile[] }> = ({ users }) => {
  const [sheetDeviceId, setSheetDeviceId] = useState<string | null>(null);

  const assignmentsQuery = useQuery({ queryKey: ['device-access'], queryFn: () => api.getDevices() });
  const entitiesQuery = useQuery({ queryKey: ['device-access-entities'], queryFn: () => getEntities() });
  // Same key HubDevicesPanel uses: shared cache, no duplicate request.
  const hubDevicesQuery = useQuery({ queryKey: ['hub-devices'], queryFn: () => api.getHubDevices() });

  const assignments = assignmentsQuery.data ?? [];
  const entities = (entitiesQuery.data ?? []) as unknown as DeviceSourceEntity[];
  const hubDevices = hubDevicesQuery.data ?? [];

  const devices = useMemo<DeviceGroup[]>(() => {
    const groups = [...buildDeviceGroups(entities).values()];
    const knownEntityIds = new Set(groups.flatMap((group) => group.entityIds));
    const knownDeviceKeys = new Set(groups.map((group) => group.deviceId));
    // Grants whose target entity the hub no longer reports still need a card
    // so existing access stays visible and removable.
    for (const assignment of assignments) {
      if (assignment.revoked) continue;
      if (knownEntityIds.has(assignment.device_id) || knownDeviceKeys.has(assignment.device_id)) continue;
      knownEntityIds.add(assignment.device_id);
      groups.push({ deviceId: assignment.device_id, entityIds: [assignment.device_id], name: null });
    }
    return groups;
  }, [entities, assignments]);

  const summaries = useMemo(() => {
    const map = new Map<string, DeviceAccessSummary>();
    for (const group of devices) {
      map.set(group.deviceId, classifyDevicePeople(assignments, group.entityIds));
    }
    return map;
  }, [devices, assignments]);

  const sheetDevice = sheetDeviceId ? devices.find((group) => group.deviceId === sheetDeviceId) ?? null : null;

  if (assignmentsQuery.isPending || entitiesQuery.isPending) {
    return (
      <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-6 text-sm text-slate-300" data-testid="device-access-page">
        Loading device access...
      </div>
    );
  }

  return (
    <div className="space-y-4" data-testid="device-access-page">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-base font-semibold text-slate-100">
            <Users className="h-5 w-5 text-sky-300" aria-hidden="true" />
            Device access
          </h3>
          <p className="mt-1 text-sm text-slate-400">
            Who can use each device. Full access grants every entity of the device; entity-level exceptions limit
            someone to specific entities.
          </p>
        </div>
        <button
          type="button"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-600 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          onClick={() => {
            void assignmentsQuery.refetch();
            void entitiesQuery.refetch();
          }}
          aria-label="Refresh device access"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Refresh
        </button>
      </div>

      <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4 text-xs text-slate-400">
        <p className="flex items-start gap-2">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
          <span>
            <strong className="font-semibold text-slate-200">Device access vs. Hub owner</strong> — hub device owners
            (voice satellites, speakers, TVs) are configured on the Hub devices panel and only control voice identity,
            fallback answers, and the device's room. Entity access below controls who can use the device's entities.
          </span>
        </p>
        <p className="mt-2 flex items-start gap-2">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" aria-hidden="true" />
          <span>
            <strong className="font-semibold text-slate-200">Entity Protection takes precedence</strong> — an entity
            lock (shield) blocks use even for people granted access here; unlocking requires the Entity protection
            panel below.
          </span>
        </p>
      </div>

      {devices.length === 0 ? (
        <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-6 text-sm text-slate-400">
          No devices with entity assignments found.
        </div>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="device-access-list">
          {devices.map((group) => {
            const summary = summaries.get(group.deviceId);
            const display = group.name || group.deviceId;
            const summaryText = deviceSummaryText(summary ?? { fullUsers: [], customUsers: [] }, group.entityIds.length);
            return (
              <li
                key={group.deviceId}
                className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4"
                data-testid={`device-access-card-${group.deviceId}`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-100" data-testid={`device-name-${group.deviceId}`}>
                      {display}
                    </p>
                    <p className="mt-0.5 truncate font-mono text-xs text-slate-500" data-testid={`device-id-${group.deviceId}`}>
                      {group.deviceId}
                    </p>
                  </div>
                  <span className="shrink-0 rounded-full bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                    Entities: {group.entityIds.length}
                  </span>
                </div>
                <p className="mt-3 text-sm text-slate-300" data-testid={`device-access-summary-${group.deviceId}`}>
                  {summaryText}
                </p>
                <button
                  type="button"
                  className="mt-3 inline-flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-600/10 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-600/20"
                  onClick={() => setSheetDeviceId(group.deviceId)}
                  data-testid={`open-access-sheet-${group.deviceId}`}
                  aria-label={`Manage access for ${display}`}
                >
                  Access
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {sheetDevice && (
        <DeviceAccessSheet
          deviceId={sheetDevice.deviceId}
          deviceName={sheetDevice.name || sheetDevice.deviceId}
          deviceEntities={sheetDevice.entityIds}
          entities={entities}
          assignments={assignments.filter((a) => sheetDevice.entityIds.includes(a.device_id))}
          users={grantablePeople(users)}
          hubDevices={hubDevices}
          onClose={() => setSheetDeviceId(null)}
        />
      )}
    </div>
  );
};

export default DeviceAccessPage;
