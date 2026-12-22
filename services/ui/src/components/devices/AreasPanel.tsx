import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { Building2, DoorOpen, FolderTree, Pencil, Plus, Trash2 } from 'lucide-react';
import { failureText } from '../../lib/discoveredDevices';
import {
  AREA_CATEGORIES, AREA_CATEGORY_LABEL, areasByFloor, createBreakerGroup, createFloor,
  deleteBreakerGroup, deleteFloor, getAreas, getBreakerGroups, getFloors, updateFloor,
  type Area, type BreakerGroup, type Floor,
} from '../../lib/homeSetup';
import { listText, parseList } from '../../lib/subCategories';
import { AREAS_KEY, FLOORS_KEY, useRoomActions, useRoomsRefresh } from '../../hooks/useRoomActions';
import { confirmDialog } from '../ui/confirmDialog';
import { AddRoomForm, RenameRoomForm } from './RoomForms';
import SetupSection from './SetupSection';
import { BTN, DANGER, INPUT } from './setupStyles';

function levelOf(text: string): number | null {
  const n = Number.parseInt(text, 10);
  return Number.isFinite(n) ? n : null;
}

function FloorRow({ floor }: { floor: Floor }) {
  const refresh = useRoomsRefresh();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(floor.name);
  const [level, setLevel] = useState(floor.level == null ? '' : String(floor.level));
  const save = useMutation({
    mutationFn: () => updateFloor(floor.floor_id, { name: name.trim(), level: levelOf(level) }),
    onSuccess: () => { setEditing(false); refresh(); },
    onError: (err) => toast.error(failureText(err)),
  });
  const remove = useMutation({
    mutationFn: () => deleteFloor(floor.floor_id),
    onSuccess: () => { toast.success(`${floor.name} was removed.`); refresh(); },
    onError: (err) => toast.error(failureText(err)),
  });
  if (editing) {
    return (
      <li className="px-4 py-3">
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) save.mutate(); }}>
          <input className={`${INPUT} flex-1 basis-40`} value={name} autoFocus aria-label={`New name for ${floor.name}`}
            onChange={(e) => setName(e.target.value)} />
          <input className={`${INPUT} basis-24 sm:w-24`} value={level} inputMode="numeric" placeholder="Level"
            aria-label={`Level of ${floor.name}`} onChange={(e) => setLevel(e.target.value)} />
          <button type="submit" className={BTN} disabled={save.isPending || !name.trim()}>Save</button>
          <button type="button" className={BTN} onClick={() => setEditing(false)}>Cancel</button>
        </form>
      </li>
    );
  }
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-2" data-testid="floor">
      <span className="min-w-0 truncate text-sm text-white">
        {floor.name}{floor.level != null && <span className="ml-2 text-xs text-slate-500">level {floor.level}</span>}
      </span>
      <span className="flex gap-2">
        <button type="button" className={BTN} onClick={() => setEditing(true)} aria-label={`Rename ${floor.name}`}>
          <Pencil size={13} /> Rename
        </button>
        <button type="button" className={DANGER} disabled={remove.isPending} aria-label={`Remove ${floor.name}`}
          onClick={async () => {
            if (await confirmDialog({ title: `Remove ${floor.name}?`, body: 'Its rooms stay, on no floor.',
              confirmLabel: 'Remove', danger: true })) remove.mutate();
          }}>
          <Trash2 size={13} />
        </button>
      </span>
    </li>
  );
}

const BREAKER_GROUPS_KEY = ['breaker-groups'];

