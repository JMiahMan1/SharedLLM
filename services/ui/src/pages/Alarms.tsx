import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { AlarmClock, Pause, Pencil, Play, Plus, RotateCcw, Trash2, X } from 'lucide-react';
import { api } from '../services/api';
import type { TimerRecord } from '../types/api';
import { useAuth } from '../context/AuthContext';
import { ALARM_SOUNDS, EMOJI_PRESETS, unlockChime } from '../lib/chime';
import {
  listRingingAlarms,
  startRinging,
  stopRinging,
  subscribeRingingAlarms,
} from '../lib/ringingAlarms';

/**
 * The Mobile App's Alarms page: personal alarms/timers/reminders, household
 * alarms shared with the family, and alarms a parent set for a child's phone.
 *
 * Ring state is centralized in lib/ringingAlarms so the dashboard widget,
 * this page and any other surface never ring the same timer twice, and a
 * Stop on one surface silences the ring everywhere. (The Android-local
 * scheduler job rings outside the app via the system alarm service; see
 * docs/PUSH.md.)
 */

type AlarmType = 'alarm' | 'timer' | 'reminder';
type ScopeChoice = 'user' | 'household';
type Filter = 'all' | 'mine' | 'household' | 'kids';

const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'mine', label: 'Mine' },
  { id: 'household', label: 'Household' },
  { id: 'kids', label: 'For kids' },
];

const RECURRENCES: { value: string; label: string }[] = [
  { value: '', label: 'One-time' },
  { value: 'daily', label: 'Daily' },
  { value: 'weekdays', label: 'Weekdays' },
  { value: 'weekends', label: 'Weekends' },
  { value: 'weekly', label: 'Weekly' },
];

/** Which bucket a timer belongs to on this page. Someone else's personal
 *  alarms never reach the list (the backend hides them); a timer set *for*
 *  me by a parent shows under Mine, marked "For your device". */
function classify(t: TimerRecord, username?: string): Exclude<Filter, 'all'> {
  if (t.scope === 'household' || t.scope === 'family') return 'household';
  if (t.target_user && username && t.target_user !== username) return 'kids';
  return 'mine';
}

function deviceLabel(id: string | undefined | null, names: Map<string, string>): string {
  if (!id) return 'Phone';
  if (names.has(id)) return names.get(id)!;
  if (id === 'phone' || id === 'mobile' || id === 'apk') return 'Mobile App';
  if (id.startsWith('phone:')) {
    const member = id.slice('phone:'.length);
    return `${member}'s Phone`;
  }
  return id.startsWith('media_player.') ? id.replace('media_player.', '').replace(/_/g, ' ') : id;
}

function localWhen(expiresAt: string): string {
  const dt = new Date(expiresAt);
  return Number.isNaN(dt.getTime()) ? expiresAt : dt.toLocaleString([], {
    weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  });
}

