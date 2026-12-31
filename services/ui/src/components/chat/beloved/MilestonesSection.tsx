import { useState, type FormEvent, type ReactNode } from 'react';
import { CalendarHeart, CheckCircle2, Heart, Loader2, Pencil, Plus, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../../services/api';
import { dayLabel, parseDay } from '../../../lib/beloved/dates';
import type {
  BelovedMilestone,
  BelovedMilestoneCreate,
  BelovedMilestoneUpdate,
  MilestoneType,
} from '../../../lib/beloved/studies';
import { Field } from './BelovedUi';
import { errorText } from '../privateChatModel';

const MILESTONE_TYPE_LABELS: Record<MilestoneType, string> = {
  anniversary: 'Anniversary',
  engagement: 'Engagement',
  first_date: 'First date',
  first_kiss: 'First kiss',
  wedding: 'Wedding',
  birth: 'Birth',
  adoption: 'Adoption',
  baptism: 'Baptism',
  dedication: 'Dedication',
  home_purchase: 'Home purchase',
  move: 'Move',
  job_change: 'Job change',
  graduation: 'Graduation',
  recovery: 'Recovery',
  other: 'Other',
};

const MILESTONE_TYPE_ICONS: Record<MilestoneType, ReactNode> = {
  anniversary: <Heart size={16} className="shrink-0 text-rose-400" />,
  engagement: <Heart size={16} className="shrink-0 text-amber-400" />,
  first_date: <CalendarHeart size={16} className="shrink-0 text-rose-300" />,
  first_kiss: <Heart size={16} className="shrink-0 text-pink-400" />,
  wedding: <Heart size={16} className="shrink-0 text-rose-500" />,
  birth: <Heart size={16} className="shrink-0 text-emerald-400" />,
  adoption: <Heart size={16} className="shrink-0 text-blue-400" />,
  baptism: <Heart size={16} className="shrink-0 text-sky-400" />,
  dedication: <Heart size={16} className="shrink-0 text-violet-400" />,
  home_purchase: <Heart size={16} className="shrink-0 text-amber-400" />,
  move: <Heart size={16} className="shrink-0 text-slate-400" />,
  job_change: <Heart size={16} className="shrink-0 text-indigo-400" />,
  graduation: <Heart size={16} className="shrink-0 text-yellow-400" />,
  recovery: <Heart size={16} className="shrink-0 text-emerald-400" />,
  other: <CalendarHeart size={16} className="shrink-0 text-slate-400" />,
};

function typeLabel(type: MilestoneType): string {
  return MILESTONE_TYPE_LABELS[type] ?? type;
}

function typeIcon(type: MilestoneType): ReactNode {
  return MILESTONE_TYPE_ICONS[type] ?? <CalendarHeart size={16} className="shrink-0 text-slate-400" />;
}

function countdownParts(daysUntil: number | undefined): { value: string; unit: string } {
  if (daysUntil === undefined) return { value: '-', unit: '' };
  if (daysUntil === 0) return { value: 'Today', unit: '' };
  const abs = Math.abs(daysUntil);
  const value = abs > 999 ? '999+' : String(abs);
  if (daysUntil > 0) {
    return { value, unit: abs === 1 ? 'day' : 'days' };
  }
  return { value, unit: abs === 1 ? 'day ago' : 'days ago' };
}

export function MilestonesSection({ token }: { token: string }) {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<BelovedMilestone | null>(null);
  const [name, setName] = useState('');
  const [date, setDate] = useState('');
  const [type, setType] = useState<MilestoneType>('other');
  const [years, setYears] = useState('');
  const [description, setDescription] = useState('');

  const { data, isLoading, error } = useQuery({
    queryKey: ['beloved-milestones', token],
    queryFn: () => api.getBelovedMilestones(token),
    staleTime: 30_000,
  });

  const resetForm = () => {
    setName('');
    setDate('');
    setType('other');
    setYears('');
    setDescription('');
    setShowForm(false);
    setEditing(null);
  };

  const createMutation = useMutation({
    mutationFn: (body: BelovedMilestoneCreate) => api.addBelovedMilestone(token, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['beloved-milestones', token] });
      toast.success('Milestone added');
      resetForm();
    },
    onError: (err) => toast.error(errorText(err, 'Could not add milestone')),
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: BelovedMilestoneUpdate }) =>
      api.updateBelovedMilestone(token, id, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['beloved-milestones', token] });
      toast.success('Milestone updated');
      resetForm();
    },
    onError: (err) => toast.error(errorText(err, 'Could not update milestone')),
  });

  const toggleCelebratedMutation = useMutation({
    mutationFn: ({ id, celebrated }: { id: string; celebrated: boolean }) =>
      api.updateBelovedMilestone(token, id, { celebrated }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['beloved-milestones', token] });
    },
    onError: (err) => toast.error(errorText(err, 'Could not update milestone')),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteBelovedMilestone(token, id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['beloved-milestones', token] });
      toast.success('Milestone removed');
    },
    onError: (err) => toast.error(errorText(err, 'Could not remove milestone')),
  });

  const isSubmitting = createMutation.isPending || updateMutation.isPending;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !date) return;

    const parsedYears = years.trim() !== '' && Number.isFinite(Number(years)) ? Math.max(0, Math.floor(Number(years))) : null;

    if (editing) {
      const body: BelovedMilestoneUpdate = {
        title: name.trim().slice(0, 120),
        date,
        type,
        years: parsedYears,
        description: description.trim().slice(0, 500),
      };
      updateMutation.mutate({ id: editing.id, body });
    } else {
      const body: BelovedMilestoneCreate = {
        title: name.trim().slice(0, 120),
        date,
        type,
        years: parsedYears,
        description: description.trim().slice(0, 500) || undefined,
      };
      createMutation.mutate(body);
    }
  };

  const startEdit = (ms: BelovedMilestone) => {
    setEditing(ms);
    setName(ms.title);
    setDate(ms.date);
    setType(ms.type);
    setYears(ms.years != null ? String(ms.years) : '');
    setDescription(ms.description ?? '');
    setShowForm(true);
  };

  const milestones = data?.milestones ?? [];
  const upcoming = milestones.filter((ms) => !ms.is_past);
  const past = milestones.filter((ms) => ms.is_past);

  if (isLoading) {
    return (
      <p className="flex items-center justify-center gap-2 py-10 text-sm text-slate-400">
        <Loader2 size={16} className="animate-spin" /> Loading milestones...
      </p>
    );
  }
  if (error) {
    return (
      <p className="rounded-2xl border border-amber-400/20 bg-amber-500/10 p-4 text-sm text-[var(--site-accent-text)]" role="alert">
        Could not load milestones.
      </p>
    );
  }

  const renderMilestone = (ms: BelovedMilestone) => {
    const badge = countdownParts(ms.days_until);
    const parsed = parseDay(ms.date);
    return (
      <li
        key={ms.id}
        className={`flex min-w-0 items-center gap-3 rounded-2xl p-3 ${
          ms.is_today
            ? 'border border-rose-400/30 bg-rose-500/15'
            : ms.is_past
              ? 'border border-white/5 bg-white/[0.02] opacity-75'
              : 'border border-rose-300/10 bg-white/[0.04]'
        }`}
        data-testid="beloved-milestone"
      >
        <span className="flex h-12 w-14 shrink-0 flex-col items-center justify-center rounded-xl bg-rose-500/15 px-1 text-center leading-tight text-rose-100">
          <span className="text-sm font-bold tabular-nums">{badge.value}</span>
          {badge.unit && <span className="text-xs">{badge.unit}</span>}
        </span>
        <span className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="break-words font-semibold text-white">{ms.title}</span>
            {ms.years != null && ms.years > 0 && (
              <span className="text-xs text-[var(--site-text-muted)]">({ms.years} {ms.years === 1 ? 'year' : 'years'})</span>
            )}
            {typeIcon(ms.type)}
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-slate-400">
            <span className="min-w-0 break-words">
              {typeLabel(ms.type)} | {parsed ? dayLabel(parsed) : ms.date}
            </span>
            {ms.description && (
              <span className="min-w-0 break-words text-slate-400">&ldquo;{ms.description}&rdquo;</span>
            )}
          </div>
        </span>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => toggleCelebratedMutation.mutate({ id: ms.id, celebrated: !ms.celebrated })}
            aria-label={ms.celebrated ? `Mark ${ms.title} uncelebrated` : `Mark ${ms.title} celebrated`}
            aria-pressed={ms.celebrated}
            disabled={toggleCelebratedMutation.isPending}
            className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl hover:bg-white/10 ${
              ms.celebrated ? 'text-emerald-400' : 'text-slate-500'
            }`}
            data-testid="beloved-milestone-celebrated"
          >
            <CheckCircle2 size={16} />
          </button>
          <button
            type="button"
            onClick={() => startEdit(ms)}
            aria-label={`Edit ${ms.title}`}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-400 hover:bg-white/10"
            data-testid="beloved-milestone-edit"
          >
            <Pencil size={16} />
          </button>
          <button
            type="button"
            onClick={() => deleteMutation.mutate(ms.id)}
            aria-label={`Remove ${ms.title}`}
            disabled={deleteMutation.isPending}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-400 hover:bg-white/10"
            data-testid="beloved-milestone-delete"
          >
            <Trash2 size={16} />
          </button>
        </div>
      </li>
    );
  };

  return (
    <div className="space-y-4" data-testid="beloved-milestones">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="font-serif text-base font-semibold text-rose-100">Anniversary &amp; milestone timeline</h3>
        {!showForm && !editing && (
          <button
            type="button"
            onClick={() => setShowForm(true)}
            className="flex h-11 min-w-0 items-center gap-1.5 rounded-xl bg-[var(--site-accent)] px-3 text-sm font-semibold text-[var(--site-on-accent)]"
            data-testid="beloved-milestone-add-btn"
          >
            <Plus size={15} /> Add milestone
          </button>
        )}
      </div>

      {(showForm || editing) && (
        <form
          onSubmit={handleSubmit}
          className="space-y-3 rounded-2xl border border-white/10 bg-white/[0.03] p-3"
          data-testid="beloved-milestone-form"
        >
          <p className="text-sm font-semibold text-rose-100">
            {editing ? 'Edit milestone' : 'Add a milestone'}
          </p>
          <Field label="Title">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={120}
              placeholder="Our 10th anniversary"
              data-testid="beloved-milestone-name"
              className="glass-input min-h-11 w-full text-base sm:text-sm"
            />
          </Field>
          <Field label="Date">
            <input
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              data-testid="beloved-milestone-date"
              className="glass-input min-h-11 w-full text-base sm:text-sm"
            />
          </Field>
          <Field label="Type">
            <select
              value={type}
              onChange={(e) => setType(e.target.value as MilestoneType)}
              data-testid="beloved-milestone-type"
              className="glass-input min-h-11 w-full text-base sm:text-sm"
            >
              {Object.entries(MILESTONE_TYPE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </Field>
          <Field label="Years (optional)">
            <input
              type="number"
              value={years}
              onChange={(e) => setYears(e.target.value)}
              min={0}
              max={200}
              placeholder="10"
              data-testid="beloved-milestone-years"
              className="glass-input min-h-11 w-full text-base sm:text-sm"
            />
          </Field>
          <Field label="Description (optional)">
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              maxLength={500}
              rows={2}
              placeholder="A note about this milestone..."
              data-testid="beloved-milestone-description"
              className="glass-input min-h-11 w-full resize-y text-base sm:text-sm"
            />
          </Field>
          <div className="flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={isSubmitting || !name.trim() || !date}
              data-testid="beloved-milestone-submit"
              className={`flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl px-3 text-sm font-semibold ${
                isSubmitting ? 'bg-white/10 text-slate-400' : 'bg-[var(--site-accent)] text-[var(--site-on-accent)]'
              }`}
            >
              {isSubmitting ? <Loader2 size={15} className="animate-spin" /> : <Plus size={15} />}
              {editing ? 'Save changes' : 'Add milestone'}
            </button>
            <button
              type="button"
              onClick={resetForm}
              disabled={isSubmitting}
              data-testid="beloved-milestone-cancel"
              className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-white/[0.07] px-3 text-sm font-semibold text-slate-100 disabled:opacity-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {milestones.length === 0 && !showForm && !editing && (
        <p className="py-6 text-center text-sm text-slate-400">
          No milestones yet. Add your first one above.
        </p>
      )}

      {upcoming.length > 0 && (
        <div className="space-y-2" data-testid="beloved-milestones-upcoming">
          <p className="text-xs font-semibold uppercase tracking-wide text-rose-200/80">Coming up</p>
          <ul className="space-y-2">{upcoming.map(renderMilestone)}</ul>
        </div>
      )}

      {past.length > 0 && (
        <div className="space-y-2" data-testid="beloved-milestones-past">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Remembered</p>
          <ul className="space-y-2">{past.map(renderMilestone)}</ul>
        </div>
      )}

      {milestones.length > 0 && (
        <p className="flex items-start gap-2 text-xs text-slate-400">
          <CalendarHeart size={14} className="mt-0.5 shrink-0" aria-hidden />
          Milestones are shared with your spouse in chronological order.
        </p>
      )}
    </div>
  );
}
