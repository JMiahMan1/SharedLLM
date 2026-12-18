import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Shield, Lock, RefreshCw, Users, UserRound } from 'lucide-react';
import { api } from '../../services/api';
import { DeviceAccessSheet } from './DeviceAccessSheet';
import type { DeviceAssignment, UserProfile } from '../../types/api';

interface DeviceAssignmentWithEntities extends DeviceAssignment {
  entities: string[];
  entityCount: number;
  customEntities?: string[];
  fullAccessUsers?: string[];
  customAccessList?: Array<{ username: string; entityCount: number; totalEntities: number }>;
}

export interface DeviceToEntityMap extends Map<string, { entities: string[]; name?: string; friendlyName?: string; entityIds?: string[] }> {}

export function DeviceAccessPage({ users }: { users: UserProfile[] }) {
  const [sheetDeviceId, setSheetDeviceId] = useState<string | null>(null);

  // Fetch all device assignments
  const { data: assignments = [], isPending, refetch } = useQuery<DeviceAssignment[]>({
    queryKey: ['device-access'],
    queryFn: () => api.getDevices(),
  });

  // Fetch all entities to understand device->entity mapping
  const { data: entities = [] } = useQuery({
    queryKey: ['entities-for-device-access'],
    queryFn: () => api.getEntities(),
    staleTime: 60_000,
  });

  // Fetch entity protections to know which entities are locked
  const { data: protections = [] } = useQuery({
    queryKey: ['entity-protection-for-device-access'],
    queryFn: () => api.getEntityProtections(),
    enabled: !!entities.length,
  });

  // Build the device to entities mapping
  const deviceToEntities = useMemo(() => {
    const map = new Map<string, { entities: string[]; name?: string; friendlyName?: string }>();
    
    for (const entity of entities) {
      const deviceId = entity.device_id || entity.entity_id.split('.')[0];
      if (!map.has(deviceId)) {
        map.set(deviceId, {
          entities: [],
          name: entityIdToDeviceKind(deviceId),
          friendlyName: entity.friendly_name,
        });
      }
      const entry = map.get(deviceId)!;
      if (!entry.entities.includes(entity.entity_id)) {
        entry.entities.push(entity.entity_id);
      }
    }
    
    return map;
  }, [entities]);

  // Build a map of assignments by device_id for efficient lookup
  const assignmentsByDevice = useMemo(() => {
    const map = new Map<string, DeviceAssignment[]>();
    for (const a of assignments) {
      if (!map.has(a.device_id)) {
        map.set(a.device_id, []);
      }
      map.get(a.device_id)!.push(a);
    }
    return map;
  }, [assignments]);

  // Get protected entity usernames
  const protectedByUser = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const p of protections) {
      for (const username of p.permitted_usernames) {
        if (!map.has(username)) {
          map.set(username, new Set());
        }
        map.get(username)!.add(p.entity_id);
      }
    }
    return map;
  }, [protections]);

  // Build enriched device data
  const devices = useMemo(() => {
    const result: DeviceAssignmentWithEntities[] = [];
    const seenDevices = new Set<string>();

    // Get all devices from entity mapping
    const allDeviceIds = new Set<string>();
    for (const [, info] of deviceToEntities) {
      if (info.entities.length > 0) {
        const primaryEntityId = info.entities[0];
        if (primaryEntityId) {
          const match = primaryEntityId.match(/^media_player\.(.+)$/);
          if (match) {
            allDeviceIds.add(match[1]);
          } else {
            allDeviceIds.add(primaryEntityId.split('.')[0]);
          }
        }
      }
    }
    
    // Also add devices that have assignments but no entities
    for (const assignment of assignments) {
      if (!seenDevices.has(assignment.device_id)) {
        allDeviceIds.add(assignment.device_id);
      }
    }

    for (const deviceId of allDeviceIds) {
      if (seenDevices.has(deviceId)) continue;
      seenDevices.add(deviceId);

      const deviceAssignments = assignmentsByDevice.get(deviceId) || [];
      const deviceEntities = deviceToEntities.get(deviceId)?.entities ?? [deviceId];

      // Calculate which users need custom access (partial entities)
      const customAccessUsers = new Map<string, Set<string>>();
      for (const a of deviceAssignments) {
        const userProtections = protectedByUser.get(a.username);
        if (!userProtections) continue;

        // Check if this user has partial access to this device's entities
        const userDeviceEntities = new Set<string>();
        for (const entityId of deviceEntities) {
          if (userProtections.has(entityId)) {
            userDeviceEntities.add(entityId);
          }
        }

        // If they have some but not all entities, they have custom access
        if (userDeviceEntities.size > 0 && userDeviceEntities.size < deviceEntities.length) {
          customAccessUsers.set(a.username, userDeviceEntities);
        }
      }

      // Separate full access from custom access
      const fullAccessUsers: string[] = [];
      const customAccessList: Array<{ username: string; entityCount: number; totalEntities: number }> = [];

      for (const a of deviceAssignments) {
        if (customAccessUsers.has(a.username)) {
          const entities = customAccessUsers.get(a.username)!;
          customAccessList.push({
            username: a.username,
            entityCount: entities.size,
            totalEntities: deviceEntities.length,
          });
        } else {
          fullAccessUsers.push(a.username);
        }
      }

      const deviceInfo = deviceToEntities.get(deviceId);
      result.push({
        id: 0,
        device_id: deviceId,
        user_id: 0,
        username: '',
        revoked: false,
        entities: deviceEntities,
        entityCount: deviceEntities.length,
        fullAccessUsers,
        customAccessList,
      } as DeviceAssignmentWithEntities);
    }

    return result;
  }, [assignments, deviceToEntities, assignmentsByDevice, protectedByUser, users]);

  const handleOpenSheet = (deviceId: string) => {
    setSheetDeviceId(deviceId);
  };

  const handleCloseSheet = () => {
    setSheetDeviceId(null);
  };

  const handleRefresh = () => {
    refetch();
  };

  return (
    <section className="glass-panel min-w-0 overflow-hidden p-4 sm:p-6" data-testid="device-access-page">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-3 text-xl font-bold text-white">
            <Shield size={20} className="text-emerald-300" />
            Device Access
          </h3>
          <p className="mt-1 text-sm text-slate-400">
            Control who can use each device. Full device access grants all entities; entity-level control is for special cases.
          </p>
        </div>
        <button
          type="button"
          onClick={handleRefresh}
          disabled={isPending}
          className="glass-button flex min-h-11 shrink-0 items-center gap-2 px-3 text-[10px] font-black uppercase tracking-widest disabled:opacity-50"
        >
          <RefreshCw size={14} className={isPending ? 'animate-spin' : ''} />
          Refresh
        </button>
      </div>

      <p className="mb-4 rounded-lg border border-white/5 bg-black/20 p-3 text-[11px] leading-relaxed text-slate-400">
        <div className="flex items-start gap-2">
          <UserRound size={14} className="mt-0.5 shrink-0 text-slate-300" />
          <div>
            <strong className="text-slate-200">Device access vs. Hub owner</strong>
            <p className="mt-0.5">
              Hub devices (voice satellites, speakers, TVs) have a separate "Owner" field that controls voice identity and room assignment.
              The Device Access section below controls which users can operate the device's entities (e.g., media_player).
            </p>
          </div>
        </div>
      </p>

      <p className="mb-4 rounded-lg border border-white/5 bg-black/20 p-3 text-[11px] leading-relaxed text-slate-400">
        <div className="flex items-start gap-2">
          <Lock size={14} className="mt-0.5 shrink-0 text-slate-300" />
          <div>
            <strong className="text-slate-200">Entity Protection takes precedence</strong>
            <p className="mt-0.5">
              Protected entities are hidden from users who don't have a permit, regardless of device assignment.
              See Entity Protection tab for details.
            </p>
          </div>
        </div>
      </p>

      {isPending && <p className="text-xs text-slate-400">Loading device access...</p>}

      {!isPending && devices.length === 0 && (
        <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
          No devices with entity assignments found.
        </p>
      )}

      <div className="mt-4 grid gap-4" data-testid="device-access-list">
        {devices.map((device) => {
          const deviceInfo = deviceToEntities.get(device.device_id);
          const deviceName = deviceInfo?.name || device.device_id;
          const displayName = deviceInfo?.friendlyName;
          const entityCount = device.entities.length;
          const fullAccessCount = device.fullAccessUsers?.length || 0;
          const customAccessCount = device.customAccessList?.length || 0;
          
          // Determine summary text
          let summaryText: string;
          if (fullAccessCount > 0 && customAccessCount === 0) {
            summaryText = `Full access: ${fullAccessCount} user${fullAccessCount > 1 ? 's' : ''}`;
          } else if (customAccessCount > 0) {
            const total = fullAccessCount + customAccessCount;
            summaryText = `Custom: ${customAccessCount} of ${total} users`;
          } else {
            summaryText = 'None';
          }

          return (
            <div
              key={device.device_id}
              className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3"
              data-testid={`device-access-card-${device.device_id}`}
            >
              <div className="min-w-0 flex-1">
                <p className="font-semibold text-white text-sm" data-testid={`device-name-${device.device_id}`}>
                  {displayName || deviceName}
                </p>
                {displayName && displayName !== deviceName && (
                  <p className="text-xs text-slate-400">{displayName}</p>
                )}
                <p className="mt-1 text-xs text-slate-400">
                  Entities: {entityCount} • {summaryText}
                </p>
                <p className="mt-1 text-xs text-slate-400 font-mono" data-testid={`device-id-${device.device_id}`}>
                  {device.device_id}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleOpenSheet(device.device_id)}
                  className="glass-button px-3 py-2 text-[10px] font-black uppercase tracking-widest"
                  data-testid={`open-access-sheet-${device.device_id}`}
                >
                  <Users size={14} className="mr-1" />
                  Manage Access
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* Device Access Sheet */}
      {sheetDeviceId && (
        <DeviceAccessSheet
          deviceId={sheetDeviceId}
          onClose={handleCloseSheet}
          assignments={assignmentsByDevice.get(sheetDeviceId) || []}
          users={users}
          allEntities={entities}
          entityToDeviceMap={deviceToEntities}
        />
      )}
    </section>
  );
}

function entityIdToDeviceKind(deviceId: string): string {
  const parts = deviceId.split('.');
  if (parts.length >= 1) {
    return parts[0];
  }
  return 'unknown';
}