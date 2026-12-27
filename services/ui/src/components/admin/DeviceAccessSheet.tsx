import { FC, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Crown, HelpCircle, Lock, Search, Trash2, Users } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { DeviceAssignment, HubDevice, UserProfile } from '../../types/api';
import Modal from '../ui/Modal';
import { confirmDialog } from '../ui/confirmDialog';
import {
  classifyDevicePeople,
  entityMatchesSearch,
  getFriendlyName,
  type DeviceSourceEntity,
} from '../../lib/entityDevices';

/**
 * Per-device access management.
 *
 * "Full access" is a convenience over existing per-entity DeviceAssignment
 * grants: granting full access posts one assignment per entity of the device;
 * removing access deletes one per held entity. Entity-level exceptions are the
 * same grants limited to a subset of the device's entities. No new roles,
 * permissions, defaults, or inheritance are introduced here.
 *
 * The hub device owner (voice satellites / speakers / TVs) is intentionally a
 * separate concept: it only drives voice identity, fallback answers, and the
 * device's room, and is managed on the Hub devices panel.
 */

interface DeviceAccessSheetProps {
  deviceId: string;
  deviceName: string;
  /** Entity ids that belong to this device (the grants full access is made of). */
  deviceEntities: string[];
  /** All known entities, for friendly names. */
  entities: DeviceSourceEntity[];
  /** Existing per-entity grants for this device's entities (revoked ones ignored). */
  assignments: DeviceAssignment[];
  /** People who can be granted access (already filtered of system/test accounts). */
  users: UserProfile[];
  hubDevices: HubDevice[];
  /** Area id -> area name, so the entity picker can filter by area. */
  areaNames?: Record<string, string>;
  onClose: () => void;
}

/** Run independent calls to completion and count failures without aborting the rest. */
async function runSettled(calls: Promise<unknown>[]): Promise<{ total: number; failed: number }> {
  const results = await Promise.allSettled(calls);
  return {
    total: results.length,
    failed: results.filter((r) => r.status === 'rejected').length,
  };
}

const COLLAPSED_ENTITY_LIMIT = 8;

