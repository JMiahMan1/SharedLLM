import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Package, ThermometerSun, Trash2, Warehouse } from 'lucide-react';
import { useAuth } from '../../../context/AuthContext';
import { failureText } from '../../../lib/discoveredDevices';
import { api } from '../../../services/api';
import type { CuringEntry, CuringProfile } from '../../../types/api';
import { Problem, ToolHeader } from './parts';
import { card, field, quiet, strong } from './styles';

const UNITS = ['lbs', 'kg', 'heads', 'bulbs', 'pieces', 'bunches'] as const;

function todayIso(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(d.getTime())) return '';
  d.setDate(d.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function statusLabel(entry: CuringEntry): string {
  const s = entry.effective_status || entry.status;
  if (s === 'ready') return 'Ready to store';
  if (s === 'stored') return 'Stored';
  if (s === 'discarded') return 'Discarded';
  return 'Curing';
}

function statusClass(entry: CuringEntry): string {
  const s = entry.effective_status || entry.status;
  if (s === 'ready') return 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40';
  if (s === 'stored') return 'bg-sky-500/20 text-sky-200 border-sky-500/40';
  if (s === 'discarded') return 'bg-slate-500/20 text-slate-300 border-slate-500/40';
  return 'bg-amber-500/20 text-amber-200 border-amber-500/40';
}

export function CuringTrackerTool({ onBack }: { onBack: () => void }) {
  const { user } = useAuth();
  const isAdult = Boolean(user?.is_admin || ['mother', 'father', 'adult_child'].includes(user?.family_role ?? ''));
  const queryClient = useQueryClient();
  const view = useQuery({ queryKey: ['garden', 'curing'], queryFn: () => api.gardenListCuringEntries() });

  const profiles = view.data?.profiles ?? [];
  const [crop, setCrop] = useState('');
  const [quantity, setQuantity] = useState('1');
  const [unit, setUnit] = useState<string>('lbs');
  const [startDate, setStartDate] = useState(todayIso());
  const [targetDays, setTargetDays] = useState('14');
  const [location, setLocation] = useState('');
  const [conditions, setConditions] = useState('');

  const selectedProfile: CuringProfile | undefined = useMemo(() => {
    const needle = crop.trim().toLowerCase();
    if (!needle) return undefined;
    return profiles.find((p) => p.key === needle || p.label.toLowerCase() === needle);
  }, [crop, profiles]);

  const applyProfile = (p: CuringProfile) => {
    setCrop(p.label);
    setTargetDays(String(p.target_days));
    setConditions(p.conditions);
  };

  const readyDate = useMemo(() => {
    const days = Number(targetDays);
    if (!startDate || !Number.isFinite(days) || days < 1) return '';
    return addDays(startDate, Math.round(days));
  }, [startDate, targetDays]);

  const [notes, setNotes] = useState('');

  const create = useMutation({
    mutationFn: () => api.gardenCreateCuringEntry({
      crop: crop.trim(),
      quantity: Number(quantity) || 0,
      unit,
      start_date: startDate,
      target_days: Math.max(1, Math.round(Number(targetDays) || 14)),
      ready_date: readyDate || null,
      location: location.trim() || null,
      conditions: conditions.trim() || null,
      status: 'curing',
      notes: notes.trim() || null,
    }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['garden', 'curing'] });
      setCrop('');
      setQuantity('1');
      setLocation('');
      setNotes('');
    },
  });

  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<import('../../../types/api').CuringEntryIn> }) =>
      api.gardenPatchCuringEntry(id, body),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['garden', 'curing'] }); },
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.gardenDeleteCuringEntry(id),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['garden', 'curing'] }); },
  });

  const entries = view.data?.entries ?? [];

  return (
    <section className="space-y-4" aria-labelledby="curing-heading">
      <ToolHeader id="curing-heading" icon={Warehouse} tool="Root cellar" title="Curing tracker" onBack={onBack} />

      <div className={card}>
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-white">What's curing now</h3>
            <p className="mt-1 text-sm text-slate-300">Track garlic, onions, potatoes, squash and more until they are ready for storage.</p>
          </div>
          {view.data && (
            <p className="text-sm text-slate-300">{view.data.ready_count > 0 ? `${view.data.ready_count} ready` : `${view.data.count} curing`}</p>
          )}
        </div>

        {view.isPending && <p className="mt-3 text-sm text-slate-300" role="status">Loading...</p>}
        {view.isError && <div className="mt-3"><Problem error={view.error} retry={() => void view.refetch()} /></div>}

        {entries.length === 0 && !view.isPending && (
          <p className="mt-3 text-sm text-slate-400">Nothing curing right now. Add a batch below when you bring in a harvest.</p>
        )}

        {entries.length > 0 && (
          <ul className="mt-4 space-y-3">
            {entries.map((entry) => (
              <li key={entry.id} className="rounded-xl border border-white/10 bg-white/5 p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-base font-medium text-white">{entry.crop}{entry.quantity > 0 ? <span className="text-slate-300"> - {entry.quantity} {entry.unit}</span> : null}</p>
                    <p className="mt-1 text-sm text-slate-300">
                      Started {entry.start_date || '-'} - ready {entry.ready_date || '-'}
                      {typeof entry.days_left === 'number' && entry.status !== 'stored' && entry.status !== 'discarded' && (
                        <span> - {entry.days_left <= 0 ? 'ready now' : `${entry.days_left} day${entry.days_left === 1 ? '' : 's'} left`}</span>
                      )}
                    </p>
                    {(entry.location || entry.conditions) && (
                      <p className="mt-1 text-sm text-slate-400">{[entry.location, entry.conditions].filter(Boolean).join(' - ')}</p>
                    )}
                    {entry.notes && <p className="mt-1 text-sm text-slate-400">{entry.notes}</p>}
                  </div>
                  <span className={`inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-medium ${statusClass(entry)}`}>
                    {statusLabel(entry)}
                  </span>
                </div>
                {isAdult && entry.status !== 'stored' && entry.status !== 'discarded' && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {entry.status !== 'ready' && (entry.days_left ?? 1) <= 0 && (
                      <button type="button" className={quiet} onClick={() => patch.mutate({ id: entry.id, body: { status: 'ready' } })}>
                        <CheckCircle2 size={16} className="inline mr-1" />Mark ready
                      </button>
                    )}
                    <button type="button" className={quiet} onClick={() => patch.mutate({ id: entry.id, body: { status: 'stored' } })}>
                      <Package size={16} className="inline mr-1" />Moved to storage
                    </button>
                    <button type="button" className={quiet} onClick={() => patch.mutate({ id: entry.id, body: { status: 'discarded' } })}>
                      Discard
                    </button>
                    <button type="button" className={quiet} onClick={() => remove.mutate(entry.id)} aria-label={`Delete ${entry.crop}`}>
                      <Trash2 size={16} className="inline mr-1" />Delete
                    </button>
                  </div>
                )}
                {isAdult && (entry.status === 'stored' || entry.status === 'discarded') && (
                  <div className="mt-3">
                    <button type="button" className={quiet} onClick={() => remove.mutate(entry.id)} aria-label={`Delete ${entry.crop}`}>
                      <Trash2 size={16} className="inline mr-1" />Delete
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {isAdult && (
        <form
          className={card}
          onSubmit={(e) => {
            e.preventDefault();
            if (!crop.trim()) return;
            create.mutate();
          }}
        >
          <h3 className="flex items-center gap-2 text-base font-semibold text-white"><ThermometerSun size={18} className="text-purple-300" /> Add a curing batch</h3>
          <p className="mt-1 text-sm text-slate-300">Pick a crop to fill in typical days and conditions, then adjust for your space.</p>

          {profiles.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {profiles.map((p) => (
                <button key={p.key} type="button" className={selectedProfile?.key === p.key ? strong : quiet} onClick={() => applyProfile(p)}>
                  {p.label}
                </button>
              ))}
            </div>
          )}

          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <label className="text-sm text-slate-300">
              Crop
              <input className={`${field} mt-1 w-full`} value={crop} onChange={(e) => setCrop(e.target.value)} placeholder="Garlic" required />
            </label>
            <label className="text-sm text-slate-300">
              Location
              <input className={`${field} mt-1 w-full`} value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Garage rack" />
            </label>
            <label className="text-sm text-slate-300">
              Quantity
              <input className={`${field} mt-1 w-full`} inputMode="decimal" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
            </label>
            <label className="text-sm text-slate-300">
              Unit
              <select className={`${field} mt-1 w-full`} value={unit} onChange={(e) => setUnit(e.target.value)}>
                {UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
              </select>
            </label>
            <label className="text-sm text-slate-300">
              Started
              <input className={`${field} mt-1 w-full`} type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
            </label>
            <label className="text-sm text-slate-300">
              Cure days
              <input className={`${field} mt-1 w-full`} inputMode="numeric" value={targetDays} onChange={(e) => setTargetDays(e.target.value)} />
            </label>
          </div>

          <label className="mt-3 block text-sm text-slate-300">
            Conditions
            <input className={`${field} mt-1 w-full`} value={conditions} onChange={(e) => setConditions(e.target.value)} placeholder="Warm, dry, airy shade" />
          </label>
          <label className="mt-3 block text-sm text-slate-300">
            Notes
            <input className={`${field} mt-1 w-full`} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Optional notes" />
          </label>

          {readyDate && <p className="mt-3 text-sm text-slate-300">Ready around <span className="text-white font-medium">{readyDate}</span>.</p>}

          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button type="submit" className={strong} disabled={create.isPending || !crop.trim()}>
              {create.isPending ? 'Saving...' : 'Start tracking'}
            </button>
            {create.isError && <p className="text-sm text-rose-200" role="alert">{failureText(create.error)}</p>}
          </div>
        </form>
      )}
    </section>
  );
}
