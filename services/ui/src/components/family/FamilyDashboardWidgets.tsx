import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, CalendarClock, Coins, ListChecks, Star } from 'lucide-react';
import { api } from '../../services/api';
import type { CalendarEvent } from '../../types/widget';
import type { AllowanceRule, BibleDailyResponse, BibleVerseOfDay } from '../../types/api';
import { formatRelativeTime, isUpcoming } from '../../lib/eventTiming';
import CelebrationWidget from './CelebrationWidget';

/**
 * The family's four dashboard widgets, compact enough for the hub.
 *
 * These read the same `/api/bible/daily`, stars, Skylight chores and calendar
 * endpoints as the full dashboard cards, so the hub never disagrees with the
 * Home page. Each card is a link to the full surface behind it.
 */

interface NextEvent {
  summary: string;
  start_time: string;
  end_time?: string;
}

function parseStringEvent(line: string): NextEvent | null {
  const match = line.match(/^-\s+\[([^\]]+)\]\s+(.*?)(?:\s+\(([^)]+)\))?$/);
  if (!match) return null;
  const [, dateTimeStr, summary] = match;

  let start = new Date(dateTimeStr);
  if (Number.isNaN(start.getTime())) {
    const parts = dateTimeStr.match(/^(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2})\s+(AM|PM)$/i);
    if (parts) {
      const [, y, m, d, hh, mm, period] = parts;
      let hour = parseInt(hh, 10);
      if (period.toUpperCase() === 'PM' && hour < 12) hour += 12;
      if (period.toUpperCase() === 'AM' && hour === 12) hour = 0;
      start = new Date(parseInt(y, 10), parseInt(m, 10) - 1, parseInt(d, 10), hour, parseInt(mm, 10));
    }
  }
  if (Number.isNaN(start.getTime())) return null;
  return { summary, start_time: start.toISOString() };
}

/** `null` means the response could not be understood, as opposed to a valid empty list. */
function parseEvents(result: unknown): NextEvent[] | null {
  if (!result || typeof result !== 'object') return null;
  const payload = result as { status?: unknown; message?: unknown; events?: unknown };
  if (payload.status !== 'SUCCESS') return null;

  if (Array.isArray(payload.events)) {
    return payload.events.flatMap((raw): NextEvent[] => {
      if (!raw || typeof raw !== 'object') return [];
      const event = raw as Partial<CalendarEvent>;
      if (typeof event.summary !== 'string' || typeof event.start_time !== 'string') return [];
      if (Number.isNaN(new Date(event.start_time).getTime())) return [];
      return [{
        summary: event.summary,
        start_time: event.start_time,
        end_time: typeof event.end_time === 'string' ? event.end_time : undefined,
      }];
    });
  }

  if (typeof payload.message === 'string') {
    return payload.message
      .split('\n')
      .map(parseStringEvent)
      .filter((event): event is NextEvent => event !== null);
  }

  return [];
}

function verseFrom(day: BibleDailyResponse | undefined): BibleVerseOfDay | null {
  const verse = day?.verse_of_day;
  if (!verse || typeof verse !== 'object' || 'error' in verse) return null;
  if (typeof verse.reference !== 'string' || typeof verse.text !== 'string') return null;
  return verse;
}

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

function allowanceSchedule(rule: AllowanceRule): string {
  if (rule.frequency === 'weekly') {
    const day = typeof rule.day_of_week === 'number' ? WEEKDAYS[rule.day_of_week] ?? null : null;
    return day ? `Every ${day}` : 'Weekly';
  }
  const dom = typeof rule.day_of_month === 'number' ? rule.day_of_month : null;
  return dom ? `Day ${dom} each month` : 'Monthly';
}

function allowancePrimary(rules: AllowanceRule[]): string {
  const active = rules.filter((r) => r.enabled);
  if (active.length === 0) return 'No allowance set';
  if (active.length === 1) {
    const r = active[0];
    const freq = r.frequency === 'weekly' ? 'weekly' : 'monthly';
    return `${r.stars} star${r.stars === 1 ? '' : 's'} ${freq}`;
  }
  const total = active.reduce((sum, r) => sum + (Number(r.stars) || 0), 0);
  return `${total} stars scheduled`;
}