const DeviceAccessSheet: FC<DeviceAccessSheetProps> = ({
  deviceId,
  deviceName,
  deviceEntities,
  entities,
  assignments,
  users,
  hubDevices,
  areaNames = {},
  onClose,
}) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [peopleSearch, setPeopleSearch] = useState('');
  const [selectedPeople, setSelectedPeople] = useState<Set<string>>(new Set());
  const [pickerPerson, setPickerPerson] = useState<string | null>(null);
  const [pickerSelection, setPickerSelection] = useState<Set<string>>(new Set());
  const [pickerSearch, setPickerSearch] = useState('');
  const [coveredExpanded, setCoveredExpanded] = useState(false);

  const { fullUsers, customUsers } = useMemo(
    () => classifyDevicePeople(assignments, deviceEntities),
    [assignments, deviceEntities],
  );

  const fullUserSet = useMemo(() => new Set(fullUsers), [fullUsers]);

  const hubDevice = useMemo(
    () => hubDevices.find((d) => !d.archived_at && d.entity_ids.some((id) => deviceEntities.includes(id))) ?? null,
    [hubDevices, deviceEntities],
  );

  const entityName = (entityId: string) => getFriendlyName(entityId, entities);

  /** A person's current grants on this device: everything for full users, their subset for custom ones. */
  const grantsOf = (username: string): string[] => {
    if (fullUserSet.has(username)) return deviceEntities;
    return customUsers.find((person) => person.username === username)?.granted ?? [];
  };

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['device-access'] });
    void queryClient.invalidateQueries({ queryKey: ['devices'] });
  };

  const finish = (result: { total: number; failed: number }, successMessage: string) => {
    invalidate();
    if (result.failed > 0) {
      toast.error(
        `Finished with ${result.failed} of ${result.total} request(s) failed - some grants may be missing; review the list and retry.`,
      );
    } else {
      toast.success(successMessage);
    }
  };

  /** One action granting FULL device access: a grant for every entity, per selected person. */
  const grantFullAccess = async () => {
    const people = [...selectedPeople].filter((username) => !fullUserSet.has(username));
    if (people.length === 0 || busy) return;
    setBusy(true);
    const result = await runSettled(
      people.flatMap((username) =>
        deviceEntities.map((entityId) => api.updateDeviceAssignment({ username, device_id: entityId })),
      ),
    );
    setBusy(false);
    setSelectedPeople(new Set());
    finish(
      result,
      `Granted full device access to ${people.length === 1 ? '1 person' : `${people.length} people`}.`,
    );
  };

  const removePerson = async (username: string) => {
    const grants = grantsOf(username);
    if (grants.length === 0 || busy) return;
    const confirmed = await confirmDialog({
      title: 'Remove device access?',
      body: `Remove all ${grants.length} entity grant(s) for @${username} on this device?`,
      confirmLabel: 'Remove',
      danger: true,
    });
    if (!confirmed) return;
    setBusy(true);
    const result = await runSettled(grants.map((entityId) => api.deleteDeviceAssignment(entityId, username)));
    setBusy(false);
    finish(result, `Removed device access for @${username}.`);
  };

  /** Promote a custom person to full: grant the entities they are still missing. */
  const promoteToFull = async (username: string) => {
    const current = new Set(grantsOf(username));
    const missing = deviceEntities.filter((entityId) => !current.has(entityId));
    if (missing.length === 0 || busy) return;
    setBusy(true);
    const result = await runSettled(
      missing.map((entityId) => api.updateDeviceAssignment({ username, device_id: entityId })),
    );
    setBusy(false);
    finish(result, `Promoted @${username} to full device access.`);
  };

  const openPickerFor = (username: string) => {
    setPickerPerson(username);
    setPickerSelection(new Set(grantsOf(username)));
    setPickerSearch('');
  };

  const openPicker = () => {
    setPickerPerson(null);
    setPickerSelection(new Set());
    setPickerSearch('');
  };

  const closePicker = () => {
    setPickerPerson(null);
    setPickerSelection(new Set());
    setPickerSearch('');
  };

  const choosePickerPerson = (username: string) => {
    setPickerPerson(username || null);
    setPickerSelection(new Set(username ? grantsOf(username) : []));
  };

  /** Apply the picked subset: grant additions and delete removals as separate per-entity calls. */
  const applyExceptions = async () => {
    if (!pickerPerson || busy) return;
    const current = new Set(grantsOf(pickerPerson));
    const additions = [...pickerSelection].filter((entityId) => !current.has(entityId));
    const removals = [...current].filter((entityId) => !pickerSelection.has(entityId));
    if (additions.length === 0 && removals.length === 0) {
      toast.success('No entity changes to apply.');
      closePicker();
      return;
    }
    setBusy(true);
    const result = await runSettled([
      ...additions.map((entityId) => api.updateDeviceAssignment({ username: pickerPerson, device_id: entityId })),
      ...removals.map((entityId) => api.deleteDeviceAssignment(entityId, pickerPerson)),
    ]);
    setBusy(false);
    finish(result, `Updated entity access for @${pickerPerson}.`);
    closePicker();
  };

  const people = useMemo(
    () => [...users].sort((a, b) => a.username.localeCompare(b.username)),
    [users],
  );

  const search = peopleSearch.trim().toLowerCase();
  const visiblePeople = search
    ? people.filter(
        (person) =>
          person.username.toLowerCase().includes(search) ||
          (person.display_name ?? '').toLowerCase().includes(search) ||
          (person.full_name ?? '').toLowerCase().includes(search),
      )
    : people;

  const selectablePeople = visiblePeople.filter((person) => !fullUserSet.has(person.username));
  const selectableUsernames = selectablePeople.map((person) => person.username);
  const allSelectableSelected =
    selectableUsernames.length > 0 && selectableUsernames.every((username) => selectedPeople.has(username));

  const pickerEntityIds = useMemo(() => {
    const needle = pickerSearch.trim().toLowerCase();
    if (!needle) return deviceEntities;
    // Searchable by friendly name, entity_id, and area name.
    return deviceEntities.filter((entityId) =>
      entityMatchesSearch(entityId, entities, areaNames, needle),
    );
  }, [pickerSearch, deviceEntities, entities, areaNames]);

  const shownEntities =
    coveredExpanded || deviceEntities.length <= COLLAPSED_ENTITY_LIMIT
      ? deviceEntities
      : deviceEntities.slice(0, COLLAPSED_ENTITY_LIMIT);

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={`Device Access: ${deviceName}`}
      size="lg"
    >
      <div className="space-y-6" data-testid="device-access-sheet" aria-busy={busy}>
        {/* Device info */}
        <div className="rounded-lg border border-white/5 bg-black/20 p-3">
          <p className="text-xs text-slate-400">Device</p>
          <p className="font-mono text-sm text-white">{deviceId}</p>
          <p className="mt-1 text-xs text-slate-500">
            Covers {deviceEntities.length} {deviceEntities.length === 1 ? 'entity' : 'entities'}:{' '}
            {deviceEntities.slice(0, 3).map(entityName).join(', ')}
            {deviceEntities.length > 3 ? ` +${deviceEntities.length - 3} more` : ''}
          </p>
        </div>

        {/* Hub device owner - a separate concept from entity access */}
        {hubDevice && (
          <div className="rounded-lg border border-slate-500/20 bg-slate-500/10 p-3" data-testid="hub-owner-section">
            <p className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-300">
              <HelpCircle size={12} aria-hidden="true" />
              Hub device owner
            </p>
            <p className="text-sm text-slate-200">
              {hubDevice.owner_username ? (
                <>
                  <span className="font-medium">@{hubDevice.owner_username}</span> is this {hubDevice.label}{' '}
                  owner ({hubDevice.kind.replace('_', ' ')}{hubDevice.room ? `, ${hubDevice.room}` : ''}).
                </>
              ) : (
                <>No hub owner is assigned to {hubDevice.label}.</>
              )}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              The hub owner only controls voice identity, fallback answers, and the device's room - not entity
              access. Change it in Admin &gt; Users &gt; Hub devices.
            </p>
          </div>
        )}

        {/* People with access */}
        <div>
          <h4 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-200">
            <Users size={14} className="text-emerald-400" aria-hidden="true" />
            People with access
          </h4>

          {fullUsers.length === 0 && customUsers.length === 0 && (
            <p className="mb-3 text-xs text-slate-500" data-testid="no-access-note">
              No one has access to this device yet.
            </p>
          )}

          <div className="mb-4 space-y-2">
            {fullUsers.map((username) => (
              <div
                key={username}
                className="glass-card flex flex-col gap-2 p-3 sm:flex-row sm:items-center sm:justify-between"
                data-testid={`device-assignment-${deviceId}-${username}`}
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-white">@{username}</p>
                  <p className="text-xs text-emerald-400">Full access - all {deviceEntities.length} entities</p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Crown size={13} className="text-emerald-400" aria-hidden="true" />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => openPickerFor(username)}
                    className="glass-button px-2 py-1.5 text-xs font-black uppercase tracking-widest"
                    data-testid={`limit-${username}`}
                    aria-label={`Limit @${username} to specific entities`}
                  >
                    Limit entities...
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void removePerson(username)}
                    className="rounded-xl p-2 text-slate-400 transition hover:bg-red-500/10 hover:text-red-300 disabled:opacity-50"
                    data-testid={`remove-${username}-${deviceId}`}
                    aria-label={`Remove device access for @${username}`}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))}
            {customUsers.map((person) => (
              <div
                key={person.username}
                className="glass-card flex flex-col gap-2 p-3 sm:flex-row sm:items-center sm:justify-between"
                data-testid={`device-assignment-${deviceId}-${person.username}`}
              >
                <div className="min-w-0">
                  <p className="text-sm font-medium text-white">@{person.username}</p>
                  <p className="text-xs text-amber-400">
                    Custom - {person.granted.length} of {deviceEntities.length} entities
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void promoteToFull(person.username)}
                    className="glass-button px-2 py-1.5 text-xs font-black uppercase tracking-widest text-emerald-300"
                    data-testid={`promote-${person.username}`}
                    aria-label={`Promote @${person.username} to full device access`}
                  >
                    Promote to full
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => openPickerFor(person.username)}
                    className="glass-button px-2 py-1.5 text-xs font-black uppercase tracking-widest"
                    data-testid={`limit-${person.username}`}
                    aria-label={`Limit @${person.username} to specific entities`}
                  >
                    Limit entities...
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void removePerson(person.username)}
                    className="rounded-xl p-2 text-slate-400 transition hover:bg-red-500/10 hover:text-red-300 disabled:opacity-50"
                    data-testid={`remove-${person.username}-${deviceId}`}
                    aria-label={`Remove device access for @${person.username}`}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))}
          </div>

          {/* Multi-select people picker with one bulk grant action */}
          <div className="rounded-lg border border-white/5 bg-black/20 p-3">
            <p className="mb-2 text-xs font-semibold text-slate-300">Grant device access</p>
            <label className="sr-only" htmlFor="device-access-people-search">
              Search people
            </label>
            <div className="relative">
              <Search size={13} className="absolute left-2.5 top-2.5 text-slate-500" aria-hidden="true" />
              <input
                id="device-access-people-search"
                type="text"
                value={peopleSearch}
                onChange={(e) => setPeopleSearch(e.target.value)}
                placeholder="Search people..."
                className="glass-input text-base w-full pl-8"
                data-testid="people-search"
              />
            </div>

            {people.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">No household members found.</p>
            ) : (
              <>
                <div className="mt-2 flex items-center justify-between gap-2">
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={busy || allSelectableSelected}
                      onClick={() => setSelectedPeople(new Set(selectableUsernames))}
                      className="glass-button px-2 py-1 text-xs font-black uppercase tracking-widest"
                      data-testid="select-all-people"
                    >
                      Select all
                    </button>
                    <button
                      type="button"
                      disabled={busy || selectedPeople.size === 0}
                      onClick={() => setSelectedPeople(new Set())}
                      className="glass-button px-2 py-1 text-xs font-black uppercase tracking-widest"
                      data-testid="clear-people-selection"
                    >
                      Clear
                    </button>
                  </div>
                  <span className="text-xs text-slate-500">
                    {selectedPeople.size} selected
                  </span>
                </div>

                <ul className="mt-2 max-h-48 space-y-1 overflow-y-auto pr-1">
                  {visiblePeople.map((person) => {
                    const alreadyFull = fullUserSet.has(person.username);
                    const checked = alreadyFull || selectedPeople.has(person.username);
                    const displayName = person.display_name || person.full_name || '';
                    return (
                      <li key={person.username} className="flex items-center gap-2 rounded-lg px-2 py-1 hover:bg-white/5">
                        <input
                          id={`person-${deviceId}-${person.username}`}
                          type="checkbox"
                          checked={checked}
                          disabled={busy || alreadyFull}
                          onChange={(e) => {
                            const next = new Set(selectedPeople);
                            if (e.target.checked) next.add(person.username);
                            else next.delete(person.username);
                            setSelectedPeople(next);
                          }}
                          className="h-4 w-4 shrink-0 accent-emerald-500"
                          data-testid={`person-checkbox-${person.username}`}
                          aria-label={`Grant full device access to @${person.username}`}
                        />
                        <label htmlFor={`person-${deviceId}-${person.username}`} className="min-w-0 flex-1 cursor-pointer">
                          <span className="block text-sm text-slate-100 min-w-0 break-words [overflow-wrap:anywhere]">@{person.username}</span>
                          {(displayName || alreadyFull) && (
                            <span className="block text-xs text-slate-500 min-w-0 break-words [overflow-wrap:anywhere]">
                              {alreadyFull ? 'Already has full access' : displayName}
                            </span>
                          )}
                        </label>
                      </li>
                    );
                  })}
                </ul>

                <button
                  type="button"
                  disabled={busy || selectedPeople.size === 0}
                  onClick={() => void grantFullAccess()}
                  className="mt-3 w-full rounded-xl bg-emerald-600/80 px-3 py-2 text-xs font-bold uppercase tracking-wider text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
                  data-testid="grant-full-access"
                >
                  {busy ? 'Granting...' : `Grant full access${selectedPeople.size > 0 ? ` (${selectedPeople.size})` : ''}`}
                </button>
                {selectableUsernames.length === 0 && (
                  <p className="mt-2 text-xs text-slate-500">All people already have full access.</p>
                )}
              </>
            )}
          </div>
        </div>

        {/* Optional entity-level exceptions */}
        <div className="border-t border-white/5 pt-4">
          <h4 className="mb-2 flex items-center gap-2 text-sm font-semibold text-slate-200">
            <Lock size={14} className="text-amber-400" aria-hidden="true" />
            Entity-level exceptions
          </h4>
          <p className="text-xs text-slate-400">
            Covers {deviceEntities.length} entities. Limit a person to specific entities of this device; people
            without a grant stay without access.
          </p>
          <ul className="mt-2 space-y-1" data-testid="covered-entities-list">
            {shownEntities.map((entityId) => (
              <li key={entityId} className="flex flex-wrap items-baseline justify-between gap-x-2 text-xs">
                <span className="text-slate-200 min-w-0 break-words [overflow-wrap:anywhere]">{entityName(entityId)}</span>
                <span className="min-w-0 break-words font-mono text-xs text-slate-500 [overflow-wrap:anywhere]">{entityId}</span>
              </li>
            ))}
          </ul>
          {deviceEntities.length > COLLAPSED_ENTITY_LIMIT && (
            <button
              type="button"
              onClick={() => setCoveredExpanded((value) => !value)}
              className="glass-button mt-2 px-2 py-1 text-xs font-black uppercase tracking-widest"
              data-testid="covered-entities-toggle"
              aria-expanded={coveredExpanded}
            >
              {coveredExpanded ? 'Show less' : `Show all ${deviceEntities.length}`}
            </button>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={openPicker}
            className="glass-button mt-3 px-3 py-1.5 text-xs font-black uppercase tracking-widest text-amber-300"
            data-testid="limit-specific-entities"
          >
            Limit specific entities...
          </button>
        </div>

        {/* Entity exception picker (scoped to this device's entities) */}
        <div className="border-t border-white/5 pt-4" data-testid="entity-exception-picker">
            <h4 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-200">
              <Lock size={14} className="text-amber-400" aria-hidden="true" />
              {pickerPerson ? <>Limit @{pickerPerson} to specific entities</> : 'Pick a person to limit'}
            </h4>

            {!pickerPerson && (
              <div className="mb-3">
                <label className="mb-1 block text-xs text-slate-400" htmlFor="exception-person-select">
                  Person
                </label>
                <select
                  id="exception-person-select"
                  value=""
                  onChange={(e) => choosePickerPerson(e.target.value)}
                  className="glass-input text-base w-full"
                  data-testid="exception-person-select"
                >
                  <option value="">Select a person...</option>
                  {people.map((person) => (
                    <option key={person.username} value={person.username}>
                      @{person.username}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {pickerPerson && (
              <>
                <label className="sr-only" htmlFor="device-access-entity-search">
                  Search entities
                </label>
                <input
                  id="device-access-entity-search"
                  type="text"
                  value={pickerSearch}
                  onChange={(e) => setPickerSearch(e.target.value)}
                  placeholder="Search entities..."
                  className="glass-input text-base mb-2 w-full"
                  data-testid="entity-picker-search"
                />
                <div className="mb-2 flex gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setPickerSelection(new Set(pickerEntityIds))}
                    className="glass-button px-2 py-1 text-xs font-black uppercase tracking-widest"
                    data-testid="entity-select-all"
                  >
                    Select all
                  </button>
                  <button
                    type="button"
                    disabled={busy || pickerSelection.size === 0}
                    onClick={() => setPickerSelection(new Set())}
                    className="glass-button px-2 py-1 text-xs font-black uppercase tracking-widest"
                    data-testid="entity-clear"
                  >
                    Clear
                  </button>
                </div>
                <ul className="max-h-56 space-y-1 overflow-y-auto pr-1">
                  {pickerEntityIds.map((entityId) => (
                    <li key={entityId} className="flex items-center gap-2 rounded-lg px-2 py-1 hover:bg-white/5">
                      <input
                        id={`entity-${deviceId}-${entityId}`}
                        type="checkbox"
                        checked={pickerSelection.has(entityId)}
                        disabled={busy}
                        onChange={(e) => {
                          const next = new Set(pickerSelection);
                          if (e.target.checked) next.add(entityId);
                          else next.delete(entityId);
                          setPickerSelection(next);
                        }}
                        className="h-4 w-4 shrink-0 accent-amber-500"
                        data-testid={`entity-checkbox-${entityId}`}
                        aria-label={`Allow @${pickerPerson} to use ${entityName(entityId)}`}
                      />
                      <label htmlFor={`entity-${deviceId}-${entityId}`} className="min-w-0 flex-1 cursor-pointer">
                        <span className="block text-sm text-slate-100 min-w-0 break-words [overflow-wrap:anywhere]">{entityName(entityId)}</span>
                        <span className="block font-mono text-xs text-slate-500 min-w-0 break-words [overflow-wrap:anywhere]">{entityId}</span>
                      </label>
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={closePicker}
                    className="glass-button px-3 py-2 text-xs font-black uppercase tracking-widest"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void applyExceptions()}
                    className="glass-button px-3 py-2 text-xs font-black uppercase tracking-widest text-amber-300"
                    data-testid="apply-entity-exceptions"
                  >
                    Apply
                  </button>
                </div>
              </>
            )}
        </div>
      </div>
    </Modal>
  );
};

export { DeviceAccessSheet };
export default DeviceAccessSheet;
