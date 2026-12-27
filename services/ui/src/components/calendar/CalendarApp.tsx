import { useMemo, useRef, useState, useEffect, type RefObject } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Capacitor } from '@capacitor/core';
import {
  Calendar as CalIcon,
  Plus,
  Settings as SettingsIcon,
  Check,
  X,
  ChevronLeft,
  ChevronRight,
  MapPin,
  RefreshCw as RefreshIcon,
} from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../../components/ui/Modal';
import PasswordField from '../../components/ui/PasswordField';
import { useDarkModeSync } from '../../hooks/useDarkModeSync';
import { api } from '../../services/api';
import { integrationMeta } from './integrationMeta';
import { calendarColor, calendarLabel, type CalendarPerson } from './calendarMeta';
import PeoplePanel from './PeoplePanel';
import type { CalendarEvent } from '../../types/widget';
import type { ExecutionResponse } from '../../services/api';
import { PLANNER_DARK, PLANNER_LIGHT, textOn } from '../../themes/plannerPalette';
import { confirmDialog } from '../ui/confirmDialog';
import { DayWeather } from './DayWeather';

// Date helpers (native, no luxon)
const DAY_MS = 86_400_000;

/**
 * A FAILURE body arrives with HTTP 200, so without this the UI toasts success
 * over a refusal - an event whose time the server could not parse was reported
 * as added. The server's own words are used, except for its date-parsing error,
 * which is worth explaining: the time field accepts anything dateparser reads.
 */
const mustSucceed = async (pending: Promise<ExecutionResponse>): Promise<ExecutionResponse> => {
  const res = await pending;
  if (res.status === 'SUCCESS') return res;
  const message = res.message || 'The calendar service refused that.';
  if (message.startsWith('Could not parse date')) {
    throw new Error('Could not understand that time. Try "tomorrow 5pm" or 2026-10-27 17:00.');
  }
  throw new Error(message);
};
/**
 * Catch the date shapes the server cannot read before a request is sent: an
 * impossible day (2026-02-31) or hour (25:99) looks well-formed here and only
 * fails after the round trip. Free text ("Friday 3pm") is left to dateparser,
 * which is better at it than a client-side grammar.
 */
const whenError = (raw: string): string | null => {
  const value = raw.trim();
  if (!value) return 'Enter a time.';
  const iso = value.match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2}))?$/);
  if (iso) {
    const year = Number(iso[1]);
    const month = Number(iso[2]);
    const day = Number(iso[3]);
    const hour = iso[4] === undefined ? 0 : Number(iso[4]);
    const minute = iso[5] === undefined ? 0 : Number(iso[5]);
    const date = new Date(year, month - 1, day, hour, minute);
    if (
      date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day ||
      hour > 23 || minute > 59
    ) {
      return 'That date or time does not exist. Use YYYY-MM-DD HH:MM.';
    }
    return null;
  }
  if (/^\d/.test(value)) {
    return 'Write the date as YYYY-MM-DD HH:MM, or use words like "tomorrow 5pm".';
  }
  return null;
};

/** Minutes-before choices for phone event reminders (0 = off). */
const REMINDER_CHOICES = [0, 10, 15, 30, 60, 120];
const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const startOfDay = (d: Date) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
const addDays = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const startOfWeek = (d: Date) => { const x = startOfDay(d); x.setDate(x.getDate() - x.getDay()); return x; }; // Sunday
const startOfMonthGrid = (d: Date) => startOfWeek(new Date(d.getFullYear(), d.getMonth(), 1));
const isAllDay = (e: CalendarEvent) => {
  if (e.all_day !== undefined) return e.all_day;
  const s = new Date(e.start_time);
  const en = e.end_time ? new Date(e.end_time) : s;
  const sd = startOfDay(s);
  const ed = startOfDay(en);
  return s.getHours() === 0 && s.getMinutes() === 0 && (sd.getTime() === ed.getTime() || !e.end_time);
};

const formatTime = (iso: string): string => {
  const d = new Date(iso);
  let h = d.getHours();
  const m = d.getMinutes();
  const period = h >= 12 ? 'PM' : 'AM';
  h = h % 12 || 12;
  return `${h}:${m.toString().padStart(2, '0')} ${period}`;
};

/** The end time, only when the event ends on the same day it starts. */
const formatEndTime = (ev: CalendarEvent): string | null => {
  if (!ev.end_time) return null;
  const start = new Date(ev.start_time);
  const end = new Date(ev.end_time);
  return ymd(start) === ymd(end) ? formatTime(ev.end_time) : null;
};

/** A narrow time label for month cells: "9a", "2:30p". */
const formatTimeCompact = (iso: string): string => {
  const d = new Date(iso);
  const minutes = d.getMinutes();
  const hour = d.getHours() % 12 || 12;
  const suffix = d.getHours() >= 12 ? 'p' : 'a';
  return `${hour}${minutes ? `:${String(minutes).padStart(2, '0')}` : ''}${suffix}`;
};


type ViewKind = 'agenda' | 'day' | 'week' | 'month';

interface IntegrationInfo {
  type: string;
  enabled: boolean;
  writable: boolean;
  provides_calendar: boolean;
  urls?: string[];
  available?: boolean;
  error?: string;
  soft?: boolean;
}
interface CalendarDetail {
  integrations: IntegrationInfo[];
  default?: string;
  needs_default_choice?: boolean;
  available_defaults?: string[];
}

/** An owner-only private CalDAV connector (Identity stores the password
 *  encrypted and returns `has_password` instead of the secret). */
interface PrivateCalendarEntry {
  kind: string;
  base_url: string;
  username: string;
  read_only?: boolean;
  label?: string;
  password?: string;
  has_password?: boolean;
}

/** Connector kinds Identity accepts for private calendars (CalDAV presets;
 *  Outlook/Graph is an optional follow-up provider). */
const PRIVATE_CALENDAR_KINDS: Array<{ value: string; label: string }> = [
  { value: 'nextcloud', label: 'Nextcloud CalDAV' },
  { value: 'mailcow', label: 'MailCow / SOGo CalDAV' },
  { value: 'sogo', label: 'SOGo CalDAV' },
  { value: 'caldav', label: 'Generic CalDAV' },
];

// Today highlight styles (shared look; colors come from the active theme vars)
const todayCell = (radius: string) => ({
  background: 'var(--os-sun-soft)',
  boxShadow: '0 0 0 2px var(--os-sun)',
  borderRadius: radius,
});
const todayNum = { background: 'var(--os-ember)', color: 'var(--os-on-ember)' };

// Mobile detection: native app, or a narrow viewport (web responsive)
function useIsMobile(): boolean {
  const [mobile, setMobile] = useState(
    () => Capacitor.isNativePlatform() || (typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches)
  );
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 640px)');
    const handler = () => setMobile(Capacitor.isNativePlatform() || mq.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);
  return mobile;
}

/**
 * Whether seven columns, each wide enough for a whole word, fit beside each
 * other. The probe is that width in the current text size, so large text or a
 * narrow window switches the week and month to the layout of a phone.
 */
function useSevenColumns(probe: RefObject<HTMLElement | null>): boolean {
  const [fits, setFits] = useState(true);
  useEffect(() => {
    const el = probe.current;
    const holder = el?.parentElement;
    if (!el || !holder || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      if (holder.clientWidth) setFits(el.offsetWidth <= holder.clientWidth);
    });
    observer.observe(el);
    observer.observe(holder);
    return () => observer.disconnect();
  }, [probe]);
  return fits;
}