function allowanceDetail(rules: AllowanceRule[]): string {
  const active = rules.filter((r) => r.enabled);
  if (active.length === 0) return 'Recurring star allowance';
  if (active.length === 1) return allowanceSchedule(active[0]);
  return `${active.length} active rules`;
}

function StarCount({ value }: { value: number }) {
  const reduceMotion = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const [shown, setShown] = useState(value);
  const raf = useRef<number | null>(null);

  useEffect(() => {
    if (reduceMotion || typeof requestAnimationFrame !== 'function') return;
    const duration = 700;
    let start: number | null = null;
    const tick = (now: number) => {
      if (start === null) {
        start = now;
        setShown(0);
      }
      const t = Math.min(1, (now - (start ?? now)) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(Math.round(eased * value));
      if (t < 1) raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => {
      if (raf.current !== null) cancelAnimationFrame(raf.current);
    };
  }, [value, reduceMotion]);

  const display = reduceMotion ? value : shown;
  return <>{display} star{display === 1 ? '' : 's'}</>;
}

export default function FamilyDashboardWidgets() {
  const choresQuery = useQuery({
    queryKey: ['family-dashboard-chores'],
    queryFn: async () => {
      const response = await api.getSkylightChores('today');
      if (!response || response.status !== 'SUCCESS' || !Array.isArray(response.chores)) return null;
      return response.chores.map((chore) => ({
        title: typeof chore.title === 'string' && chore.title.trim() ? chore.title.trim() : 'Chore',
        completed: Boolean(chore.completed),
      }));
    },
    staleTime: 60_000,
  });

  const starsQuery = useQuery({
    queryKey: ['stars', 'me'],
    queryFn: () => api.getStars(),
    staleTime: 60_000,
  });

  const eventQuery = useQuery({
    queryKey: ['family-dashboard-next-event'],
    queryFn: async () => {
      const events = parseEvents(await api.getCalendarEvents());
      if (!events) return null;
      const nowMs = Date.now();
      const next = events
        .filter((event) => isUpcoming(event, nowMs))
        .sort((a, b) => new Date(a.start_time).getTime() - new Date(b.start_time).getTime())[0] ?? null;
      return { next };
    },
    staleTime: 60_000,
  });

  const verseQuery = useQuery({
    queryKey: ['bible-daily'],
    queryFn: () => api.getBibleDaily(),
    staleTime: 30 * 60 * 1000,
  });

  const allowanceQuery = useQuery({
    queryKey: ['allowances', 'me'],
    queryFn: async () => {
      const response = await api.getAllowances();
      return Array.isArray(response?.rules) ? (response.rules as AllowanceRule[]) : null;
    },
    staleTime: 60_000,
  });

  const chores = choresQuery.data ?? null;
  const stars = typeof starsQuery.data?.stars === 'number' && Number.isFinite(starsQuery.data.stars)
    ? starsQuery.data.stars
    : null;
  const eventResult = eventQuery.data ?? null;
  const nextEvent = eventResult?.next ?? null;
  const verse = verseFrom(verseQuery.data);
  const allowanceRules = allowanceQuery.data ?? null;

  const choresDone = chores?.filter((chore) => chore.completed).length ?? 0;
  const nextChore = chores?.find((chore) => !chore.completed);

  let choresPrimary = 'Unavailable';
  let choresDetail = 'Open the dashboard';
  if (choresQuery.isLoading) {
    choresPrimary = 'Loading...';
  } else if (chores) {
    choresPrimary = chores.length === 0 ? 'No chores today' : `${choresDone}/${chores.length} done`;
    choresDetail = chores.length === 0
      ? 'Nothing on today\'s list'
      : nextChore?.title ?? 'All done for today';
  }

  let starsPrimary = 'Unavailable';
  let starsDetail = 'View achievements';
  if (starsQuery.isLoading) {
    starsPrimary = 'Loading...';
  } else if (stars !== null) {
    starsPrimary = `${stars} star${stars === 1 ? '' : 's'}`;
    starsDetail = 'Family star balance';
  }

  let allowancePrimaryText = 'Unavailable';
  let allowanceDetailText = 'Recurring star allowance';
  if (allowanceQuery.isLoading) {
    allowancePrimaryText = 'Loading...';
  } else if (allowanceRules) {
    allowancePrimaryText = allowancePrimary(allowanceRules);
    allowanceDetailText = allowanceDetail(allowanceRules);
  }

  let eventPrimary = 'Unavailable';
  let eventDetail = 'Open calendar';
  if (eventQuery.isLoading) {
    eventPrimary = 'Loading...';
  } else if (eventResult) {
    eventPrimary = nextEvent?.summary ?? 'No upcoming events';
    eventDetail = nextEvent
      ? formatRelativeTime(
          new Date(nextEvent.start_time),
          nextEvent.end_time ? new Date(nextEvent.end_time) : undefined,
        )
      : 'Open calendar';
  }

  const verseTo = verse ? `/bible?ref=${encodeURIComponent(verse.reference)}` : '/bible';
  let versePrimary = 'Unavailable';
  let verseDetail = 'Open the Bible';
  if (verseQuery.isLoading) {
    versePrimary = 'Loading...';
  } else if (verse) {
    versePrimary = verse.reference;
    verseDetail = verse.text;
  } else if (verseQuery.data) {
    versePrimary = 'No verse today';
  }

  const cards = [
    {
      key: 'chores',
      to: '/',
      icon: ListChecks,
      label: 'Chores',
      primary: choresPrimary,
      detail: choresDetail,
      color: 'text-emerald-300',
    },
    {
      key: 'stars',
      to: '/fitness',
      icon: Star,
      label: 'Stars',
      primary: starsPrimary,
      detail: starsDetail,
      color: 'text-amber-300',
    },
    {
      key: 'allowance',
      to: '/fitness',
      icon: Coins,
      label: 'Allowance',
      primary: allowancePrimaryText,
      detail: allowanceDetailText,
      color: 'text-lime-300',
    },
    {
      key: 'event',
      to: '/calendar',
      icon: CalendarClock,
      label: 'Next event',
      primary: eventPrimary,
      detail: eventDetail,
      color: 'text-sky-300',
    },
    {
      key: 'verse',
      to: verseTo,
      icon: BookOpen,
      label: 'Verse',
      primary: versePrimary,
      detail: verseDetail,
      color: 'text-purple-300',
    },
  ];

  return (
    <section
      aria-label="Family dashboard"
      data-testid="family-dashboard-widgets"
      className="min-w-0 shrink-0"
    >
      <div className="flex w-full min-w-0 snap-x snap-proximity gap-2 overflow-x-auto pb-1 [scrollbar-width:none] md:flex md:overflow-x-auto md:pb-1 lg:grid lg:w-full lg:grid-cols-[repeat(auto-fit,minmax(9.5em,1fr))] lg:overflow-visible lg:pb-0">
        {cards.map(({ key, to, icon: Icon, label, primary, detail, color }) => (
          <Link
            key={key}
            to={to}
            data-testid={`family-widget-${key}`}
            className="glass-panel group flex min-h-14 w-max min-w-[9.25rem] max-w-[min(18em,75vw)] shrink-0 snap-start items-center gap-2 rounded-2xl border border-white/10 p-2.5 transition-all hover:border-purple-400/40 hover:bg-white/[0.04] sm:min-h-16 sm:min-w-[11rem] sm:gap-2.5 sm:p-3 lg:w-auto lg:min-w-0 lg:max-w-none"
          >
            <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-slate-950/50 ${color} sm:h-9 sm:w-9`}>
              <Icon size={16} />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-xs font-semibold uppercase tracking-wider text-slate-400">{label}</span>
              <span className="mt-0.5 block text-sm font-bold leading-snug text-white">
                {key === 'stars' && typeof stars === 'number' ? <StarCount value={stars} /> : primary}
              </span>
              <span className="block text-xs leading-normal text-slate-400">{detail}</span>
            </span>
          </Link>
        ))}
        <CelebrationWidget />
      </div>
    </section>
  );
}
