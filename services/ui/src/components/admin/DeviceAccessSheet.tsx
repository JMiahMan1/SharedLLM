import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Share2, UserRound, Trash2, Users, HelpCircle, Lock } from 'lucide-react';
import { api } from '../../services/api';
import type { DeviceAssignment, UserProfile } from '../../types/api';
import Modal from '../ui/Modal';
import HelpTooltip from '../ui/HelpTooltip';
import { confirmDialog } from '../ui/confirmDialog';
import toast from 'react-hot-toast';
import EntityMultiSelect from '../ui/EntityMultiSelect';

interface DeviceAccessSheetProps {
  deviceId: string;
  onClose: () => void;
  assignments: DeviceAssignment[];
  users: UserProfile[];
  allEntities: Array<{ entity_id: string; friendly_name?: string; domain?: string; area_id?: string; state?: string; device_id?: string | null }>;
  entityToDeviceMap: Map<string, { entities: string[]; name?: string; friendlyName?: string }>;
}

interface EntityInfo {
  entity_id: string;
  friendly_name?: string;
  domain: string;
}

export function DeviceAccessSheet({
  deviceId,
  onClose,
  assignments,
  users,
  allEntities,
  entityToDeviceMap,
}: DeviceAccessSheetProps) {
  const queryClient = useQueryClient();
  const [showEntityPicker, setShowEntityPicker] = useState(false);
  const [pickerTargetUser, setPickerTargetUser] = useState<string | null>(null);
  const [pickerMode, setPickerMode] = useState<'grant' | 'restrict' | null>(null);
  const [customEntityAccess, setCustomEntityAccess] = useState<Map<string, Set<string>>>(new Map());

  // Get device info
  const deviceInfo = useMemo(() => {
    return entityToDeviceMap.get(deviceId);
  }, [deviceId, entityToDeviceMap]);

  const deviceEntities = useMemo(() => {
    if (deviceInfo?.entities) {
      return deviceInfo.entities;
    }
    return [deviceId];
  }, [deviceInfo]);

  // Check if this is a hub device (voice satellite, speaker, TV)
  const isHubDevice = ['voice_satellite', 'speaker', 'tv'].includes(
    entityToDeviceMap.get(deviceId)?.name || ''
  );

  // Get hub device assignment if any (for voice satellites)
  const hubAssignment = useMemo(() => {
    if (isHubDevice) {
      // Find hub device assignment if any
      return assignments.find(a => a.username !== 'default');
    }
    return undefined;
  }, [isHubDevice, assignments]);

  // Users eligible for device assignment (excluding admin and default user)
  const eligibleUsers = useMemo(() => {
    return users.filter(u => !u.is_admin && !u.has_password === false);
  }, [users]);

  // Current assignments by username
  const assignmentsByUsername = useMemo(() => {
    const map = new Map<string, DeviceAssignment>();
    for (const a of assignments) {
      map.set(a.username, a);
    }
    return map;
  }, [assignments]);

  // Get user display name
  const getUserDisplayName = (username: string) => {
    const user = users.find(u => u.username === username);
    return user?.full_name || user?.display_name || username;
  };

  // Mutation for assigning device
  const assignMutation = useMutation({
    mutationFn: (username: string) => api.updateDeviceAssignment({ username, device_id: deviceId }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['device-access'] });
      toast.success(`Added ${username} to ${deviceId}`);
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to assign device'),
  });

  // Mutation for removing device assignment
  const removeMutation = useMutation({
    mutationFn: ({ username }: { username: string }) => api.deleteDeviceAssignment(deviceId, username),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['device-access'] });
      toast.success(`Removed device access for ${username}`);
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to remove device'),
  });

  const handleRemoveUser = (username: string) => {
    removeMutation.mutate({ username });
  };

  const openEntityPicker = (username: string) => {
    setPickerTargetUser(username);
    setPickerMode('restrict');
    setCustomEntityAccess(new Map());
    setShowEntityPicker(true);
  };

  const promoteToFullAccess = (username: string) => {
    assignMutation.mutate(username);
  };

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={`Device Access: ${deviceInfo?.name || deviceId}`}
      data-testid="device-access-sheet"
    >
      <div className="space-y-6">
        {/* Device Info Section */}
        <div className="rounded-lg border border-white/5 bg-black/20 p-3">
          <p className="text-xs text-slate-400">Device</p>
          <p className="font-mono text-sm text-white">{deviceId}</p>
          {deviceInfo?.entities && (
            <p className="mt-1 text-xs text-slate-500">
              {deviceInfo.entities.length} entities: {deviceInfo.entities.slice(0, 3).join(', ')}
              {deviceInfo.entities.length > 3 ? ` +${deviceInfo.entities.length - 3} more` : ''}
            </p>
          )}
        </div>

        {/* Hub Device Owner Section (for voice devices) */}
        {isHubDevice && hubAssignment && (
          <div className="rounded-lg border border-slate-500/20 bg-slate-500/10 p-3">
            <p className="text-xs font-semibold text-slate-300 mb-2 flex items-center gap-2">
              <HelpCircle size={12} />
              Voice Satellite Owner
            </p>
            <p className="text-sm text-slate-200">
              <span className="font-medium">@{hubAssignment.username}</span>
              {' '}will be recognized as this device's owner when speaking.
            </p>
            <p className="mt-1 text-[11px] text-slate-400">
              This controls voice identity and room assignment. Device access below controls entity control.
            </p>
          </div>
        )}

        {/* Device-Level Access Section */}
        <div>
          <h4 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
            <Share2 size={14} className="text-emerald-400" />
            Device Access
            <HelpTooltip
              docName="DEVICE_ACCESS.md"
              sectionTitle="## Device Access"
              label="Device Access"
              size={12}
            />
          </h4>

          {/* Currently assigned users */}
          {assignments.length > 0 && (
            <div className="mb-4 space-y-2">
              {assignments.map((assignment) => {
                const username = assignment.username;
                const displayName = getUserDisplayName(username);
                const isAlreadyAssigned = assignmentsByUsername.has(username);

                return (
                  <div
                    key={username}
                    className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-3 gap-2"
                    data-testid={`device-assignment-${deviceId}-${username}`}
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-white">@{username}</p>
                      {displayName && displayName !== username && (
                        <p className="text-xs text-slate-400">{displayName}</p>
                      )}
                      <p className="text-xs text-emerald-400">Full device access</p>
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={async () => {
                          if (await confirmDialog({
                            title: `Remove device access?`,
                            body: `Remove device access for @${username}?`,
                            confirmLabel: 'Remove',
                            danger: true,
                          })) {
                            handleRemoveUser(username);
                          }
                        }}
                        className="rounded-xl p-2 text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                        data-testid={`remove-${username}-${deviceId}`}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Add users section */}
          <div className="rounded-lg border border-white/5 bg-black/20 p-3">
            <p className="text-xs text-slate-400 mb-2">Add user</p>
            <select
              onChange={(e) => {
                const username = e.target.value;
                if (username) assignMutation.mutate(username);
                e.target.value = '';
              }}
              className="glass-input bg-black/30 w-full"
              data-testid="add-user-select"
            >
              <option value="">Select a user...</option>
              {eligibleUsers.filter(u => !assignmentsByUsername.has(u.username)).map((user) => (
                <option key={user.username} value={user.username}>
                  @{user.username}
                </option>
              ))}
            </select>
            {eligibleUsers.filter(u => !assignmentsByUsername.has(u.username)).length === 0 && (
              <p className="mt-2 text-xs text-slate-500">All users already have access.</p>
            )}
          </div>
        </div>

        {/* Entity-Level Access (optional) */}
        {showEntityPicker && pickerTargetUser && (
          <div className="border-t border-white/5 pt-4">
            <h4 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
              <Lock size={14} className="text-amber-400" />
              Restrict @{pickerTargetUser} to specific entities
            </h4>

            <div className="mb-4">
              <p className="text-xs text-slate-400 mb-2">
                Select which entities @{pickerTargetUser} can access:
              </p>

              {/* Entity multi-select for restriction */}
              <EntityMultiSelect
                values={Array.from(customEntityAccess.values())[0] ? [...customEntityAccess.values()].flat() : []}
                onChange={(entityIds) => {
                  const newSet = new Set(entityIds);
                  setCustomEntityAccess(new Map([[pickerTargetUser, newSet]]));
                }}
                placeholder="Select entities to restrict to..."
                domainFilter=""
                className="mb-2"
              />

              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setShowEntityPicker(false)}
                  className="glass-button px-3 py-2 text-[10px] font-black uppercase tracking-widest"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={() => {
                    // Apply restrictions
                    const selectedEntities = Array.from((customEntityAccess.get(pickerTargetUser) || new Set()));
                    // Remove full access and set restrictions
                    removeMutation.mutate({ username: pickerTargetUser });
                    setShowEntityPicker(false);
                    setPickerTargetUser(null);
                    setCustomEntityAccess(new Map());
                  }}
                  className="glass-button px-3 py-2 text-[10px] font-black uppercase tracking-widest bg-amber-600/30 border-amber-500/30 text-amber-300"
                >
                  Apply Restrictions
                </button>
                <button
                  type="button"
                  onClick={() => {
                    // Grant full access
                    assignMutation.mutate(pickerTargetUser);
                    setShowEntityPicker(false);
                    setPickerTargetUser(null);
                    setCustomEntityAccess(new Map());
                  }}
                  className="glass-button px-3 py-2 text-[10px] font-black uppercase tracking-widest bg-red-600/30 border-red-500/30 text-red-300"
                >
                  Grant Full Access
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}