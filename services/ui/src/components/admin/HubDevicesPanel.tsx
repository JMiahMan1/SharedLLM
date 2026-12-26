import { useState, type FC } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Mic, RefreshCw, Speaker, Tv, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { HubDevice, UserProfile } from '../../types/api';
import { errorText } from '../../lib/errorText';

/**
 * Admin > Users & Devices > Voice satellites, speakers & TVs.
 *
 * Every one HomeHub knows appears here by itself (identity hub_devices.py,
 * keyed by its hardware, so a rename keeps the assignment). A device may be
 * assigned to one person (a bedroom satellite to that child) or to several
 * people (parents sharing a kitchen satellite); selecting "Shared" or removing
 * everyone makes it unassigned. When Jarvis cannot confidently recognise the
 * voice, a sole assigned person is used as the configured default; a
 * multi-person or shared device uses the household/system default account
 * instead of guessing which parent is speaking. A room is optional.
 */

const KIND_WORDS: Record<HubDevice['kind'], string> = { voice_satellite: 'Voice satellite', speaker: 'Speaker', tv: 'TV' };

function KindIcon({ kind }: { kind: HubDevice['kind'] }) {
  if (kind === 'voice_satellite') return <Mic size={16} className="text-pink-300" aria-hidden />;
  if (kind === 'tv') return <Tv size={16} className="text-sky-300" aria-hidden />;
  return <Speaker size={16} className="text-emerald-300" aria-hidden />;
}

function assignedOf(device: HubDevice): string[] {
  if (device.assigned_usernames) return device.assigned_usernames;
  return device.owner_username ? [device.owner_username] : [];
}

function RoomField({ device, onSave, busy }: { device: HubDevice; onSave: (room: string | null) => void; busy: boolean }) {
  const [room, setRoom] = useState(device.room ?? '');
  const changed = room.trim() !== (device.room ?? '');
  return (
    <form
      className="flex min-w-0 gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed) onSave(room.trim() || null);
      }}
    >
      <input
        value={room}
        onChange={(e) => setRoom(e.target.value)}
        placeholder={device.hub_area ? `Room (${device.hub_area})` : 'Room (optional)'}
        aria-label={`Room for ${device.label}`}
        maxLength={60}
        className="glass-input text-base min-h-11 min-w-0 flex-1 bg-black/30 px-3"
      />
      {changed && (
        <button type="submit" disabled={busy} className="glass-button min-h-11 shrink-0 px-3 text-xs font-bold uppercase tracking-widest disabled:opacity-50">
          Save
        </button>
      )}
    </form>
  );
}

type AssignChange = {
  owner_username?: string | null;
  assigned_usernames?: string[];
  add_assigned_username?: string;
  remove_assigned_username?: string;
  room?: string | null;
};

