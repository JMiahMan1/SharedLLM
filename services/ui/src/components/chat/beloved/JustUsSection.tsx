import { useRef, useState, type FormEvent } from 'react';
import { BellRing, Check, ChevronLeft, ChevronRight, Heart, Loader2, Pencil, Sparkles, Trash2, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { dayLabel, dayNumber, formatDay, longDayLabel, parseDay, type Ymd } from '../../../lib/beloved/dates';
import {
  EVENING_IDEAS,
  NUDGE_CHOICES,
  PRIVATE_REMINDER,
  addMonths,
  countIn,
  daysSince,
  eveningIdea,
  marksOn,
  monthGrid,
  openPlans,
  togetherFromPlan,
} from '../../../lib/beloved/justus';
import { dateIdea } from '../../../lib/beloved/content';
import type { Opened, PlanRecord, TogetherRecord } from '../../../lib/beloved/records';
import type { ReminderState } from '../../../plugins/belovedReminders';
import { errorText } from '../privateChatModel';
import { wantsNightSky } from '../../../lib/beloved/sky';
import { Card, Field } from './BelovedUi';
import { BelovedWeather } from './BelovedWeather';
import type { BelovedData } from './useBeloved';

function planTitle(idea: string | undefined): string | undefined {
  return eveningIdea(idea)?.title ?? dateIdea(idea ?? '')?.title;
}

const button = 'flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3 text-sm font-semibold disabled:opacity-50';
const primary = `${button} bg-[var(--site-accent)] text-[var(--site-on-accent)]`;
const quiet = `${button} bg-white/[0.07] text-[var(--site-text)] hover:bg-white/[0.12]`;
const WEEKDAYS = ['S', 'M', 'T', 'W', 'T', 'F', 'S'];
const LONG_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** One soft sentence for how long since the last marked day. */
function sincePhrase(since: number | null): string {
  if (since === null) return 'No moments marked yet. Tap a day to add one.';
  if (since === 0) return 'You marked a moment together today.';
  if (since === 1) return 'You marked a moment together yesterday.';
  return `It has been ${since} days since you last marked a moment together.`;
}

/**
 * "Just us": the couple's own calendar. Days they marked, evenings planned, and
 * how long since the last one. Only on this tab: Beloved's home page, the
 * chat bar's heart and every notice and reminder say nothing about it.
 */
export function JustUsSection({
  data,
  today,
  nudge,
  onNudge,
  reminders,
  onConfirm,
}: {
  data: BelovedData;
  today: Ymd;
  nudge: number;
  onNudge: (days: number) => void;
  reminders: ReminderState | null;
  onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [month, setMonth] = useState({ y: today.y, m: today.m });
  const [selected, setSelected] = useState(formatDay(today));
  const [note, setNote] = useState('');
  const [planDay, setPlanDay] = useState('');
  const [planTime, setPlanTime] = useState('');
  const [planIdea, setPlanIdea] = useState<string | undefined>();
  const [planNote, setPlanNote] = useState('');
  /** The mark whose note is being edited, and the text so far. */
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [showCounts, setShowCounts] = useState(false);
  const [showPlanSheet, setShowPlanSheet] = useState(false);
  const swipe = useRef<number | null>(null);
  const todayKey = formatDay(today);
  const since = daysSince(data.view, today);
  const plans = openPlans(data.view);
  const weeks = monthGrid(data.view, month.y, month.m, today);
  const spouseName = data.spouse?.display_name ?? 'your spouse';
  const selectedDay = parseDay(selected);
  const selectedPast = selectedDay ? dayNumber(selectedDay) <= dayNumber(today) : false;
  const onSelected = marksOn(data.view, selected);
  const marksToday = marksOn(data.view, todayKey).length;
  const plansOnSelected = plans.filter((p) => p.record.day === selected);

  const run = async (job: () => Promise<void>, failure: string) => {
    setBusy(true);
    try {
      await job();
    } catch (error) {
      toast.error(errorText(error, failure));
    } finally {
      setBusy(false);
    }
  };

  const mark = (day: string, text = '') =>
    run(async () => {
      await data.save('together', { b: 'together', day, ...(text.trim() ? { note: text.trim().slice(0, 1000) } : {}) });
      setNote('');
      onConfirm?.({ text: 'Marked', tone: 'quiet' });
    }, 'Could not save');

  const plan = (event: FormEvent) => {
    event.preventDefault();
    if (!parseDay(planDay)) return;
    void run(async () => {
      const record: PlanRecord = { b: 'plan', day: planDay };
      if (planTime) record.time = planTime;
      if (planIdea) record.idea = planIdea;
      if (planNote.trim()) record.note = planNote.trim().slice(0, 1000);
      await data.save('plan', record, { notify: true });
      setPlanDay('');
      setPlanTime('');
      setPlanIdea(undefined);
      setPlanNote('');
      setShowPlanSheet(false);
      onConfirm?.({ text: `Planned. ${spouseName} will see it here.`, tone: 'love' });
    }, 'Could not save the plan');
  };

  const finish = (p: Opened<PlanRecord>) =>
    run(async () => {
      await data.save('plan', { ...p.record, doneAt: Math.floor(Date.now() / 1000) }, { id: p.id, notify: true });
      if (!data.view.together.some((t) => t.record.day === p.record.day)) await data.save('together', togetherFromPlan(p.record));
      onConfirm?.({ text: 'Marked', tone: 'quiet' });
    }, 'Could not save');

  const saveNote = (t: Opened<TogetherRecord>, text: string) =>
    run(async () => {
      const trimmed = text.trim().slice(0, 1000);
      const record: TogetherRecord = { b: 'together', day: t.record.day };
      if (trimmed) record.note = trimmed;
      await data.save('together', record, { id: t.id });
      setEditing(null);
      onConfirm?.({ text: 'Saved', tone: 'quiet' });
    }, 'Could not save');

  const cancel = (p: Opened<PlanRecord>) => run(() => data.remove('plan', p.id), 'Could not cancel it');

  const step = (delta: number) => setMonth((current) => addMonths(current, delta));

  return (
    <div className="space-y-4" data-testid="beloved-justus">
      <Card testId="justus-since">
        <span className="text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">Close to each other</span>
        <p className="mt-2 text-base leading-relaxed text-[var(--site-text)]" data-testid="justus-since-days">
          {sincePhrase(since)}
        </p>
        <button
          type="button"
          onClick={() => setShowCounts((v) => !v)}
          className="mt-3 min-h-11 rounded-xl px-1 text-sm font-medium text-[var(--site-text-muted)] underline decoration-rose-300/30 underline-offset-2 hover:text-[var(--site-text)]"
          aria-expanded={showCounts}
          aria-controls="justus-counts"
          data-testid="justus-counts-toggle"
        >
          {showCounts ? 'Hide counts' : 'See month and year counts'}
        </button>
        {showCounts && (
          <p id="justus-counts" className="mt-1 text-sm text-[var(--site-text-muted)]" data-testid="justus-counts">
            This month: {countIn(data.view, today, today.y, today.m)} | This year: {countIn(data.view, today, today.y)}
          </p>
        )}
      </Card>

      {/* A day can be marked more than once, so this stays open after the first. */}
      <button
        type="button"
        disabled={busy}
        onClick={() => void mark(todayKey)}
        data-testid="justus-today"
        className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-[var(--site-accent)] px-4 text-base font-semibold text-[var(--site-on-accent)] disabled:opacity-60"
      >
        <Heart size={20} className="fill-white" aria-hidden />
        {marksToday ? 'Mark today again' : 'We were together'}
      </button>
      {marksToday > 0 && (
        <p className="-mt-2 text-center text-xs text-[var(--site-text-muted)]" data-testid="justus-today-count">
          Today is marked{marksToday > 1 ? ` ${marksToday} times` : ''}
        </p>
      )}

      <section aria-label="Our calendar" className="rounded-2xl border border-indigo-300/10 bg-white/[0.03] p-2" data-testid="justus-calendar">
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => step(-1)} aria-label="Previous month" data-testid="justus-prev"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[var(--site-text)] hover:bg-white/10">
            <ChevronLeft size={18} />
          </button>
          <h3 className="min-w-0 flex-1 truncate text-center font-serif text-base font-semibold text-[var(--site-text)]" data-testid="justus-month">
            {LONG_MONTHS[month.m - 1]} {month.y}
          </h3>
          <button type="button" onClick={() => step(1)} aria-label="Next month" data-testid="justus-next"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[var(--site-text)] hover:bg-white/10">
            <ChevronRight size={18} />
          </button>
        </div>
        <div
          className="mt-1 touch-pan-y"
          onTouchStart={(e) => {
            swipe.current = e.touches[0]?.clientX ?? null;
          }}
          onTouchEnd={(e) => {
            const start = swipe.current;
            swipe.current = null;
            const end = e.changedTouches[0]?.clientX;
            if (start === null || end === undefined || Math.abs(end - start) < 50) return;
            step(end < start ? 1 : -1);
          }}
        >
          <div className="grid grid-cols-7 text-center text-[11px] font-semibold text-[var(--site-text-muted)]" aria-hidden>
            {WEEKDAYS.map((d, i) => <span key={i}>{d}</span>)}
          </div>
          <div className="grid grid-cols-7 gap-0.5" role="grid">
            {weeks.flat().map((cell, i) =>
              cell ? (
                <button
                  key={cell.key}
                  type="button"
                  onClick={() => setSelected(cell.key)}
                  aria-pressed={selected === cell.key}
                  aria-label={`${dayLabel(cell.day)}${cell.marks > 1 ? `, marked ${cell.marks} times` : cell.marked ? ', marked' : ''}${cell.planned ? ', planned' : ''}`}
                  data-testid="justus-day"
                  data-day={cell.key}
                  data-marked={cell.marked || undefined}
                  data-marks={cell.marks || undefined}
                  data-planned={cell.planned || undefined}
                  className={`relative flex min-h-11 min-w-0 flex-col items-center justify-center rounded-lg text-sm tabular-nums ${
                    selected === cell.key ? 'bg-indigo-500/30 text-white' : cell.today ? 'text-[var(--site-text)] ring-1 ring-indigo-300/50' : 'text-[var(--site-text)] hover:bg-white/5'
                  } ${cell.planned ? 'outline outline-1 -outline-offset-2 outline-amber-200/70' : ''}`}
                >
                  <span>{cell.day.d}</span>
                  <span className="mt-0.5 flex h-3 items-center gap-0.5" aria-hidden>
                    {cell.marks === 1 && <Heart size={9} className="fill-rose-400 text-rose-400" />}
                    {cell.marks > 1 && (
                      <span className="flex items-center gap-px text-[9px] font-semibold leading-none text-rose-300" data-testid="justus-day-marks">
                        <Heart size={9} className="fill-rose-400 text-rose-400" />
                        {cell.marks}
                      </span>
                    )}
                    {cell.planned && <span className="inline-block h-1.5 w-1.5 rounded-full bg-amber-500" data-testid="justus-day-planned-dot" />}
                  </span>
                </button>
              ) : (
                <span key={`pad${i}`} aria-hidden />
              ),
            )}
          </div>
        </div>
        <p className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[11px] text-[var(--site-text-muted)]">
          <span className="flex items-center gap-1"><Heart size={9} className="fill-rose-400 text-rose-400" aria-hidden /> marked</span>
          <span className="flex items-center gap-1"><span className="inline-block h-3 w-3 rounded-sm border border-amber-500" aria-hidden /><span className="inline-block h-1.5 w-1.5 rounded-full bg-amber-500" aria-hidden /> planned</span>
        </p>
      </section>

      {selectedDay && (
        <Card testId="justus-selected">
          <span className="text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">
            {longDayLabel(selectedDay)}
            {onSelected.length > 1 && <span className="ml-1 normal-case text-rose-200" data-testid="justus-selected-count">| marked {onSelected.length} times</span>}
          </span>
          {dayNumber(selectedDay) >= dayNumber(today) && <BelovedWeather day={selectedDay} night />}
          <ul className="mt-1 space-y-1.5">
            {onSelected.map((t) => (
              <li key={t.id} className="flex min-w-0 items-start gap-2 text-sm text-[var(--site-text)]" data-testid="justus-entry">
                <Heart size={14} className="mt-1 shrink-0 fill-rose-400 text-rose-400" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block text-xs text-[var(--site-text-muted)]">{t.own ? 'You marked it' : `${t.byName} marked it`}</span>
                  {editing?.id === t.id ? (
                    <span className="mt-1 flex min-w-0 flex-wrap gap-2">
                      <input value={editing.text} onChange={(e) => setEditing({ id: t.id, text: e.target.value })} maxLength={1000}
                        aria-label="Edit the note" data-testid="justus-entry-note" autoFocus
                        className="glass-input min-h-11 min-w-0 flex-1 basis-40 text-base sm:text-sm" />
                      <button type="button" disabled={busy} onClick={() => void saveNote(t, editing.text)} data-testid="justus-entry-save" className={quiet}>
                        <Check size={14} aria-hidden /> Save
                      </button>
                      <button type="button" onClick={() => setEditing(null)} data-testid="justus-entry-cancel" className={quiet}>
                        <X size={14} aria-hidden /> Cancel
                      </button>
                    </span>
                  ) : (
                    t.record.note && <span className="block whitespace-pre-wrap break-words">{t.record.note}</span>
                  )}
                </span>
                {t.own && editing?.id !== t.id && (
                  <>
                    <button type="button" aria-label="Edit the note" disabled={busy} data-testid="justus-entry-edit"
                      onClick={() => setEditing({ id: t.id, text: t.record.note ?? '' })}
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[var(--site-text-muted)] hover:bg-white/10">
                      <Pencil size={15} />
                    </button>
                    <button type="button" aria-label="Remove this" disabled={busy} data-testid="justus-entry-delete"
                      onClick={() => void run(() => data.remove('together', t.id), 'Could not remove it')}
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[var(--site-text-muted)] hover:bg-white/10">
                      <Trash2 size={15} />
                    </button>
                  </>
                )}
              </li>
            ))}
            {plansOnSelected.map((p) => {
              const title = planTitle(p.record.idea) ?? p.record.note ?? 'an evening for the two of you';
              return <li key={p.id} className="text-sm text-rose-100">Planned: {title}</li>;
            })}
            {!onSelected.length && !plansOnSelected.length && <li className="text-sm text-[var(--site-text-muted)]">Nothing on this day.</li>}
          </ul>
          {selectedPast ? (
            <div className="mt-3 space-y-2">
              <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} placeholder="A private note (optional)"
                aria-label="A private note" data-testid="justus-note" className="glass-input min-h-11 w-full text-base sm:text-sm" />
              <button type="button" disabled={busy} onClick={() => void mark(selected, note)} data-testid="justus-mark" className={`${quiet} w-full`}>
                <Check size={15} aria-hidden /> {onSelected.length ? 'Mark this day again' : 'Mark this day'}
              </button>
            </div>
          ) : (
            <button type="button" onClick={() => { setPlanDay(selected); setShowPlanSheet(true); }} data-testid="justus-plan-this" className={`${quiet} mt-3 w-full`}>
              Plan this day
            </button>
          )}
        </Card>
      )}

      <section>
        <div className="mb-2 mt-1 flex items-center justify-between gap-2">
          <h3 className="font-serif text-base font-semibold text-[var(--site-text)]">Planned</h3>
          {plans.length > 0 && (
            <button type="button" onClick={() => setShowPlanSheet(true)} data-testid="justus-plan-open" className="min-h-11 rounded-xl px-2 text-sm font-semibold text-[var(--site-accent-text)] hover:bg-white/5">
              Plan an evening
            </button>
          )}
        </div>
        <ul className="space-y-2">
          {plans.map((p) => {
            const day = parseDay(p.record.day) as Ymd;
            const due = dayNumber(day) <= dayNumber(today);
            const title = planTitle(p.record.idea) ?? p.record.note ?? 'An evening for the two of you';
            const showNote = p.record.note && title !== p.record.note;
            return (
              <li key={p.id} className="rounded-2xl border border-rose-300/15 bg-rose-500/[0.07] p-3" data-testid="justus-plan">
                <span className="block break-words font-semibold text-[var(--site-text)]">{title}</span>
                <span className="block text-xs text-[var(--site-text-muted)]">
                  {dayLabel(day)}{p.record.time ? ` at ${p.record.time}` : ''} | {p.own ? 'You planned it' : `${p.byName} planned it`}
                </span>
                <BelovedWeather day={day} night={wantsNightSky(p.record.time, p.record.idea)} />
                {showNote && <span className="mt-1 block whitespace-pre-wrap break-words text-sm text-[var(--site-text)]">{p.record.note}</span>}
                <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" disabled={busy || !due} onClick={() => void finish(p)} data-testid="justus-plan-done" className={quiet}>
                    <Check size={14} aria-hidden /> Done
                  </button>
                  <button type="button" disabled={busy} onClick={() => void cancel(p)} data-testid="justus-plan-cancel" className={quiet}>
                    <X size={14} aria-hidden /> Cancel
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
        {!plans.length && (
          <div className="rounded-2xl border border-rose-300/15 bg-[var(--ht-surface)] p-5 text-center" data-testid="justus-empty">
            <Sparkles size={48} className="mx-auto text-rose-300/50" aria-hidden />
            <p className="mt-3 font-serif text-lg text-[var(--site-text)]">Nothing planned yet</p>
            <p className="mt-1 text-sm text-[var(--site-text-muted)]">Choose a day and make a little room for each other.</p>
            <button type="button" onClick={() => setShowPlanSheet(true)} data-testid="justus-plan-open" className="mt-4 inline-flex min-h-11 items-center justify-center gap-2 rounded-2xl bg-[var(--site-accent)] px-5 text-sm font-semibold text-[var(--site-on-accent)]">
              <Heart size={15} aria-hidden /> Plan an evening
            </button>
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-rose-300/10 bg-white/[0.03] p-3" data-testid="justus-reminder">
        <label className="flex min-h-11 flex-wrap items-center gap-2 text-sm text-[var(--site-text)]">
          <BellRing size={15} className="shrink-0" aria-hidden />
          <span className="min-w-0 flex-1">Remind me after</span>
          <select value={nudge} onChange={(e) => onNudge(Number(e.target.value))} data-testid="justus-nudge"
            className="glass-input min-h-11 text-base sm:text-sm">
            {NUDGE_CHOICES.map((d) => <option key={d} value={d}>{d ? `${d} days` : 'Off'}</option>)}
          </select>
        </label>
        <p className="mt-1 text-xs text-[var(--site-text-muted)]">
          On this phone only, counted from the last marked day. The reminder only says "{PRIVATE_REMINDER}"
        </p>
        {reminders !== 'on' && (
          <p className="mt-1 text-xs text-[var(--site-text-muted)]" data-testid="justus-reminder-state">
            {reminders === 'unsupported' ? 'Update the Jarvis app to get reminders.' : 'Reminders come on the Jarvis Android app.'}
          </p>
        )}
      </section>

      {showPlanSheet && (
        <PlanSheet
          planDay={planDay}
          setPlanDay={setPlanDay}
          planTime={planTime}
          setPlanTime={setPlanTime}
          planIdea={planIdea}
          setPlanIdea={setPlanIdea}
          planNote={planNote}
          setPlanNote={setPlanNote}
          todayKey={todayKey}
          spouseName={spouseName}
          onSubmit={plan}
          onClose={() => {
            setShowPlanSheet(false);
            setPlanDay('');
            setPlanTime('');
            setPlanIdea(undefined);
            setPlanNote('');
          }}
          busy={busy}
        />
      )}
    </div>
  );
}

/** Sheet for planning an evening. Opens from the empty state or the "Plan an evening" button. */
function PlanSheet({
  planDay,
  setPlanDay,
  planTime,
  setPlanTime,
  planIdea,
  setPlanIdea,
  planNote,
  setPlanNote,
  todayKey,
  spouseName,
  onSubmit,
  onClose,
  busy,
}: {
  planDay: string;
  setPlanDay: (v: string) => void;
  planTime: string;
  setPlanTime: (v: string) => void;
  planIdea: string | undefined;
  setPlanIdea: (v: string | undefined) => void;
  planNote: string;
  setPlanNote: (v: string) => void;
  todayKey: string;
  spouseName: string;
  onSubmit: (event: FormEvent) => void;
  onClose: () => void;
  busy: boolean;
}) {
  return (
    <div className="fixed inset-0 z-[90] flex items-end justify-center bg-black/60 sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-label="Plan an evening" data-testid="justus-plan-sheet">
      <form onSubmit={(e) => void onSubmit(e)} className="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-3xl border border-rose-300/15 bg-[var(--ht-surface)] sm:rounded-3xl">
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-white/5 px-3 py-2">
          <h3 className="min-w-0 flex-1 truncate font-serif text-base font-semibold text-rose-100">Plan a special evening</h3>
          <button type="button" onClick={onClose} aria-label="Close" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Day">
              <input type="date" value={planDay} min={todayKey} onChange={(e) => setPlanDay(e.target.value)} data-testid="justus-plan-day"
                className="glass-input min-h-11 w-full text-base sm:text-sm" />
            </Field>
            <Field label="Time (optional)">
              <input type="time" value={planTime} onChange={(e) => setPlanTime(e.target.value)} data-testid="justus-plan-time"
                className="glass-input min-h-11 w-full text-base sm:text-sm" />
            </Field>
          </div>
          {parseDay(planDay) && (
            <div data-testid="justus-plan-weather">
              <BelovedWeather day={parseDay(planDay) as Ymd} night={wantsNightSky(planTime || undefined, planIdea)} />
            </div>
          )}
          <div>
            <span className="mb-1 block text-xs font-semibold text-[var(--site-text-muted)]">An idea (optional)</span>
            <div className="flex flex-wrap gap-1.5">
              {EVENING_IDEAS.map((idea) => (
                <button key={idea.id} type="button" aria-pressed={planIdea === idea.id} data-testid="justus-idea"
                  onClick={() => setPlanIdea(planIdea === idea.id ? undefined : idea.id)}
                  className={`min-h-11 rounded-full border px-3 text-left text-sm ${
                    planIdea === idea.id ? 'border-rose-300/60 bg-rose-500/25 text-[var(--site-text)]' : 'border-rose-300/15 bg-white/[0.04] text-[var(--site-text)]'
                  }`}>
                  {idea.title}
                </button>
              ))}
            </div>
          </div>
          <Field label="A note (optional)">
            <input value={planNote} onChange={(e) => setPlanNote(e.target.value)} maxLength={1000} data-testid="justus-plan-note"
              className="glass-input min-h-11 w-full text-base sm:text-sm" />
          </Field>
        </div>
        <div className="shrink-0 border-t border-white/5 p-3 pb-[max(0.75rem,var(--safe-bottom))] space-y-2">
          <button type="submit" disabled={busy || !parseDay(planDay)} data-testid="justus-plan-add" className={`${primary} w-full min-h-12`}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Heart size={15} aria-hidden />} Plan it
          </button>
          <p className="text-center text-xs text-[var(--site-text-muted)]">
            {spouseName} gets a quiet notice that only says something is waiting. Both phones get a reminder that morning.
          </p>
        </div>
      </form>
    </div>
  );
}