function remainingLabel(expiresAt: string, now: number): string {
  const dt = new Date(expiresAt).getTime();
  if (Number.isNaN(dt)) return '';
  const diff = dt - now;
  if (diff <= 0) return 'now';
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'under a minute';
  if (mins < 60) return `in ${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `in ${hours}h ${mins % 60}m`;
  return `in ${Math.floor(hours / 24)}d ${hours % 24}h`;
}

/** The minimal timer shape the pause/resume/stop/reset actions need. */
interface ActionTimer {
  id?: string;
  title: string;
  type?: string;
}

interface FormState {
  type: AlarmType;
  title: string;
  when: string;
  recurrence: string;
  scope: ScopeChoice;
  forUser: string; // '' = me
  targets: string[];
  emoji: string;
  sound: string;
}

const EMPTY_FORM: FormState = {
  type: 'alarm', title: '', when: '', recurrence: '', scope: 'user', forUser: '', targets: [], emoji: '', sound: '',
};

/** Whether any already-selected target belongs to `member` (a phone:<member> id
 *  or that member's owned device). */
function deviceBelongsTo(targets: string[], member: string): boolean {
  return targets.some((d) => d === `phone:${member}` || d.endsWith(`:${member}`));
}

export default function Alarms() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<Filter>('all');
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [editing, setEditing] = useState<TimerRecord | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const alertedRef = useRef<Set<string>>(new Set());

  const isAdmin = Boolean(user?.is_admin);
  const canTargetOthers = isAdmin || user?.family_role === 'father' || user?.family_role === 'mother';

  const timersQuery = useQuery({
    queryKey: ['communication-timers'],
    queryFn: () => api.getTimers(),
    refetchInterval: 10_000,
  });
  const devicesQuery = useQuery({
    queryKey: ['communication-timer-devices'],
    queryFn: () => api.getTimerDevices(),
  });

  const timers = useMemo(() => (Array.isArray(timersQuery.data) ? timersQuery.data : []), [timersQuery.data]);
  const devices = useMemo(() => devicesQuery.data?.devices ?? [], [devicesQuery.data]);

  const deviceNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const d of devices) names.set(d.id, d.name);
    return names;
  }, [devices]);

  /** Members whose phone can be targeted (parents/admins only; the backend
   *  filters this list, so whatever arrives here is allowed). */
  const memberTargets = useMemo(
    () => devices.filter((d) => d.member && d.id.startsWith('phone:')),
    [devices],
  );

  const ringing = useSyncExternalStore(subscribeRingingAlarms, listRingingAlarms);

  // One tick per second: countdown labels and expiry detection.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  // Alarms that have come due ring here through the shared store: the chime
  // module itself is a singleton, so a ring already going from the dashboard
  // widget is never restarted or doubled.
  useEffect(() => {
    for (const t of timers) {
      if (t.type !== 'alarm' || !t.active || t.paused_at) continue;
      if (alertedRef.current.has(t.id)) continue;
      const when = new Date(t.expires_at).getTime();
      if (Number.isNaN(when) || when > now) continue;
      alertedRef.current.add(t.id);
      startRinging({
        id: t.id,
        title: t.title,
        type: t.type,
        sound: t.sound,
        emoji: t.emoji,
        scope: t.scope,
        targetUser: t.target_user ?? undefined,
        occurrence: t.expires_at,
      });
    }
  }, [timers, now]);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['communication-timers'] });
  };

  const createMutation = useMutation({
    mutationFn: (payload: Parameters<typeof api.createTimer>[0]) => api.createTimer(payload),
    onSuccess: async (res) => {
      if (res?.status === 'FAILURE') {
        toast.error(res.message || 'Could not set the alarm.');
        return;
      }
      if (editing) {
        // The backend has no update action: editing replaces the timer.
        await api.deleteTimer(editing.title, editing.type as 'timer' | 'alarm' | 'reminder', editing.id);
        setEditing(null);
      }
      setForm(EMPTY_FORM);
      setFormOpen(false);
      toast.success(res?.message || 'Alarm set.');
      invalidate();
    },
    onError: () => toast.error('Could not reach the alarm service.'),
  });

  const actionMutation = useMutation({
    mutationFn: (vars: { action: 'pause' | 'resume' | 'stop' | 'reset'; timer: ActionTimer }) =>
      api.timerAction(vars.action, {
        title: vars.timer.title,
        type: vars.timer.type as 'timer' | 'alarm' | 'reminder' | undefined,
        id: vars.timer.id,
      }),
    onSuccess: (res, vars) => {
      if (res?.status === 'FAILURE') {
        toast.error(res.message || 'That did not work.');
        return;
      }
      if (vars.action === 'stop' && vars.timer.id) stopRinging(vars.timer.id);
      toast.success(res?.message || 'Done.');
      invalidate();
    },
    onError: () => toast.error('Could not reach the alarm service.'),
  });

  const deleteMutation = useMutation({
    mutationFn: (timer: TimerRecord) => api.deleteTimer(timer.title, timer.type as 'timer' | 'alarm' | 'reminder', timer.id),
    onSuccess: (res) => {
      if (res?.status === 'FAILURE') {
        toast.error(res.message || 'Could not delete that alarm.');
        return;
      }
      toast.success('Deleted.');
      invalidate();
    },
    onError: () => toast.error('Could not reach the alarm service.'),
  });

  const buildPayload = (f: FormState): Parameters<typeof api.createTimer>[0] => {
    const payload: Parameters<typeof api.createTimer>[0] = {
      title: f.title.trim() || `${f.type[0].toUpperCase()}${f.type.slice(1)}`,
      type: f.type,
      duration_str: f.when.trim(),
      scope: f.scope,
    };
    if (f.recurrence) payload.recurrence = f.recurrence;
    if (f.emoji) payload.emoji = f.emoji;
    if (f.sound) payload.sound = f.sound;
    if (f.targets.length > 0) {
      payload.target_device = f.targets[0];
      if (f.targets.length > 1) payload.target_devices = f.targets.slice(1);
    }
    if (f.forUser) payload.target_user = f.forUser;
    return payload;
  };

  const submit = () => {
    unlockChime();
    createMutation.mutate(buildPayload(form));
  };

  const startEdit = (t: TimerRecord) => {
    setEditing(t);
    setForm({
      type: (t.type === 'alarm' || t.type === 'reminder' ? t.type : 'timer') as AlarmType,
      title: t.title,
      when: '',
      recurrence: t.recurrence || '',
      scope: t.scope === 'household' || t.scope === 'family' ? 'household' : 'user',
      forUser: t.target_user || '',
      targets: t.target_devices?.length ? t.target_devices : t.target_device ? [t.target_device] : [],
      emoji: t.emoji || '',
      sound: t.sound || '',
    });
    setFormOpen(true);
  };

  /** Snooze or extend a ringing alarm: stop this ring, set the same alarm again. */
  const snoozeRinging = (minutes: number) => {
    for (const r of ringing) {
      stopRinging(r.id);
      actionMutation.mutate({ action: 'stop', timer: { id: r.id, title: r.title, type: r.type } });
      createMutation.mutate({
        title: r.title,
        type: 'alarm',
        duration_str: `${minutes}m`,
        scope: r.scope === 'household' || r.scope === 'family' ? 'household' : 'user',
        ...(r.sound ? { sound: r.sound } : {}),
        ...(r.emoji ? { emoji: r.emoji } : {}),
        ...(r.targetUser ? { target_user: r.targetUser } : {}),
      });
    }
    alertedRef.current.clear();
  };

  const stopRingingAlarm = (id: string, title: string, type: string) => {
    stopRinging(id);
    actionMutation.mutate({ action: 'stop', timer: { id, title, type } });
    alertedRef.current.delete(id);
  };

  const visible = timers.filter((t) => filter === 'all' || classify(t, user?.username) === filter);

  const counts = useMemo(() => {
    const c = { mine: 0, household: 0, kids: 0 };
    for (const t of timers) c[classify(t, user?.username)] += 1;
    return c;
  }, [timers, user?.username]);

  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'local time';
  const phoneTargeted = form.targets.some((d) => d === 'phone' || d.startsWith('phone:'));

  return (
    <div className="space-y-5 pb-2 md:space-y-6" data-testid="alarms-page">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-black tracking-tighter text-white uppercase md:text-2xl">
            <AlarmClock className="size-6 shrink-0 text-orange-300" aria-hidden />
            Alarms
          </h1>
          <p className="mt-2 text-sm text-slate-400">
            Alarms, timers and reminders on your devices, the household&rsquo;s shared alarms, and alarms set for the kids.
            Times are {tz}.
          </p>
        </div>
        <button
          type="button"
          onClick={() => { setFormOpen((v) => !v); setEditing(null); setForm(EMPTY_FORM); }}
          className="glass-button flex min-h-11 shrink-0 items-center gap-1 px-4 py-3 text-[10px] font-black tracking-widest text-white uppercase"
          data-testid="alarms-new-button"
        >
          {formOpen ? <X className="size-4" aria-hidden /> : <Plus className="size-4" aria-hidden />}
          {formOpen ? 'Close' : 'New'}
        </button>
      </header>

      {ringing.length > 0 && (
        <section
          className="glass-panel border-2 border-orange-400/60 p-4 sm:p-6"
          data-testid="alarms-ringing-banner"
          role="alert"
          aria-live="assertive"
        >
          <h2 className="text-lg font-black text-orange-200">Ringing now</h2>
          <ul className="mt-2 space-y-3">
            {ringing.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2" data-testid={`alarms-ringing-${r.id}`}>
                <span className="text-base font-bold text-white">
                  {r.emoji ? `${r.emoji} ` : ''}{r.title}
                  {r.scope === 'household' || r.scope === 'family' ? ' (Household)' : ''}
                  {r.targetUser ? ` - For ${r.targetUser}` : ''}
                </span>
                <span className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => stopRingingAlarm(r.id, r.title, r.type)}
                    className="max-sm:min-h-11 rounded-lg border border-orange-300/50 bg-orange-400/20 px-3 py-2 text-xs font-bold text-orange-100"
                    aria-label={`Stop ${r.title}`}
                  >
                    Stop
                  </button>
                  <button
                    type="button"
                    onClick={() => snoozeRinging(5)}
                    className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs text-slate-200"
                    data-testid="alarms-snooze-5"
                  >
                    Snooze 5 min
                  </button>
                  <button
                    type="button"
                    onClick={() => snoozeRinging(1)}
                    className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs text-slate-200"
                    data-testid="alarms-plus-1"
                  >
                    +1 min
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {formOpen && (
        <section className="glass-panel space-y-4 p-4 sm:p-6" data-testid="alarms-form">
          <h2 className="text-lg font-bold text-white">
            {editing ? `Edit "${editing.title}"` : 'New alarm, timer or reminder'}
          </h2>

          <div className="flex flex-wrap gap-2">
            {(['alarm', 'timer', 'reminder'] as AlarmType[]).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setForm((f) => ({ ...f, type: t }))}
                aria-pressed={form.type === t}
                className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs font-bold capitalize ${
                  form.type === t ? 'border-orange-300/60 bg-orange-400/20 text-orange-100' : 'border-white/10 bg-white/5 text-slate-300'
                }`}
              >
                {t}
              </button>
            ))}
          </div>

          <label className="block text-sm text-slate-300">
            Title
            <input
              value={form.title}
              onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
              placeholder="Wake up, Pasta, School bus..."
              className="glass-input mt-1 min-h-11 w-full text-base sm:text-sm"
              aria-label="Title"
            />
          </label>

          <label className="block text-sm text-slate-300">
            Time or duration ({tz})
            <input
              value={form.when}
              onChange={(e) => setForm((f) => ({ ...f, when: e.target.value }))}
              placeholder="6:30am or 10m or 1h30m"
              className="glass-input mt-1 min-h-11 w-full text-base sm:text-sm"
              aria-label="Time or duration"
            />
          </label>

          <label className="block text-sm text-slate-300">
            Repeats
            <select
              value={form.recurrence}
              onChange={(e) => setForm((f) => ({ ...f, recurrence: e.target.value }))}
              className="glass-input mt-1 min-h-11 w-full text-base sm:text-sm"
              aria-label="Repeats"
            >
              {RECURRENCES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </select>
          </label>

          <div className="space-y-1">
            <span className="text-sm text-slate-300">Who it&rsquo;s for</span>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setForm((f) => ({ ...f, scope: 'user', forUser: '' }))}
                aria-pressed={form.scope === 'user' && !form.forUser}
                className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs font-bold ${
                  form.scope === 'user' && !form.forUser ? 'border-sky-300/60 bg-sky-400/20 text-sky-100' : 'border-white/10 bg-white/5 text-slate-300'
                }`}
              >
                Personal (my devices)
              </button>
              <button
                type="button"
                onClick={() => isAdmin && setForm((f) => ({ ...f, scope: 'household', forUser: '' }))}
                disabled={!isAdmin}
                aria-pressed={form.scope === 'household'}
                title={isAdmin ? 'Shared with every household member' : 'Only an admin can set household alarms.'}
                className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs font-bold ${
                  form.scope === 'household' ? 'border-emerald-300/60 bg-emerald-400/20 text-emerald-100' : 'border-white/10 bg-white/5 text-slate-300'
                } ${isAdmin ? '' : 'cursor-not-allowed opacity-50'}`}
                data-testid="alarms-scope-household"
              >
                Household (family)
              </button>
            </div>
            {!isAdmin && (
              <p className="text-xs text-slate-500">Only an admin can set household alarms; they ring on everyone&rsquo;s devices.</p>
            )}
            {form.scope === 'household' && isAdmin && (
              <p className="text-xs text-slate-400">Household alarms are shared: every member&rsquo;s phone and the selected devices are notified.</p>
            )}
          </div>

          {canTargetOthers && form.scope === 'user' && (
            <label className="block text-sm text-slate-300">
              For
              <select
                value={form.forUser}
                onChange={(e) => {
                  const member = e.target.value;
                  setForm((f) => ({
                    ...f,
                    forUser: member,
                    // Default the targets to the chosen member phone when switching.
                    targets: member && !deviceBelongsTo(f.targets, member)
                      ? [`phone:${member}`]
                      : f.targets,
                  }));
                }}
                className="glass-input mt-1 min-h-11 w-full text-base sm:text-sm"
                aria-label="For"
                data-testid="alarms-for-select"
              >
                <option value="">Me</option>
                {memberTargets.map((d) => (
                  <option key={d.id} value={d.member!}>
                    {d.member_name || d.member} ({d.is_minor ? 'child' : d.member_role || 'member'})
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="space-y-1">
            <span className="text-sm text-slate-300">Devices</span>
            <div className="flex flex-wrap gap-2">
              {devices.map((d) => {
                const selected = form.targets.includes(d.id);
                const allowed = !d.member || !form.forUser || d.member === form.forUser || d.id === 'phone';
                return (
                  <button
                    key={d.id}
                    type="button"
                    disabled={!allowed}
                    onClick={() => setForm((f) => ({
                      ...f,
                      targets: selected ? f.targets.filter((x) => x !== d.id) : [...f.targets, d.id],
                    }))}
                    aria-pressed={selected}
                    className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs ${
                      selected ? 'border-orange-300/60 bg-orange-400/20 text-orange-100' : 'border-white/10 bg-white/5 text-slate-300'
                    } ${allowed ? '' : 'cursor-not-allowed opacity-40'}`}
                  >
                    {d.name}
                    {d.member ? ` - ${d.member_name || d.member}` : ''}
                  </button>
                );
              })}
            </div>
            <p className="text-xs text-slate-500" data-testid="alarms-target-summary">
              {form.targets.length === 0
                ? 'No device picked: the alarm rings on your phone.'
                : `Rings on: ${form.targets.map((d) => deviceLabel(d, deviceNames)).join(', ')}.${phoneTargeted ? ' Your phone rings.' : ''}`}
            </p>
          </div>

          <div className="space-y-1">
            <span className="text-sm text-slate-300">Emoji</span>
            <div className="flex flex-wrap gap-1">
              {EMOJI_PRESETS.map((p) => (
                <button
                  key={p.emoji}
                  type="button"
                  onClick={() => setForm((f) => ({ ...f, emoji: f.emoji === p.emoji ? '' : p.emoji }))}
                  aria-pressed={form.emoji === p.emoji}
                  title={p.label}
                  className={`max-sm:min-h-11 rounded-lg border px-2 py-1 text-lg ${
                    form.emoji === p.emoji ? 'border-orange-300/60 bg-orange-400/20' : 'border-white/10 bg-white/5'
                  }`}
                >
                  {p.emoji}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-1">
            <span className="text-sm text-slate-300">Sound</span>
            <div className="flex flex-wrap gap-2">
              {ALARM_SOUNDS.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setForm((f) => ({ ...f, sound: f.sound === s.id ? '' : s.id }))}
                  aria-pressed={form.sound === s.id}
                  className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs ${
                    form.sound === s.id ? 'border-orange-300/60 bg-orange-400/20 text-orange-100' : 'border-white/10 bg-white/5 text-slate-300'
                  }`}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={submit}
              disabled={!form.when.trim() || createMutation.isPending}
              className="glass-button min-h-11 px-4 py-3 text-[10px] font-black tracking-widest text-white uppercase disabled:opacity-50"
              data-testid="alarms-save"
            >
              {editing ? 'Save changes' : form.type === 'alarm' ? 'Set alarm' : `Set ${form.type}`}
            </button>
            <button
              type="button"
              onClick={() => { setFormOpen(false); setEditing(null); setForm(EMPTY_FORM); }}
              className="glass-button min-h-11 px-4 py-3 text-[10px] font-black tracking-widest text-white uppercase"
            >
              Cancel
            </button>
          </div>
        </section>
      )}

      <nav className="flex flex-wrap gap-2" aria-label="Alarm filters">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            type="button"
            onClick={() => setFilter(f.id)}
            aria-pressed={filter === f.id}
            className={`max-sm:min-h-11 rounded-lg border px-3 py-2 text-xs font-bold ${
              filter === f.id ? 'border-orange-300/60 bg-orange-400/20 text-orange-100' : 'border-white/10 bg-white/5 text-slate-300'
            }`}
            data-testid={`alarms-filter-${f.id}`}
          >
            {f.label}
            {f.id === 'mine' && counts.mine > 0 ? ` (${counts.mine})` : ''}
            {f.id === 'household' && counts.household > 0 ? ` (${counts.household})` : ''}
            {f.id === 'kids' && counts.kids > 0 ? ` (${counts.kids})` : ''}
          </button>
        ))}
      </nav>

      {timersQuery.isLoading && <p className="text-sm text-slate-400">Loading alarms...</p>}
      {!timersQuery.isLoading && visible.length === 0 && (
        <p className="text-sm text-slate-400" data-testid="alarms-empty">
          Nothing here yet. Set an alarm, timer or reminder above.
        </p>
      )}

      <ul className="space-y-3" data-testid="alarms-list">
        {visible.map((t) => {
          const bucket = classify(t, user?.username);
          const paused = Boolean(t.paused_at) || !t.active;
          const isRinging = ringing.some((r) => r.id === t.id);
          const targets = t.target_devices?.length ? t.target_devices : t.target_device ? [t.target_device] : [];
          const forLabel = t.target_user
            ? t.target_user === user?.username
              ? 'For your device'
              : `For ${deviceNames.get(`phone:${t.target_user}`)?.replace("'s Phone (Mobile App)", '') || t.target_user}`
            : null;
          return (
            <li key={t.id} className="glass-panel p-4 sm:p-6" data-testid={`alarm-row-${t.id}`}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate text-base font-bold text-white">
                    {t.emoji ? `${t.emoji} ` : ''}{t.title}
                    {' '}
                    <span className="text-xs font-normal text-slate-400 capitalize">({t.type})</span>
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    {paused ? 'Paused - ' : ''}{localWhen(t.expires_at)}
                    {!paused && <span> - {remainingLabel(t.expires_at, now)}</span>}
                    {t.recurrence ? ` - repeats ${t.recurrence}` : ''}
                    {t.sound ? ` - 🔊 ${t.sound}` : ''}
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    {targets.length > 0 ? `📳 ${targets.map((d) => deviceLabel(d, deviceNames)).join(', ')}` : '📳 Mobile App'}
                    {t.scope === 'household' || t.scope === 'family' ? ' - Household' : ''}
                    {forLabel ? ` - ${forLabel}` : ''}
                    {(t.scope === 'household' || t.scope === 'family') && t.created_by ? ` - by ${t.created_by}` : ''}
                    {bucket === 'kids' && t.created_by ? ` - set by ${t.created_by}` : ''}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {!isRinging && (
                    <button
                      type="button"
                      onClick={() => actionMutation.mutate({ action: paused ? 'resume' : 'pause', timer: t })}
                      className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-slate-300"
                      aria-label={`${paused ? 'Resume' : 'Pause'} ${t.title}`}
                    >
                      {paused ? <Play className="size-3.5" aria-hidden /> : <Pause className="size-3.5" aria-hidden />}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => actionMutation.mutate({ action: 'reset', timer: t })}
                    className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-slate-300"
                    aria-label={`Reset ${t.title}`}
                  >
                    <RotateCcw className="size-3.5" aria-hidden />
                  </button>
                  {isRinging && (
                    <button
                      type="button"
                      onClick={() => stopRingingAlarm(t.id, t.title, t.type)}
                      className="max-sm:min-h-11 rounded-lg border border-orange-300/50 bg-orange-400/20 px-2.5 py-1 text-xs font-bold text-orange-100"
                      aria-label={`Stop ${t.title}`}
                    >
                      Stop
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => startEdit(t)}
                    className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-slate-300"
                    aria-label={`Edit ${t.title}`}
                  >
                    <Pencil className="size-3.5" aria-hidden />
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteMutation.mutate(t)}
                    className="max-sm:min-h-11 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-red-300"
                    aria-label={`Delete ${t.title}`}
                  >
                    <Trash2 className="size-3.5" aria-hidden />
                  </button>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