// Mobile-friendly vertical day list used for the Week view (research favours an
// agenda/list over a cramped 7-column timegrid below ~360px). Each day header is
// tappable to open the full Day view; events remain tappable to edit.
const MobileDayList = ({
  days, byDay, todayKey, people, onSelect, onSelectDay,
}: {
  days: Date[];
  byDay: Map<string, CalendarEvent[]>;
  todayKey: string;
  people?: CalendarPerson[];
  onSelect: (ev: CalendarEvent) => void;
  onSelectDay: (key: string) => void;
}) => {
  const items = days.map((day) => {
    const key = ymd(day);
    const evs = byDay.get(key) ?? [];
    return { day, key, evs };
  });

  if (items.every(({ evs }) => evs.length === 0)) {
    return <div className="mt-10 text-center os-display text-2xl" style={{ color: 'var(--os-ink-faint)' }}>Nothing scheduled</div>;
  }
  return (
    <div className="flex flex-col">
      {items.map(({ day, key, evs }) => {
        const isToday = key === todayKey;
        const fullDate = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });
        return (
          <section key={key} className="pb-6">
            <button
              onClick={() => onSelectDay(key)}
              aria-label={`Open ${fullDate}`}
              className="group flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 border-b pb-2 text-left"
              style={{ borderColor: 'var(--os-line)' }}
            >
              {isToday && (
                <span className="rounded-full px-2 py-0.5 text-xs font-black uppercase tracking-widest" style={{ background: 'var(--os-ember)', color: 'var(--os-on-ember)' }}>Today</span>
              )}
              <span className="os-display text-lg font-bold leading-none" style={{ color: 'var(--os-ink)' }}>{day.toLocaleDateString('en-US', { weekday: 'long' })}</span>
              <span className="text-sm font-semibold leading-none" style={{ color: 'var(--os-ink-soft)' }}>{day.toLocaleDateString('en-US', { month: 'long', day: 'numeric' })}</span>
              <DayWeather dateKey={key} />
              <span className="ml-auto text-xs font-semibold tabular-nums" style={{ color: 'var(--os-ink-faint)' }}>{evs.length} {evs.length === 1 ? 'event' : 'events'}</span>
              <ChevronRight size={14} className="shrink-0 opacity-40 transition-opacity group-hover:opacity-100" style={{ color: 'var(--os-ink-faint)' }} aria-hidden="true" />
            </button>
            {evs.length === 0 ? (
              <p className="mt-3 pl-1 text-xs" style={{ color: 'var(--os-ink-faint)' }}>No events</p>
            ) : (
              <div className="mt-2">
                {evs.map((ev, idx) => <AgendaEventRow key={`${ev.summary}-${idx}`} ev={ev} onSelect={onSelect} people={people} />)}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
};

// Mobile-friendly Month grid: a compact, Apple/Google-style dot overview. Each day
// shows its number plus up to 3 color-coded event dots (with a "+N" overflow),
// tapping a day opens the full Day view. This keeps the month scannable on a
// narrow screen instead of cramming unreadable event text into ~50px cells.
const WEEKDAY_LETTERS = ['S', 'M', 'T', 'W', 'T', 'F', 'S'];
const MobileMonthGrid = ({
  days, byDay, focused, todayKey, people, onSelectDay,
}: {
  days: Date[];
  byDay: Map<string, CalendarEvent[]>;
  focused: Date;
  todayKey: string;
  people?: CalendarPerson[];
  onSelectDay: (key: string) => void;
}) => {
  return (
    <div className="rounded-2xl p-2" style={{ background: 'var(--os-card)', boxShadow: 'var(--os-shadow)' }}>
      <div className="mb-1 grid grid-cols-7 gap-1">
        {WEEKDAY_LETTERS.map((w, i) => (
          <div key={i} className="text-center text-xs font-extrabold uppercase" style={{ color: 'var(--os-ink-faint)' }}>{w}</div>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-1">
        {days.map((day) => {
          const key = ymd(day);
          const evs = byDay.get(key) ?? [];
          const isToday = key === todayKey;
          const inMonth = day.getMonth() === focused.getMonth();
          const dots = evs.slice(0, 3);
          const overflow = evs.length - dots.length;
          return (
            <button
              key={key}
              onClick={() => onSelectDay(key)}
              className="flex flex-col items-center gap-1 rounded-xl py-1.5"
              style={isToday ? todayCell('0.75rem') : inMonth ? { background: 'var(--os-paper-deep)' } : { opacity: 0.4 }}
            >
              <span
                className={`flex h-7 w-7 items-center justify-center rounded-full text-sm font-bold ${isToday ? 'text-[var(--os-on-ember)]' : ''}`}
                style={isToday ? todayNum : { color: inMonth ? 'var(--os-ink)' : 'var(--os-ink-faint)' }}
              >
                {day.getDate()}
              </span>
              <span className="flex h-3 items-center"><DayWeather dateKey={key} variant="icon" /></span>
              <span
                className="flex min-h-4 flex-wrap items-center justify-center gap-0.5"
                role="img"
                aria-label={dots.length === 1 ? '1 event' : `${dots.length} events`}
              >
                {dots.map((ev, idx) => {
                  const c = calendarColor(ev.calendar, people);
                  return <span key={idx} className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: c }} aria-hidden="true" />;
                })}
                {overflow > 0 && (
                  <span className="text-xs font-extrabold leading-none" style={{ color: 'var(--os-ink-faint)' }}>+{overflow}</span>
                )}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
};


// Build a map of dayKey -> events that overlap that day (within [rangeStart, rangeEnd))
const buildByDay = (events: CalendarEvent[], rangeStart: Date, rangeEnd: Date) => {
  const map = new Map<string, CalendarEvent[]>();
  const rs = startOfDay(rangeStart).getTime();
  const re = startOfDay(rangeEnd).getTime();
  for (const ev of events) {
    const evStart = startOfDay(new Date(ev.start_time)).getTime();
    const evEnd = startOfDay(ev.end_time ? new Date(ev.end_time) : new Date(ev.start_time)).getTime();
    const lo = Math.max(evStart, rs);
    const hi = Math.min(evEnd, re - DAY_MS);
    if (lo > hi) continue;
    for (let t = lo; t <= hi; t += DAY_MS) {
      const key = ymd(new Date(t));
      const arr = map.get(key) ?? [];
      arr.push(ev);
      map.set(key, arr);
    }
  }
  for (const arr of map.values()) {
    arr.sort((a, b) =>
      isAllDay(a) === isAllDay(b)
        ? (a.start_time < b.start_time ? -1 : 1)
        : isAllDay(a) ? -1 : 1
    );
  }
  return map;
};


// The agenda is the calendar's default view. Award-winning calendars
// (Fantastical, Notion Calendar, Amie) all use the same quiet recipe: group by
// day, keep a time gutter, use one color cue per event, and let type and
// whitespace carry the hierarchy instead of heavy boxes and shadows.
const AgendaEventRow = ({ ev, onSelect, people }: { ev: CalendarEvent; onSelect: (ev: CalendarEvent) => void; people?: CalendarPerson[] }) => {
  const color = calendarColor(ev.calendar, people);
  const allDay = isAllDay(ev);
  const end = allDay ? null : formatEndTime(ev);
  const label = calendarLabel(ev.calendar, people);
  const when = allDay ? 'All day' : formatTime(ev.start_time);
  return (
    <button
      type="button"
      onClick={() => onSelect(ev)}
      aria-label={`${when}: ${ev.summary}${label ? `, ${label}` : ''}`}
      className="grid w-full grid-cols-[5em_minmax(0,1fr)] items-start gap-3 rounded-2xl px-1 py-1 text-left transition-colors hover:bg-[var(--os-paper-deep)] sm:grid-cols-[5.5em_minmax(0,1fr)] sm:gap-4"
    >
      <span className="flex flex-col items-end gap-0.5 pt-2.5">
        <span
          className={`whitespace-nowrap ${allDay ? 'text-xs font-bold uppercase tracking-wider' : 'text-xs font-bold tabular-nums'}`}
          style={{ color: allDay ? 'var(--os-ink-faint)' : 'var(--os-ink)' }}
        >
          {when}
        </span>
        {end && <span className="whitespace-nowrap text-xs font-semibold tabular-nums" style={{ color: 'var(--os-ink-faint)' }}>to {end}</span>}
      </span>
      <span
        className="min-w-0 rounded-xl border px-3 py-2.5"
        style={{
          background: allDay ? `color-mix(in srgb, ${color} 14%, var(--os-card))` : 'var(--os-card)',
          borderColor: allDay ? `color-mix(in srgb, ${color} 45%, var(--os-line))` : 'var(--os-line)',
        }}
      >
        <span className="flex min-w-0 items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} aria-hidden="true" />
          <span className="min-w-0 flex-1 text-sm font-bold [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink)' }}>{ev.summary}</span>
        </span>
        <span className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 pl-4 text-xs font-semibold" style={{ color: 'var(--os-ink-soft)' }}>
          <span className="[overflow-wrap:anywhere]">{label}</span>
          {ev.location && (
            <span className="flex min-w-0 items-center gap-1">
              <MapPin size={11} aria-hidden="true" />
              <span className="[overflow-wrap:anywhere]">{ev.location}</span>
            </span>
          )}
        </span>
      </span>
    </button>
  );
};

// Week columns are narrow, so their events use the same time-first idea in a
// compact card: color dot, time, title. No shadow and no full-width color fill,
// which is what made the week feel heavy.
const WeekEventRow = ({ ev, onSelect, people }: { ev: CalendarEvent; onSelect: (ev: CalendarEvent) => void; people?: CalendarPerson[] }) => {
  const color = calendarColor(ev.calendar, people);
  const allDay = isAllDay(ev);
  const label = calendarLabel(ev.calendar, people);
  const when = allDay ? 'All day' : formatTime(ev.start_time);
  return (
    <button
      type="button"
      onClick={() => onSelect(ev)}
      aria-label={`${when}: ${ev.summary}${label ? `, ${label}` : ''}`}
      title={label}
      className="w-full rounded-lg border px-1 py-1.5 text-left xl:px-1.5"
      style={{
        background: allDay ? `color-mix(in srgb, ${color} 14%, var(--os-card))` : 'var(--os-card)',
        borderColor: allDay ? `color-mix(in srgb, ${color} 45%, var(--os-line))` : 'var(--os-line)',
      }}
    >
      <span className="flex min-w-0 items-center gap-1.5">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden="true" />
        <span className="whitespace-nowrap text-xs font-bold tabular-nums" style={{ color: 'var(--os-ink-soft)' }}>{when}</span>
      </span>
      <span className="mt-0.5 block text-xs font-bold [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink)' }}>{ev.summary}</span>
      {ev.location && <span className="mt-0.5 block text-xs font-semibold [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink-faint)' }}>{ev.location}</span>}
    </button>
  );
};

const EditEventModal = ({ event, onClose, people, readOnly }: { event: CalendarEvent; onClose: () => void; people?: CalendarPerson[]; readOnly: boolean }) => {
  const queryClient = useQueryClient();
  const meta = integrationMeta(event.integration);
  const pad = (n: number) => String(n).padStart(2, '0');
  const d = new Date(event.start_time);
  const initialStart = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const [summary, setSummary] = useState(event.summary);
  const [startInput, setStartInput] = useState(initialStart);
  const whenProblem = whenError(startInput);
  // Edit and delete act on this one event (Skylight id / Nextcloud UID); the
  // title is only a fallback for an event that has no id.
  const target = event.id ? { event_id: event.id } : { query: event.summary };

  const updateMut = useMutation({
    mutationFn: () =>
      mustSucceed(
        api.updateCalendarEvent({
          action: 'update',
          integration: event.integration,
          ...target,
          summary: summary.trim(),
          // An untouched time is not sent: re-saving it would turn an all-day
          // event into a midnight appointment.
          ...(startInput.trim() !== initialStart ? { start_time: startInput.trim() } : {}),
        }),
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['calendar-app'] });
      toast.success('Event updated');
      onClose();
    },
    onError: (e: Error) => toast.error(e.message || 'Failed to update event'),
  });
  const deleteMut = useMutation({
    mutationFn: () =>
      mustSucceed(
        api.deleteCalendarEvent({
          action: 'delete',
          integration: event.integration,
          ...target,
        }),
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['calendar-app'] });
      toast.success('Event deleted');
      onClose();
    },
    onError: (e: Error) => toast.error(e.message || 'Failed to delete event'),
  });

  return (
    <Modal isOpen={true} onClose={onClose} title={readOnly ? 'Event' : 'Edit Event'} size="md">
      <div className="space-y-4">
        <div className="flex items-center gap-2 text-sm" style={{ color: 'var(--os-ink-soft)' }}>
          <span className="h-3 w-3 rounded-full" style={{ backgroundColor: calendarColor(event.calendar, people) }} />
          {meta.label}
          <span className="font-semibold" style={{ color: calendarColor(event.calendar, people) }}>| {calendarLabel(event.calendar, people)}</span>
        </div>
        {readOnly && (
          <p className="rounded-xl px-3 py-2 text-xs" style={{ background: 'var(--os-paper-deep)', color: 'var(--os-ink-soft)' }}>
            This calendar is a read-only subscription. Change the event where it comes from.
          </p>
        )}
        {event.recurring && !readOnly && (
          <p className="text-xs" style={{ color: 'var(--os-ink-soft)' }}>Repeating event: changes and deletes apply to every repeat.</p>
        )}
        <div>
          <label htmlFor="event-title" className="mb-1 block text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>Title</label>
          <input
            id="event-title"
            value={summary}
            readOnly={readOnly}
            onChange={(e) => setSummary(e.target.value)}
            className="min-h-11 w-full rounded-xl border px-3 py-2 text-base outline-none"
            style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
          />
        </div>
        <div>
          <label htmlFor="event-when" className="mb-1 block text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>When</label>
          <input
            id="event-when"
            value={startInput}
            readOnly={readOnly}
            onChange={(e) => setStartInput(e.target.value)}
            placeholder="YYYY-MM-DD HH:MM"
            className="min-h-11 w-full rounded-xl border px-3 py-2 text-base outline-none"
            style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
          />
          {!readOnly && (
            <p className="mt-1 text-xs" style={{ color: 'var(--os-ink-faint)' }}>24-hour date/time, or e.g. "Friday 3pm". The length stays the same.</p>
          )}
          {!readOnly && whenProblem && (
            <p role="alert" className="mt-1 text-xs font-semibold" style={{ color: 'var(--os-ember-deep)' }}>{whenProblem}</p>
          )}
        </div>
        {event.location && (
          <p className="flex items-center gap-1 text-sm" style={{ color: 'var(--os-ink-soft)' }}>
            <MapPin size={13} /> {event.location}
          </p>
        )}
        <div className="flex items-center justify-between gap-2 pt-2">
          {readOnly ? <span /> : (
            <button
              disabled={deleteMut.isPending}
              onClick={async () => { if (await confirmDialog({ title: 'Delete this event?', body: event.recurring ? 'Delete this event and all its repeats?' : 'Delete this event?', confirmLabel: 'Delete', danger: true })) deleteMut.mutate(); }}
              className="min-h-11 rounded-xl px-4 py-2 text-xs font-black uppercase tracking-widest text-[var(--os-on-ember)] disabled:opacity-60"
              style={{ background: '#dc2626' }}
            >
              Delete
            </button>
          )}
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="min-h-11 rounded-xl border px-4 py-2 text-xs font-bold"
              style={{ borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' }}
            >
              {readOnly ? 'Close' : 'Cancel'}
            </button>
            {!readOnly && (
              <button
                disabled={!summary.trim() || !!whenProblem || updateMut.isPending}
                onClick={() => updateMut.mutate()}
                className="min-h-11 rounded-xl px-4 py-2 text-xs font-black uppercase tracking-widest text-[var(--os-on-ember)] disabled:opacity-60"
                style={{ background: 'var(--os-ember)' }}
              >
                Save
              </button>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
};

/** The day a link names (`?date=2026-11-21`), or null. */
function dayFromLink(search: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(new URLSearchParams(search).get('date') ?? '');
  if (!m) return null;
  const day = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(day.getTime()) || day.getDate() !== Number(m[3]) ? null : day;
}

const CalendarApp = () => {
  const { isDark } = useDarkModeSync();
  const phone = useIsMobile();
  const probeRef = useRef<HTMLSpanElement | null>(null);
  const isMobile = !useSevenColumns(probeRef) || phone;
  const queryClient = useQueryClient();
  // A reminder opens the calendar on the event's day: /calendar?date=YYYY-MM-DD.
  const [linkedDay] = useState(() => dayFromLink(typeof window === 'undefined' ? '' : window.location.search));
  const [view, setView] = useState<ViewKind>(linkedDay ? 'day' : 'agenda');
  const [focused, setFocused] = useState<Date>(() => linkedDay ?? new Date());
  const [activeIntegration, setActiveIntegration] = useState<string>('all');
  const [showSources, setShowSources] = useState(false);
  const [summary, setSummary] = useState('');
  const [startInput, setStartInput] = useState('');
  const addWhenProblem = startInput.trim() ? whenError(startInput) : null;
  const [addIntegration, setAddIntegration] = useState('');
  const [editing, setEditing] = useState<CalendarEvent | null>(null);
  const addTitleRef = useRef<HTMLInputElement | null>(null);

  // View range
  const { rangeStart, rangeEnd, days } = useMemo(() => {
    const f = focused;
    if (view === 'day') {
      const s = startOfDay(f);
      return { rangeStart: s, rangeEnd: addDays(s, 1), days: [s] };
    }
    if (view === 'week') {
      const s = startOfWeek(f);
      return { rangeStart: s, rangeEnd: addDays(s, 7), days: Array.from({ length: 7 }, (_, i) => addDays(s, i)) };
    }
    if (view === 'month') {
      const s = startOfMonthGrid(f);
      const arr = Array.from({ length: 42 }, (_, i) => addDays(s, i));
      return { rangeStart: s, rangeEnd: addDays(s, 42), days: arr };
    }
    // agenda: 60 days from focused
    const s = startOfDay(f);
    const arr = Array.from({ length: 60 }, (_, i) => addDays(s, i));
    return { rangeStart: s, rangeEnd: addDays(s, 60), days: arr };
  }, [view, focused]);

  // Load exactly the days on screen: the server's default is only the next
  // week, which left a month grid (or last month) empty.
  const range = { start: ymd(rangeStart), end: ymd(rangeEnd) };
  const { data, isLoading, error, refetch, isFetching } = useQuery<ExecutionResponse>({
    queryKey: ['calendar-app', range.start, range.end],
    queryFn: () => api.getCalendarEvents(undefined, undefined, range),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => {
      const integ = (q.state.data?.detail as CalendarDetail | undefined)?.integrations ?? [];
      const down = integ.filter((i) => i.enabled && i.available === false);
      return down.length > 0 ? 30_000 : 300_000;
    },
  });
  const { data: settingsData } = useQuery<ExecutionResponse>({
    queryKey: ['calendar-settings'],
    queryFn: () => api.getCalendarSettings(),
  });

  const detail = data?.detail as CalendarDetail | undefined;
  const integrations = detail?.integrations ?? [];
  const unavailable = integrations.filter((i) => i.enabled && i.available === false && !i.soft);
  const softUnavailable = integrations.filter((i) => i.enabled && i.available === false && i.soft);
  const allEvents = useMemo<CalendarEvent[]>(
    () => (data?.events as CalendarEvent[] | undefined) ?? [],
    [data]
  );
  const visibleEvents = useMemo(
    () => (activeIntegration === 'all' ? allEvents : allEvents.filter((e) => (e.integration ?? '') === activeIntegration)),
    [allEvents, activeIntegration]
  );

  const settings = (settingsData?.settings ?? {}) as { people?: CalendarPerson[] };
  const people = settings.people ?? [];
  const discovered = useMemo(
    () => [...new Set(allEvents.map((e) => e.calendar).filter(Boolean) as string[])],
    [allEvents]
  );

  const byDay = useMemo(
    () => buildByDay(visibleEvents, rangeStart, rangeEnd),
    [visibleEvents, rangeStart, rangeEnd]
  );

  const shift = (dir: -1 | 1) => {
    if (view === 'day') setFocused((d) => addDays(d, dir));
    else if (view === 'week') setFocused((d) => addDays(d, dir * 7));
    else if (view === 'month') setFocused((d) => new Date(d.getFullYear(), d.getMonth() + dir, 1));
    else setFocused((d) => addDays(d, dir * 30));
  };
  const goToday = () => setFocused(new Date());

  const disabledSet = new Set(settingsData?.settings?.disabled ?? []);
  const writable = integrations.filter((i) => i.enabled && i.writable);

  const addMutation = useMutation({
    mutationFn: () =>
      mustSucceed(
        api.addCalendarEvent({
          summary: summary.trim(),
          start_time: startInput.trim(),
          integration: addIntegration || detail?.default || undefined,
        }),
      ),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); toast.success('Event added'); setSummary(''); setStartInput(''); },
    onError: (e: Error) => toast.error(e.message || 'Failed to add event'),
  });
  const setDefaultMutation = useMutation({
    mutationFn: (value: string) => mustSucceed(api.updateCalendarSettings({ default: value })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); toast.success('Default calendar updated'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to update default'),
  });
  const toggleDisabledMutation = useMutation({
    mutationFn: (type: string) => {
      const next = new Set(disabledSet);
      if (next.has(type)) next.delete(type); else next.add(type);
      return mustSucceed(api.updateCalendarSettings({ disabled: Array.from(next) }));
    },
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); },
    onError: (e: Error) => toast.error(e.message || 'Failed to update integration'),
  });
  const [icalUrl, setIcalUrl] = useState('');
  const addIcalMutation = useMutation({
    mutationFn: (url: string) => {
      const current = settingsData?.settings?.ical_urls ?? [];
      return mustSucceed(api.updateCalendarSettings({ ical_urls: [...current, url] }));
    },
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); setIcalUrl(''); toast.success('iCal feed added'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to add iCal feed'),
  });

  const removeIcalMutation = useMutation({
    mutationFn: (url: string) =>
      mustSucceed(
        api.updateCalendarSettings({ ical_urls: (settingsData?.settings?.ical_urls ?? []).filter((u) => u !== url) }),
      ),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); toast.success('iCal feed removed'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to remove iCal feed'),
  });

  // Per-feed visibility for external iCal subscriptions (docs/CALENDAR.md:
  // external feeds are household-visible by default, hidden per feed here).
  const icalVisibility = (settingsData?.settings as { ical_feed_visibility?: Record<string, boolean> } | undefined)?.ical_feed_visibility ?? {};
  const feedVisibilityMutation = useMutation({
    mutationFn: ({ url, visible }: { url: string; visible: boolean }) =>
      mustSucceed(api.updateCalendarSettings({ ical_feed_visibility: { ...icalVisibility, [url]: visible } })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); },
    onError: (e: Error) => toast.error(e.message || 'Failed to update feed visibility'),
  });

  // Owner-only private CalDAV connectors. The server encrypts passwords at
  // rest and never returns them: existing entries round-trip with
  // `has_password` and no password (the stored secret is kept); only a newly
  // added connector needs its password sent.
  const privateCalendars = (settingsData?.settings as { private_calendars?: PrivateCalendarEntry[] } | undefined)?.private_calendars ?? [];
  const [privateForm, setPrivateForm] = useState({ kind: 'nextcloud', base_url: '', username: '', password: '', read_only: false });
  const savePrivateMutation = useMutation({
    mutationFn: () => {
      const entry: PrivateCalendarEntry = {
        kind: privateForm.kind,
        base_url: privateForm.base_url.trim(),
        username: privateForm.username.trim(),
        read_only: privateForm.read_only,
      };
      if (privateForm.password.trim()) entry.password = privateForm.password.trim();
      return mustSucceed(api.updateCalendarSettings({ private_calendars: [...privateCalendars, entry] }));
    },
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); setPrivateForm({ kind: 'nextcloud', base_url: '', username: '', password: '', read_only: false }); toast.success('Private calendar added'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to add private calendar'),
  });
  const removePrivateMutation = useMutation({
    mutationFn: (index: number) =>
      mustSucceed(api.updateCalendarSettings({ private_calendars: privateCalendars.filter((_, i) => i !== index) })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); toast.success('Private calendar removed'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to remove private calendar'),
  });

  // Cross-source duplicate collapsing: when on, the highest-priority source's
  // copy wins and the others are noted; when off, every source's copy shows.
  const priorityWins = (settingsData?.settings as { priority_wins?: boolean } | undefined)?.priority_wins ?? false;
  const priorityWinsMutation = useMutation({
    mutationFn: (wins: boolean) => mustSucceed(api.updateCalendarSettings({ priority_wins: wins })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); },
    onError: (e: Error) => toast.error(e.message || 'Failed to update duplicate handling'),
  });

  /** "Add something" on an empty day: start the add form on that day. */
  const addOnFocusedDay = () => {
    if (!startInput.trim()) setStartInput(`${ymd(focused)} 9:00`);
    addTitleRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    addTitleRef.current?.focus();
  };

  // Phone reminders before events (execution calendar_reminders); the zone
  // is this device's, so "1:25 pm" is the person's own clock.
  const reminderMinutes = (settingsData?.settings as { reminder_minutes?: number } | undefined)?.reminder_minutes ?? 30;
  const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const reminderMutation = useMutation({
    mutationFn: (minutes: number) =>
      mustSucceed(api.updateCalendarSettings({ reminder_minutes: minutes, timezone: deviceZone })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); toast.success('Reminders updated'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to update reminders'),
  });

  const savePeopleMutation = useMutation({
    mutationFn: (next: CalendarPerson[]) => mustSucceed(api.updateCalendarSettings({ people: next })),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['calendar-settings'] }); queryClient.invalidateQueries({ queryKey: ['calendar-app'] }); toast.success('People saved'); },
    onError: (e: Error) => toast.error(e.message || 'Failed to save people'),
  });

  const openDay = (key: string) => { setFocused(new Date(key + 'T00:00:00')); setView('day'); };

  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const todayKey = ymd(new Date());
  const dayKey = ymd(focused);
  const dayEvents = byDay.get(dayKey) ?? [];

  // Agenda spans two months, so a single month label would hide the real range.
  const rangeLabel = useMemo(() => {
    const fmt = (d: Date, opts: Intl.DateTimeFormatOptions) => d.toLocaleDateString('en-US', opts);
    if (view === 'agenda') {
      const start = startOfDay(focused);
      const end = addDays(start, 59);
      return `${fmt(start, { month: 'short', day: 'numeric' })} - ${fmt(end, { month: 'short', day: 'numeric', year: 'numeric' })}`;
    }
    if (view === 'week') {
      const start = startOfWeek(focused);
      const end = addDays(start, 6);
      return `${fmt(start, { month: 'short', day: 'numeric' })} - ${fmt(end, { month: 'short', day: 'numeric', year: 'numeric' })}`;
    }
    return focused.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
  }, [view, focused]);

  const viewBtn = (key: ViewKind, label: string) => (
    <button
      key={key}
      onClick={() => setView(key)}
      aria-pressed={view === key}
      className={`min-h-11 min-w-0 flex-1 rounded-full px-1.5 text-xs font-bold transition sm:min-h-10 sm:flex-none sm:px-4 ${view === key ? '' : 'hover:opacity-80'}`}
      style={view === key ? { background: 'var(--os-ember)', color: 'var(--os-on-ember)' } : { color: 'var(--os-ink-soft)' }}
    >
      {label}
    </button>
  );

  // Today highlight styles are defined at module scope (todayCell / todayNum).

  return (
    <section className="os-calendar rounded-[1.25rem] p-4 md:p-6" style={{ background: 'var(--os-paper)' }} data-testid="calendar-page">
      <style>{`
.os-calendar{
${isDark ? PLANNER_DARK : PLANNER_LIGHT}
  font-family:var(--os-body-font); color:var(--os-ink);
}
.os-calendar .os-display{ font-family:var(--os-display); }
.os-calendar .os-card{ background:var(--os-card); box-shadow:var(--os-shadow); }
`}</style>

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <CalIcon size={20} style={{ color: 'var(--os-ember)' }} />
          <h3 className="os-display text-2xl font-bold" style={{ color: 'var(--os-ink)' }}>Calendar</h3>
        </div>
        <div className="order-3 flex w-full items-center gap-1 rounded-full p-1 sm:order-none sm:w-auto" style={{ background: 'var(--os-paper-deep)' }} role="group" aria-label="Calendar view">
          {viewBtn('agenda', 'Agenda')}
          {viewBtn('day', 'Day')}
          {viewBtn('week', 'Week')}
          {viewBtn('month', 'Month')}
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => setShowSources(!showSources)} aria-expanded={showSources} className="inline-flex min-h-11 items-center gap-1 rounded-full px-3 text-xs font-black uppercase tracking-widest" style={{ background: 'var(--os-ember-soft)', color: 'var(--os-ember-deep)' }}>
            <SettingsIcon size={14} />Sources
          </button>
          <button onClick={() => refetch()} title="Refresh" aria-label="Refresh calendar" className="flex h-11 w-11 items-center justify-center rounded-full" style={{ background: 'var(--os-paper-deep)', color: 'var(--os-ink-soft)' }}>
            <RefreshIcon size={14} className={isFetching ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      <div className="mb-3 flex items-center gap-2">
        <button onClick={() => shift(-1)} aria-label="Previous" className="os-card flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition hover:opacity-80" style={{ color: 'var(--os-ink-soft)' }}><ChevronLeft size={18} /></button>
        <button onClick={goToday} className="min-h-11 shrink-0 rounded-full px-4 text-xs font-bold" style={{ background: 'var(--os-sun-soft)', color: 'var(--os-ember-deep)' }}>Today</button>
        <button onClick={() => shift(1)} aria-label="Next" className="os-card flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition hover:opacity-80" style={{ color: 'var(--os-ink-soft)' }}><ChevronRight size={18} /></button>
        <div className="ml-1 min-w-0 os-display text-lg font-semibold leading-tight" style={{ color: 'var(--os-ink-soft)' }}>
          {rangeLabel}
        </div>
      </div>

      {detail?.needs_default_choice && (
        <div className="mb-4 rounded-2xl p-4" style={{ background: 'var(--os-ember-soft)', border: '1px solid var(--os-ember)' }}>
          <p className="text-sm font-bold" style={{ color: 'var(--os-ember-deep)' }}>Choose a default calendar</p>
          <p className="text-xs mb-2" style={{ color: 'var(--os-ember-deep)', opacity: 0.8 }}>
            You have more than one calendar source connected. Pick which one opens by default.
          </p>
          <div className="flex flex-wrap gap-2">
            {(detail.available_defaults ?? integrations.filter((i) => i.enabled).map((i) => i.type)).map((t) => (
              <button key={t} onClick={() => setDefaultMutation.mutate(t)} disabled={setDefaultMutation.isPending} className="min-h-11 rounded-full border px-4 text-xs font-bold disabled:opacity-50" style={{ borderColor: 'var(--os-ember)', background: 'var(--os-ember-soft)', color: 'var(--os-ember-deep)' }}>
                {integrationMeta(t).label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Integration chips */}
      <div className="mb-4 flex flex-wrap gap-2">
        <button onClick={() => setActiveIntegration('all')} className={`min-h-11 rounded-full border px-4 text-xs font-bold transition ${activeIntegration === 'all' ? '' : 'hover:opacity-80'}`} style={activeIntegration === 'all' ? { background: 'var(--os-ember)', borderColor: 'var(--os-ember)', color: 'var(--os-on-ember)' } : { borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' }}>
          All
        </button>
        {integrations.filter((i) => i.enabled && i.provides_calendar).map((i) => {
          const meta = integrationMeta(i.type);
          const active = activeIntegration === i.type;
          return (
            <button key={i.type} onClick={() => setActiveIntegration(i.type)} className="flex min-h-11 items-center gap-2 rounded-full border px-4 text-xs font-bold transition" style={active ? { background: meta.color, borderColor: meta.color, color: textOn(meta.color) } : { borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' }}>
              <span className="h-2 w-2 rounded-full" style={{ background: meta.color }} />
              {meta.label}
            </button>
          );
        })}
      </div>

      {/* VIEWS */}
      {view === 'agenda' && (
        <div className="mx-auto max-w-3xl">
          {days.map((day) => {
            const key = ymd(day);
            const evs = byDay.get(key) ?? [];
            if (evs.length === 0) return null;
            const isToday = key === todayKey;
            const fullDate = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });
            return (
              <section key={key} className="pb-6">
                <button
                  onClick={() => openDay(key)}
                  aria-label={`Open ${fullDate}`}
                  className="group flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 border-b pb-2 text-left"
                  style={{ borderColor: 'var(--os-line)' }}
                >
                  {isToday && (
                    <span className="rounded-full px-2 py-0.5 text-xs font-black uppercase tracking-widest" style={{ background: 'var(--os-ember)', color: 'var(--os-on-ember)' }}>Today</span>
                  )}
                  <span className="os-display text-lg font-bold leading-none" style={{ color: 'var(--os-ink)' }}>
                    {day.toLocaleDateString('en-US', { weekday: 'long' })}
                  </span>
                  <span className="text-sm font-semibold leading-none" style={{ color: 'var(--os-ink-soft)' }}>
                    {day.toLocaleDateString('en-US', { month: 'long', day: 'numeric' })}
                  </span>
                  <DayWeather dateKey={key} />
                  <span className="ml-auto text-xs font-semibold tabular-nums" style={{ color: 'var(--os-ink-faint)' }}>
                    {evs.length} {evs.length === 1 ? 'event' : 'events'}
                  </span>
                  <ChevronRight size={14} className="shrink-0 opacity-40 transition-opacity group-hover:opacity-100" style={{ color: 'var(--os-ink-faint)' }} aria-hidden="true" />
                </button>
                <div className="mt-2">
                  {evs.map((ev, idx) => (
                    <AgendaEventRow key={`${ev.summary}-${idx}`} ev={ev} onSelect={setEditing} people={people} />
                  ))}
                </div>
              </section>
            );
          })}
          {visibleEvents.length === 0 && !isLoading && !error && (
            <div className="mt-16 flex flex-col items-center gap-2 text-center">
              <CalIcon size={28} aria-hidden="true" style={{ color: 'var(--os-ink-faint)' }} />
              <p className="os-display text-2xl" style={{ color: 'var(--os-ink-faint)' }}>Nothing on the agenda</p>
              <p className="text-sm" style={{ color: 'var(--os-ink-soft)' }}>Enjoy the quiet - or add something below.</p>
            </div>
          )}
        </div>
      )}

      {/* Clipped by its holder, so it never makes the page wider. */}
      <div className="relative h-0 overflow-hidden" aria-hidden="true">
        <span ref={probeRef} className="invisible absolute left-0 top-0 block h-px w-[calc(48em+157px)] text-xs" />
      </div>

      {view === 'day' && (
        <div className="mx-auto max-w-3xl">
          <div className="mb-4 border-b pb-3" style={{ borderColor: 'var(--os-line)' }}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              {dayKey === todayKey && (
                <span className="rounded-full px-2 py-0.5 text-xs font-black uppercase tracking-widest" style={{ background: 'var(--os-ember)', color: 'var(--os-on-ember)' }}>Today</span>
              )}
              <h4 className="os-display text-3xl font-bold leading-none" style={{ color: 'var(--os-ink)' }}>
                {focused.toLocaleDateString('en-US', { weekday: 'long' })}
              </h4>
              <span className="text-sm font-semibold" style={{ color: 'var(--os-ink-soft)' }}>
                {focused.toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' })}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <DayWeather dateKey={dayKey} variant="full" />
              <span className="ml-auto text-xs font-semibold tabular-nums" style={{ color: 'var(--os-ink-faint)' }}>
                {dayEvents.length} {dayEvents.length === 1 ? 'event' : 'events'}
              </span>
            </div>
          </div>
          <div className="flex flex-col">
            {dayEvents.map((ev, idx) => (
              <AgendaEventRow key={`${ev.summary}-${idx}`} ev={ev} onSelect={setEditing} people={people} />
            ))}
          </div>
          {dayEvents.length === 0 && (
            <div className="mt-12 flex flex-col items-center gap-4 text-center">
              <div className="os-display text-3xl" style={{ color: 'var(--os-ink-faint)' }}>A clear day</div>
              <button onClick={addOnFocusedDay} className="min-h-11 rounded-full px-5 py-2.5 text-sm font-bold text-[var(--os-on-ember)]" style={{ background: 'var(--os-ember)' }}><Plus size={16} className="inline mr-1" />Add something</button>
            </div>
          )}
        </div>
      )}

      {view === 'week' && (
        isMobile ? (
          <MobileDayList days={days} byDay={byDay} todayKey={todayKey} people={people} onSelect={setEditing} onSelectDay={(key) => openDay(key)} />
        ) : (
        <div className="grid grid-cols-7 gap-1 xl:gap-2">
          {days.map((day) => {
            const key = ymd(day);
            const evs = byDay.get(key) ?? [];
            const isToday = key === todayKey;
            const fullDate = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });
            return (
              <div
                key={key}
                className="flex min-h-0 min-w-0 flex-col rounded-2xl border p-1 xl:p-1.5"
                style={isToday
                  ? { background: 'var(--os-sun-soft)', borderColor: 'var(--os-ember)' }
                  : { background: 'var(--os-card)', borderColor: 'var(--os-line)' }}
              >
                <button
                  onClick={() => openDay(key)}
                  aria-label={`Open ${fullDate}`}
                  className="group mb-2 flex min-h-11 w-full flex-wrap items-center gap-x-1.5 gap-y-1 border-b pb-2 text-left"
                  style={{ borderColor: isToday ? 'var(--os-sun)' : 'var(--os-line)' }}
                >
                  <span className="text-xs font-bold uppercase tracking-wider" style={{ color: isToday ? 'var(--os-ember-deep)' : 'var(--os-ink-faint)' }}>
                    {day.toLocaleDateString('en-US', { weekday: 'short' })}
                  </span>
                  <span
                    className={`flex h-7 min-w-7 items-center justify-center rounded-full px-1 os-display text-lg font-bold ${isToday ? 'text-[var(--os-on-ember)]' : ''}`}
                    style={isToday ? todayNum : { color: 'var(--os-ink)' }}
                  >
                    {day.getDate()}
                  </span>
                  <DayWeather dateKey={key} className="ml-auto" />
                </button>
                <div className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto">
                  {evs.map((ev, idx) => <WeekEventRow key={`${ev.summary}-${idx}`} ev={ev} onSelect={setEditing} people={people} />)}
                </div>
              </div>
            );
          })}
        </div>
        )
      )}

      {view === 'month' && (
        isMobile ? (
          <MobileMonthGrid days={days} byDay={byDay} focused={focused} todayKey={todayKey} people={people} onSelectDay={(key) => openDay(key)} />
        ) : (
        <div className="flex flex-col">
          <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
            {integrations.filter((i) => i.enabled).map((i) => {
              const meta = integrationMeta(i.type);
              const hard = i.available === false && !i.soft;
              const soft = i.available === false && i.soft;
              return (
                <span key={i.type} className="flex items-center gap-1.5 text-xs font-semibold" style={{ color: hard || soft ? 'var(--os-ink-faint)' : 'var(--os-ink-soft)', opacity: soft ? 0.7 : 1 }}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ background: hard ? 'var(--os-ink-faint)' : meta.color }} />
                  {meta.label}{soft ? ' | no data' : hard ? ' | unreachable' : ''}
                </span>
              );
            })}
          </div>
          <div className="grid grid-cols-7 gap-x-1 pb-1 xl:gap-x-2">
            {WEEKDAYS.map((w) => <div key={w} className="px-2 text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-faint)' }}>{w}</div>)}
          </div>
          <div className="grid flex-1 grid-cols-7 gap-1 xl:gap-2">
            {days.map((day) => {
              const key = ymd(day);
              const evs = byDay.get(key) ?? [];
              const isToday = key === todayKey;
              const inMonth = day.getMonth() === focused.getMonth();
              const overflow = evs.length - 3;
              return (
                <button
                  key={key}
                  onClick={() => openDay(key)}
                  className="flex min-w-0 flex-col rounded-xl border p-1 text-left xl:p-1.5"
                  style={isToday
                    ? { background: 'var(--os-sun-soft)', borderColor: 'var(--os-ember)' }
                    : inMonth
                      ? { background: 'var(--os-card)', borderColor: 'var(--os-line)' }
                      : { background: 'var(--os-paper-deep)', borderColor: 'var(--os-line)', opacity: 0.65 }}
                >
                  <span className="mb-1 flex flex-wrap items-center justify-between gap-1">
                    <span
                      className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full os-display text-sm font-bold ${isToday ? 'text-[var(--os-on-ember)]' : ''}`}
                      style={isToday ? todayNum : { color: inMonth ? 'var(--os-ink)' : 'var(--os-ink-faint)' }}
                    >
                      {day.getDate()}
                    </span>
                    <DayWeather dateKey={key} />
                  </span>
                  <span className="flex flex-col gap-0.5">
                    {evs.slice(0, 3).map((ev, idx) => {
                      const ad = isAllDay(ev);
                      const c = calendarColor(ev.calendar, people);
                      return (
                        <span
                          key={idx}
                          role="button"
                          tabIndex={0}
                          onClick={(e) => { e.stopPropagation(); setEditing(ev); }}
                          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); setEditing(ev); } }}
                          title={calendarLabel(ev.calendar, people)}
                          className="block w-full cursor-pointer rounded px-1 py-0.5 text-xs font-semibold hover:bg-[var(--os-paper-deep)]"
                        >
                          {/* The time stands above the title: beside it the title had room for three letters. */}
                          <span className="flex items-center gap-1">
                            <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: c }} aria-hidden="true" />
                            <span className="whitespace-nowrap font-bold tabular-nums" style={{ color: 'var(--os-ink-faint)' }}>{ad ? 'All day' : formatTimeCompact(ev.start_time)}</span>
                          </span>
                          <span className="block [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink)' }}>{ev.summary}</span>
                        </span>
                      );
                    })}
                    {overflow > 0 && <span className="px-1 text-xs font-semibold" style={{ color: 'var(--os-ink-faint)' }}>+{overflow} more</span>}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        )
      )}

      {isLoading && <p className="text-sm" style={{ color: 'var(--os-ink-soft)' }}>Loading your agenda...</p>}
      {error && <p className="text-sm" style={{ color: 'var(--os-ember-deep)' }}>Failed to load calendar.</p>}
      {unavailable.length > 0 && (
        <div className="my-3 flex items-center gap-2 rounded-xl border px-3 py-2 text-xs" style={{ background: 'var(--os-sun-soft)', borderColor: 'var(--os-sun)', color: 'var(--os-ink)' }}>
          <RefreshIcon size={14} className="animate-spin" />
          {unavailable.map((i) => integrationMeta(i.type).label).join(', ')} temporarily unreachable; showing cached events and retrying.
        </div>
      )}
      {softUnavailable.length > 0 && (
        <p className="my-2 text-xs italic" style={{ color: 'var(--os-ink-faint)' }}>
          {softUnavailable.map((i) => integrationMeta(i.type).label).join(', ')} returned no events; retrying quietly.
        </p>
      )}

      {/* Add event */}
      <div className="mt-6 rounded-2xl border p-4" style={{ background: 'var(--os-panel-bg)', borderColor: 'var(--os-line)' }}>
        <p className="mb-3 text-xs font-black uppercase tracking-widest" style={{ color: 'var(--os-ink-faint)' }}>Add Event</p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
          <input ref={addTitleRef} type="text" value={summary} onChange={(e) => setSummary(e.target.value)} aria-label="Event title" className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none" style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }} placeholder="Event title" />
          <input type="text" value={startInput} onChange={(e) => setStartInput(e.target.value)} aria-label="Event time" className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none" style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }} placeholder="e.g. 2pm today" />
          <div className="flex gap-2">
            <select aria-label="Target calendar" value={addIntegration} onChange={(e) => setAddIntegration(e.target.value)} className="min-h-11 min-w-0 flex-1 rounded-xl border px-3 py-2 text-base outline-none" style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}>
              <option value="">Default ({integrationMeta(detail?.default).label})</option>
              {writable.map((i) => <option key={i.type} value={i.type}>{integrationMeta(i.type).label}</option>)}
            </select>
            <button disabled={addMutation.isPending || !!addWhenProblem} onClick={() => { if (!summary.trim() || !startInput.trim()) { toast.error('Enter a title and time'); return; } addMutation.mutate(); }} className="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-xl px-4 text-xs font-black uppercase tracking-widest text-[var(--os-on-ember)] disabled:opacity-60" style={{ background: 'var(--os-ember)' }}><Plus size={14} />Add</button>
          </div>
        </div>
        {addWhenProblem && (
          <p role="alert" className="mt-2 text-xs font-semibold" style={{ color: 'var(--os-ember-deep)' }}>{addWhenProblem}</p>
        )}
      </div>

      {showSources && (
        <div className="mt-6 rounded-2xl border p-4 space-y-4" style={{ background: 'var(--os-panel-bg)', borderColor: 'var(--os-line)' }}>
          <div className="flex items-center justify-between">
            <p className="text-sm font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>Connected Sources</p>
            <button onClick={() => setShowSources(false)} aria-label="Close sources" className="flex h-11 w-11 items-center justify-center" style={{ color: 'var(--os-ink-soft)' }}><X size={16} /></button>
          </div>
          {integrations.map((i) => {
            const meta = integrationMeta(i.type);
            const isDisabled = disabledSet.has(i.type);
            const isHardDown = i.available === false && !i.soft;
            const isSoftDown = i.available === false && i.soft;
            return (
              <div key={i.type} className="flex items-center justify-between rounded-xl border p-3" style={{ background: 'var(--os-panel-bg)', borderColor: 'var(--os-line)', opacity: isHardDown && !isDisabled ? 0.6 : 1 }}>
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: isHardDown ? 'var(--os-ink-faint)' : meta.color }} />
                  <div>
                    <p className="text-sm font-bold" style={{ color: 'var(--os-ink)' }}>{meta.label}{isHardDown ? ' (temporarily unreachable)' : ''}</p>
                    <p className="text-xs" style={{ color: isSoftDown ? 'var(--os-ink-faint)' : 'var(--os-ink-soft)' }}>{isDisabled ? 'Disabled' : i.writable ? 'Read & write' : 'Read-only'}{isSoftDown ? ' | no data, retrying' : isHardDown ? ' | retrying' : ''}</p>
                  </div>
                </div>
                <button onClick={() => toggleDisabledMutation.mutate(i.type)} disabled={toggleDisabledMutation.isPending} className="flex min-h-11 items-center gap-1 rounded-full border px-4 text-xs font-bold transition disabled:opacity-50" style={isDisabled ? { borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' } : { borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' }}>
                  {isDisabled ? <Check size={12} /> : null}{isDisabled ? 'Enable' : 'Disable'}
                </button>
              </div>
            );
          })}
          <div className="pt-2 border-t" style={{ borderColor: 'var(--os-line)' }}>
            <label className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>Phone reminders</span>
              <select aria-label="Event reminder" value={reminderMinutes} onChange={(e) => reminderMutation.mutate(Number(e.target.value))} className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none" style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}>
                {[...new Set([...REMINDER_CHOICES, reminderMinutes])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{m === 0 ? 'Off' : `${m} min before`}</option>)}
              </select>
            </label>
            <p className="mt-1 text-xs" style={{ color: 'var(--os-ink-faint)' }}>All-day events remind at 8:00 am. Times in {deviceZone}.</p>
          </div>
          <div className="pt-2 border-t" style={{ borderColor: 'var(--os-line)' }}>
            <p className="mb-2 text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>iCal Subscriptions</p>
            <div className="flex gap-2">
              <input type="url" value={icalUrl} onChange={(e) => setIcalUrl(e.target.value)} aria-label="iCal feed URL" className="min-h-11 min-w-0 flex-1 rounded-xl border px-3 py-2 text-base outline-none" style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }} placeholder="Feed link" />
              <button onClick={() => { if (!icalUrl.trim()) { toast.error('Enter a .ics URL'); return; } addIcalMutation.mutate(icalUrl.trim()); }} disabled={addIcalMutation.isPending}
                  className="inline-flex min-h-11 items-center gap-1 rounded-xl px-4 text-xs font-black uppercase tracking-widest text-[var(--os-on-ember)] disabled:opacity-50" style={{ background: 'var(--os-ember)' }}><Plus size={12} />Add</button>
            </div>
            {(settingsData?.settings?.ical_urls ?? []).map((u) => {
              const visible = icalVisibility[u] !== false;
              return (
                <div key={u} className="mt-2 flex items-center gap-2">
                  <p className="min-w-0 flex-1 text-xs [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink-soft)' }}>{u}</p>
                  <button
                    onClick={() => feedVisibilityMutation.mutate({ url: u, visible: !visible })}
                    disabled={feedVisibilityMutation.isPending}
                    aria-label={`${visible ? 'Hide' : 'Show'} ${u}`}
                    aria-pressed={visible}
                    className="min-h-11 shrink-0 rounded-full border px-3 text-xs font-bold disabled:opacity-50"
                    style={{ borderColor: 'var(--os-line)', color: 'var(--os-ink-soft)' }}
                  >
                    {visible ? 'Visible' : 'Hidden'}
                  </button>
                  <button onClick={() => removeIcalMutation.mutate(u)} disabled={removeIcalMutation.isPending} aria-label={`Remove ${u}`} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full disabled:opacity-50" style={{ color: 'var(--os-ink-soft)' }}><X size={14} /></button>
                </div>
              );
            })}
            <p className="mt-1 text-xs" style={{ color: 'var(--os-ink-faint)' }}>Hidden feeds stay subscribed but leave the household agenda and Daily Brief.</p>
          </div>
          <div className="pt-2 border-t" style={{ borderColor: 'var(--os-line)' }}>
            <p className="mb-1 text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>Duplicate events</p>
            <label className="flex items-center gap-2 text-xs" style={{ color: 'var(--os-ink-soft)' }}>
              <input
                type="checkbox"
                checked={priorityWins}
                onChange={(e) => priorityWinsMutation.mutate(e.target.checked)}
                disabled={priorityWinsMutation.isPending}
                aria-label="Highest-priority source wins duplicate events"
              />
              When the same event appears in more than one source, the highest-priority source wins.
            </label>
          </div>
          <div className="pt-2 border-t" style={{ borderColor: 'var(--os-line)' }}>
            <p className="mb-2 text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--os-ink-soft)' }}>Private calendars</p>
            <p className="mb-2 text-xs" style={{ color: 'var(--os-ink-faint)' }}>
              Owner-only CalDAV calendars (Nextcloud, MailCow/SOGo or generic). Only you can see them -- not in the shared agenda or Daily Brief. Passwords are stored encrypted on the server.
            </p>
            {privateCalendars.map((c, i) => (
              <div key={`${c.kind}-${c.base_url}-${i}`} className="mb-2 flex items-center gap-2">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink)' }}>
                    {c.label || integrationMeta(c.kind).label}
                    {c.read_only ? ' (read-only)' : ''}
                  </p>
                  <p className="text-xs [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink-soft)' }}>{c.base_url} - {c.username}{c.has_password ? '' : ' - no password'}</p>
                </div>
                <button onClick={() => removePrivateMutation.mutate(i)} disabled={removePrivateMutation.isPending} aria-label={`Remove private calendar ${c.base_url}`} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full disabled:opacity-50" style={{ color: 'var(--os-ink-soft)' }}><X size={14} /></button>
              </div>
            ))}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <select
                aria-label="Private calendar provider"
                value={privateForm.kind}
                onChange={(e) => setPrivateForm({ ...privateForm, kind: e.target.value })}
                className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none"
                style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
              >
                {PRIVATE_CALENDAR_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
              </select>
              <input
                type="url"
                value={privateForm.base_url}
                onChange={(e) => setPrivateForm({ ...privateForm, base_url: e.target.value })}
                aria-label="Private calendar host"
                className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none"
                style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
                placeholder="Server address"
              />
              <input
                type="text"
                value={privateForm.username}
                onChange={(e) => setPrivateForm({ ...privateForm, username: e.target.value })}
                aria-label="Private calendar username"
                className="min-h-11 rounded-xl border px-3 py-2 text-base outline-none"
                style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
                placeholder="Account username"
              />
              <PasswordField
                value={privateForm.password}
                onChange={(e) => setPrivateForm({ ...privateForm, password: e.target.value })}
                aria-label="Private calendar password"
                className="min-h-11 w-full rounded-xl border px-3 py-2 text-base outline-none"
                style={{ borderColor: 'var(--os-line)', background: 'var(--os-input-bg)', color: 'var(--os-ink)' }}
                placeholder="App password"
              />
            </div>
            <div className="mt-2 flex items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-xs" style={{ color: 'var(--os-ink-soft)' }}>
                <input
                  type="checkbox"
                  checked={privateForm.read_only}
                  onChange={(e) => setPrivateForm({ ...privateForm, read_only: e.target.checked })}
                  aria-label="Private calendar is read-only"
                />
                Read-only
              </label>
              <button
                onClick={() => {
                  if (!privateForm.base_url.trim() || !privateForm.username.trim() || !privateForm.password.trim()) { toast.error('Enter the host, username and password'); return; }
                  savePrivateMutation.mutate();
                }}
                disabled={savePrivateMutation.isPending}
                className="inline-flex min-h-11 items-center gap-1 rounded-xl px-4 text-xs font-black uppercase tracking-widest text-[var(--os-on-ember)] disabled:opacity-50"
                style={{ background: 'var(--os-ember)' }}
              ><Plus size={12} />Add private calendar</button>
            </div>
          </div>
          <div className="border-t pt-4" style={{ borderColor: 'var(--os-line)' }}>
            <p className="mb-3 text-xs font-black uppercase tracking-widest" style={{ color: 'var(--os-ink-faint)' }}>People</p>
            <PeoplePanel key={people.map((p) => p.id).join('|')} people={people} discovered={discovered} onSave={(p) => savePeopleMutation.mutate(p)} />
          </div>
        </div>
      )}
      {editing && (
        <EditEventModal
          event={editing}
          onClose={() => setEditing(null)}
          people={people}
          // Honor server-side capability metadata (can_edit / read_only_reason);
          // fall back to the integration-level writable flag. UI hiding is never
          // the only enforcement -- the gateway/execution path refuses writes.
          readOnly={
            editing.can_edit === false ||
            Boolean(editing.read_only_reason) ||
            !integrations.some((i) => i.type === editing.integration && i.writable)
          }
        />
      )}
    </section>
  );
};

export default CalendarApp;