export const HubDevicesPanel: FC<{ users: UserProfile[] }> = ({ users }) => {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<'all' | HubDevice['kind']>('voice_satellite');
  const { data: devices = [], isPending, isError, error } = useQuery({ queryKey: ['hub-devices'], queryFn: () => api.getHubDevices() });
  const people = users.filter((u) => !u.is_system_default && !u.is_test_account && !u.is_household);
  const personName = (username: string) => {
    const u = people.find((p) => p.username === username);
    return u?.display_name || u?.full_name || username;
  };

  const refresh = useMutation({
    mutationFn: () => api.refreshHubDevices(),
    onSuccess: (list) => {
      queryClient.setQueryData(['hub-devices'], list);
      toast.success(`HomeHub reported ${list.length} device${list.length === 1 ? '' : 's'}`);
    },
    onError: (e) => toast.error(errorText(e, 'Could not reach HomeHub')),
  });
  const assign = useMutation({
    mutationFn: ({ key, change }: { key: string; change: AssignChange }) =>
      api.assignHubDevice(key, change),
    onSuccess: (row) => {
      queryClient.setQueryData<HubDevice[]>(['hub-devices'], (old) => (old ?? []).map((d) => (d.device_key === row.device_key ? row : d)));
      const names = assignedOf(row).map((u) => {
        const found = people.find((p) => p.username === u);
        return found?.display_name || found?.full_name || u;
      });
      if (!names.length) toast.success(`${row.label} is shared`);
      else if (names.length === 1) toast.success(`${row.label} is ${names[0]}'s`);
      else toast.success(`${row.label} is assigned to ${names.join(', ')}`);
    },
    onError: (e) => toast.error(errorText(e, 'Could not save that')),
  });

  const shown = devices.filter((d) => !d.archived_at && (kind === 'all' || d.kind === kind));
  const counts = (k: HubDevice['kind']) => devices.filter((d) => !d.archived_at && d.kind === k).length;

  return (
    <section className="glass-panel min-w-0 overflow-hidden p-4 sm:p-6" data-testid="hub-devices-panel">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-3 text-xl font-bold text-white">
            <Mic size={20} className="text-pink-300" />
            Voice satellites, speakers &amp; TVs
          </h3>
          <p className="mt-1 text-sm text-slate-400">
            Assign a device to the person who uses it (a bedroom satellite to that child). A device can be
            assigned to one person or to several people who share it (e.g. both parents). A confident voice
            match always wins; otherwise a sole assigned person is used, while a shared or multi-person device
            uses the household default account instead of guessing which person is speaking.
          </p>
        </div>
        <button
          type="button"
          onClick={() => refresh.mutate()}
          disabled={refresh.isPending}
          className="glass-button flex min-h-11 shrink-0 items-center gap-2 px-3 text-xs font-black uppercase tracking-widest disabled:opacity-50"
        >
          <RefreshCw size={14} className={refresh.isPending ? 'animate-spin' : ''} /> Refresh from HomeHub
        </button>
      </div>

      <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="Device kind">
        {(['voice_satellite', 'speaker', 'tv', 'all'] as const).map((k) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={kind === k}
            onClick={() => setKind(k)}
            className={`min-h-11 rounded-full border px-3 text-xs ${kind === k ? 'border-indigo-400/60 bg-indigo-500/20 text-white' : 'border-white/10 text-slate-300'}`}
          >
            {k === 'all' ? `All (${devices.filter((d) => !d.archived_at).length})` : `${KIND_WORDS[k]}s (${counts(k)})`}
          </button>
        ))}
      </div>

      {isError && <p className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-200">{errorText(error, 'Could not load the devices')}</p>}
      {isPending && <p className="text-sm text-slate-400">Loading...</p>}
      {!isPending && !isError && !shown.length && (
        <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
          {devices.length ? 'None of this kind.' : 'No devices from HomeHub yet. Refresh to read them now.'}
        </p>
      )}

      <ul className="space-y-3">
        {shown.map((d) => {
          const assigned = assignedOf(d);
          const unassigned = people.filter((u) => !assigned.includes(u.username));
          return (
            <li key={d.device_key} className="glass-card flex min-w-0 flex-col gap-3 p-4 lg:flex-row lg:items-center" data-testid="hub-device">
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-2 font-semibold text-white">
                  <KindIcon kind={d.kind} />
                  <span className="min-w-0 break-words [overflow-wrap:anywhere]">{d.label}</span>
                </p>
                <p className="mt-0.5 text-xs text-slate-400 min-w-0 break-words [overflow-wrap:anywhere]">
                  {KIND_WORDS[d.kind]}
                  {d.hub_area ? ` | ${d.hub_area}` : ''}
                  {d.model ? ` | ${d.model}` : ''}
                </p>
                {assigned.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5" aria-label={`People assigned to ${d.label}`}>
                    {assigned.map((username) => (
                      <span key={username} className="inline-flex items-center gap-1 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-2 py-1 text-xs text-indigo-100">
                        {personName(username)}
                        <button
                          type="button"
                          disabled={assign.isPending}
                          aria-label={`Remove ${personName(username)} from ${d.label}`}
                          onClick={() => assign.mutate({ key: d.device_key, change: { remove_assigned_username: username } })}
                          className="rounded-full p-0.5 hover:bg-white/10 disabled:opacity-50"
                        >
                          <X size={12} aria-hidden />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>
              <div className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2 lg:w-[28rem]">
                <select
                  value={assigned.length === 1 ? assigned[0] : ''}
                  aria-label={`Who uses ${d.label}`}
                  disabled={assign.isPending}
                  onChange={(e) => {
                    const value = e.target.value || null;
                    if (!value) {
                      // Clear all assignments (shared)
                      if (assigned.length > 1) {
                        assign.mutate({ key: d.device_key, change: { assigned_usernames: [] } });
                      } else {
                        assign.mutate({ key: d.device_key, change: { owner_username: null } });
                      }
                    } else if (assigned.length > 1) {
                      // Switch from multi to single person
                      assign.mutate({ key: d.device_key, change: { assigned_usernames: [value] } });
                    } else {
                      // Single person or shared -> single person
                      assign.mutate({ key: d.device_key, change: { owner_username: value } });
                    }
                  }}
                  className="glass-input text-base min-h-11 min-w-0 bg-black/30 px-3"
                >
                  <option value="">{assigned.length > 1 ? `${assigned.length} people assigned` : 'Shared'}</option>
                  {people.map((u) => (
                    <option key={u.username} value={u.username}>
                      {u.display_name || u.full_name || u.username}
                    </option>
                  ))}
                </select>
                <select
                  value=""
                  aria-label={`Add another person to ${d.label}`}
                  disabled={assign.isPending || unassigned.length === 0}
                  onChange={(e) => {
                    if (e.target.value) assign.mutate({ key: d.device_key, change: { add_assigned_username: e.target.value } });
                  }}
                  className="glass-input text-base min-h-11 min-w-0 bg-black/30 px-3 disabled:opacity-50"
                >
                  <option value="">{unassigned.length ? 'Add another person...' : 'Everyone is assigned'}</option>
                  {unassigned.map((u) => (
                    <option key={u.username} value={u.username}>
                      {u.display_name || u.full_name || u.username}
                    </option>
                  ))}
                </select>
                <RoomField key={`${d.device_key}:${d.room ?? ''}`} device={d} busy={assign.isPending}
                  onSave={(room) => assign.mutate({ key: d.device_key, change: { room } })} />
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
};

export default HubDevicesPanel;