/** Category, sub-categories and breaker groups for one room: a label and a save button. */
function GroupingsEditor({ area, groups, onDone }: { area: Area; groups: BreakerGroup[]; onDone: () => void }) {
  const { update } = useRoomActions();
  const [category, setCategory] = useState(area.category || 'room');
  const [subText, setSubText] = useState(listText(area.sub_categories));
  const [picked, setPicked] = useState<string[]>(area.breaker_groups ?? []);
  const [saved, setSaved] = useState(false);
  const toggle = (id: string) => setPicked((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  const subItems = parseList(subText);
  const dirty = category !== (area.category || 'room') || subText.trim() !== listText(area.sub_categories)
    || picked.slice().sort().join(' ') !== (area.breaker_groups ?? []).slice().sort().join(' ');
  return (
    <form className="space-y-3 rounded-xl border border-white/10 bg-black/20 p-3" data-testid="groupings-editor"
      onSubmit={(e) => {
        e.preventDefault();
        if (!dirty) { onDone(); return; }
        update.mutate({ id: area.area_id, body: { category, sub_categories: subItems, breaker_groups: picked } },
          { onSuccess: () => { setSaved(true); toast.success(`${area.name}'s groupings saved.`); onDone(); } });
      }}>
      <label className="block text-xs font-medium text-slate-400">
        Category
        <select className={`mt-1 ${INPUT}`} value={category} aria-label={`Category of ${area.name}`}
          onChange={(e) => setCategory(e.target.value)}>
          {AREA_CATEGORIES.map((c) => <option key={c} value={c}>{AREA_CATEGORY_LABEL[c] ?? c}</option>)}
        </select>
      </label>
      <label className="block text-xs font-medium text-slate-400">
        Sub-categories (comma separated)
        <input className={`mt-1 ${INPUT}`} value={subText} placeholder="bathroom, upstairs"
          aria-label={`Sub-categories of ${area.name}`} onChange={(e) => setSubText(e.target.value)} />
      </label>
      <fieldset className="text-xs font-medium text-slate-400">
        <legend className="mb-1">Breaker groups</legend>
        {groups.length === 0
          ? <p className="text-[11px] text-slate-500">No breaker groups yet. Add one below.</p>
          : <div className="flex flex-wrap gap-2">
            {groups.map((g) => (
              <label key={g.group_id} className="flex items-center gap-1.5 rounded-lg border border-white/10 px-2 py-1 text-[11px] font-normal text-slate-300">
                <input type="checkbox" checked={picked.includes(g.group_id)} aria-label={`${area.name} in ${g.name}`}
                  onChange={() => toggle(g.group_id)} />
                {g.name}
              </label>
            ))}
          </div>}
      </fieldset>
      <div className="flex gap-2">
        <button type="submit" className={BTN} disabled={update.isPending || saved}>{update.isPending ? 'Saving...' : 'Save groupings'}</button>
        <button type="button" className={BTN} onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

function AreaRow({ area, floors, groups }: { area: Area; floors: Floor[]; groups: BreakerGroup[] }) {
  const { update, remove, confirmRemove } = useRoomActions();
  const [editing, setEditing] = useState(false);
  const [editGroupings, setEditGroupings] = useState(false);
  const currentCategory = area.category || 'room';
  return (
    <li className="space-y-2 px-4 py-3" data-testid="area">
      {editing ? (
        <RenameRoomForm room={area} onDone={() => setEditing(false)} />
      ) : (
        <p className="truncate text-sm font-semibold text-white">{area.name}
          {currentCategory !== 'room' && <span className="ml-2 text-xs font-normal text-slate-500">{AREA_CATEGORY_LABEL[currentCategory] ?? currentCategory}</span>}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <select className={`${INPUT} flex-1 basis-40 sm:max-w-xs`} value={area.floor_id || ''} aria-label={`Floor of ${area.name}`}
          disabled={update.isPending} onChange={(e) => update.mutate({ id: area.area_id, body: { floor_id: e.target.value || null } })}>
          <option value="">No floor</option>
          {floors.map((f) => <option key={f.floor_id} value={f.floor_id}>{f.name}</option>)}
        </select>
        <button type="button" className={BTN} aria-expanded={editGroupings} aria-label={`Groupings of ${area.name}`}
          onClick={() => setEditGroupings((v) => !v)}>
          <FolderTree size={13} /> Groupings
        </button>
        {!editing && (
          <button type="button" className={BTN} onClick={() => setEditing(true)} aria-label={`Rename ${area.name}`}>
            <Pencil size={13} /> Rename
          </button>
        )}
        <button type="button" className={DANGER} disabled={remove.isPending} aria-label={`Remove ${area.name}`}
          onClick={() => void confirmRemove(area)}>
          <Trash2 size={13} />
        </button>
      </div>
      {(area.sub_categories?.length ?? 0) > 0 && <p className="text-[11px] text-slate-500">{area.sub_categories!.join(', ')}</p>}
      {(area.breaker_groups?.length ?? 0) > 0 && (
        <p className="text-[11px] text-slate-500">{groups.filter((g) => area.breaker_groups!.includes(g.group_id)).map((g) => g.name).join(', ') || area.breaker_groups!.join(', ')}</p>
      )}
      {editGroupings && <GroupingsEditor area={area} groups={groups} onDone={() => setEditGroupings(false)} />}
    </li>
  );
}

/** Breaker/circuit groups: the stored names a room or device is part of, across rooms. */
function BreakerGroupsSection() {
  const queryClient = useQueryClient();
  const groups = useQuery({ queryKey: BREAKER_GROUPS_KEY, queryFn: getBreakerGroups, retry: false });
  const [name, setName] = useState('');
  const refresh = useRoomsRefresh();
  const create = useMutation({
    mutationFn: () => createBreakerGroup({ name: name.trim() }),
    onSuccess: (g) => { toast.success(`${g.name} was added.`); setName(''); void queryClient.invalidateQueries({ queryKey: BREAKER_GROUPS_KEY }); },
    onError: (err) => toast.error(failureText(err)),
  });
  const remove = useMutation({
    mutationFn: (id: string) => deleteBreakerGroup(id),
    onSuccess: () => { toast.success('Breaker group removed.'); void queryClient.invalidateQueries({ queryKey: BREAKER_GROUPS_KEY }); refresh(); },
    onError: (err) => toast.error(failureText(err)),
  });
  return (
    <div className="border-t border-white/5 px-4 py-3" data-testid="breaker-groups">
      <p className="text-xs font-semibold text-slate-300">Breaker groups</p>
      <p className="mb-2 text-[11px] text-slate-500">Cross-room circuits (e.g. upstairs bathrooms). A group can only be created here; rooms and devices opt in.</p>
      {groups.data && groups.data.length === 0 && <p className="text-xs text-slate-500">No breaker groups yet.</p>}
      <ul className="divide-y divide-white/5">
        {groups.data?.map((g) => (
          <li key={g.group_id} className="flex min-h-11 items-center justify-between gap-2 py-1.5" data-testid="breaker-group">
            <span className="min-w-0 truncate text-sm text-slate-200">{g.name}</span>
            <button type="button" className={DANGER} disabled={remove.isPending} aria-label={`Remove breaker group ${g.name}`}
              onClick={async () => {
                if (await confirmDialog({ title: `Remove ${g.name}?`, body: 'Rooms and devices keep their assignment only as text; the group stops existing.',
                  confirmLabel: 'Remove', danger: true })) remove.mutate(g.group_id);
              }}>
              <Trash2 size={13} />
            </button>
          </li>
        ))}
      </ul>
      <form className="mt-2 flex flex-wrap items-end gap-2"
        onSubmit={(e) => { e.preventDefault(); if (name.trim()) create.mutate(); }}>
        <input className={`${INPUT} flex-1 basis-40`} value={name} placeholder="New breaker group" aria-label="New breaker group name"
          onChange={(e) => setName(e.target.value)} />
        <button type="submit" className={BTN} disabled={create.isPending || !name.trim()}><Plus size={14} /> Add group</button>
      </form>
    </div>
  );
}

/** Rooms and floors: add, rename, remove, and put each room on a floor. */
export default function AreasPanel() {
  const refresh = useRoomsRefresh();
  const areas = useQuery({ queryKey: AREAS_KEY, queryFn: getAreas, retry: false });
  const floors = useQuery({ queryKey: FLOORS_KEY, queryFn: getFloors, retry: false });
  const breakerGroups = useQuery({ queryKey: BREAKER_GROUPS_KEY, queryFn: getBreakerGroups, retry: false });
  const [newFloor, setNewFloor] = useState('');
  const [newLevel, setNewLevel] = useState('');
  const addFloor = useMutation({
    mutationFn: () => createFloor({ name: newFloor.trim(), level: levelOf(newLevel) }),
    onSuccess: (f) => { toast.success(`${f.name} was added.`); setNewFloor(''); setNewLevel(''); refresh(); },
    onError: (err) => toast.error(failureText(err)),
  });
  const floorList = floors.data ?? [];
  const groups = areasByFloor(areas.data ?? [], floorList);
  const error = areas.error || floors.error;

  return (
    <SetupSection title="Rooms & floors" icon={DoorOpen} testId="areas">
      {(areas.isLoading || floors.isLoading) && <p className="p-4 text-sm text-slate-500">Loading rooms...</p>}
      {error && <p className="p-4 text-sm text-amber-300/90" role="alert">{failureText(error)}</p>}

      <div className="border-b border-white/5" data-testid="floors">
        <p className="flex items-center gap-2 px-4 pt-3 text-xs font-semibold text-slate-300"><Building2 size={13} /> Floors</p>
        {floors.data && floorList.length === 0 && <p className="px-4 py-2 text-xs text-slate-500">No floors yet.</p>}
        <ul className="divide-y divide-white/5">{floorList.map((f) => <FloorRow key={f.floor_id} floor={f} />)}</ul>
        <form className="flex flex-wrap items-end gap-2 px-4 py-3"
          onSubmit={(e) => { e.preventDefault(); if (newFloor.trim()) addFloor.mutate(); }}>
          <input className={`${INPUT} flex-1 basis-40`} value={newFloor} placeholder="New floor" aria-label="New floor name"
            onChange={(e) => setNewFloor(e.target.value)} />
          <input className={`${INPUT} basis-24 sm:w-24`} value={newLevel} inputMode="numeric" placeholder="Level"
            aria-label="New floor level" onChange={(e) => setNewLevel(e.target.value)} />
          <button type="submit" className={BTN} disabled={addFloor.isPending || !newFloor.trim()}><Plus size={14} /> Add floor</button>
        </form>
      </div>

      {groups.map((g) => (
        <div key={g.floor?.floor_id ?? 'none'} data-testid="area-group">
          <p className="px-4 pt-3 text-xs font-semibold text-slate-400">{g.floor ? g.floor.name : 'On no floor'}</p>
          {g.areas.length === 0 && <p className="px-4 py-2 text-xs text-slate-500">No rooms on this floor.</p>}
          <ul className="divide-y divide-white/5">{g.areas.map((a) => <AreaRow key={a.area_id} area={a} floors={floorList} groups={breakerGroups.data ?? []} />)}</ul>
        </div>
      ))}

      <AddRoomForm floors={floorList} className="border-t border-white/5 px-4 py-3" />
      <BreakerGroupsSection />
    </SetupSection>
  );
}
