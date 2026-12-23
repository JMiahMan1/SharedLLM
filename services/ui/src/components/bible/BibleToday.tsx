import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bell,
  BellOff,
  BookOpen,
  BookOpenText,
  ChevronRight,
  Copy,
  ExternalLink,
  Flame,
  Sparkles,
  Shield,
  Star,
} from 'lucide-react';
import { api } from '../../services/api';
import { useHaptics } from '../../hooks/useHaptics';
import type { BibleVerseOfDay } from '../../types/api';
import BiblePlans from './BiblePlans';
import VerseContextPanel from './VerseContextPanel';
import { pageStyle } from './readingPage';

interface BibleTodayProps {
  onOpenRef: (ref: string) => void;
  /** The reader's page tone, so the verse reads the same as in the reader. */
  page?: string;
  /** Daily reminder time ("HH:MM"), empty when off. */
  reminderTime?: string;
  onReminderTime?: (value: string) => void;
  /** The saved per-user devotional work (e.g. "book:2"); empty for built-in sources. */
  devotionalWork?: string;
  onDevotionalWork?: (value: string) => void;
}

/**
 * Verse of the Day as the hero of the tab, plus today's devotional, the way
 * the Bible App puts them at the top of Home.
 *
 * At most one streak message is shown at a time -- welcome back, a milestone,
 * or a grace-day offer -- because three cards talking about the streak at
 * once contradicted itself ("3 day streak", "Welcome back...", "3 days!").
 * The verse of the day carries the one Read action; everything else is quiet.
 *
 * A devotional source that is not configured is reported here with the setting
 * to fix rather than leaving an empty card -- an empty devotional looks like a
 * bug and reads as a broken product.
 */
export default function BibleToday({
  onOpenRef,
  page,
  reminderTime = '',
  onReminderTime,
  devotionalWork: savedWork,
  onDevotionalWork,
}: BibleTodayProps) {
  const { trigger } = useHaptics();
  // Outside Bible.tsx there is no saved preference, so the picker still works
  // for the visit; with one, choosing a book becomes the reader's default.
  const [localWork, setLocalWork] = useState('');
  const devotionalWork = savedWork ?? localWork;
  const changeWork = (value: string) => {
    setLocalWork(value);
    onDevotionalWork?.(value);
  };
  const works = useQuery({
    queryKey: ['bible-devotional-works'],
    queryFn: () => api.getBibleDevotionalWorks(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
  const { data, isLoading, error } = useQuery({
    queryKey: ['bible-daily', devotionalWork],
    queryFn: () => api.getBibleDaily(devotionalWork || undefined),
    staleTime: 30 * 60 * 1000,
    retry: 1,
  });

  const failure = error instanceof Error ? error.message : null;
  const vod = data?.verse_of_day;
  const verse = vod && !('error' in vod) ? vod : null;
  const verseError = vod && 'error' in vod ? vod.error : null;
  const entry = data?.devotional?.entry ?? null;
  const skipped = data?.devotional?.skipped ?? [];
  const streaks = data?.streaks;
  const graceDayAvailable = streaks && streaks.read_streak_current > 0 && streaks.read_streak_current < 100 && streaks.grace_day_used !== true;

  // Welcome-back verse: show when returning after a break (streak is 0 but days_read > 0).
  // The card is gated on the state, not on the cached verse, so a verse fetched
  // earlier never lingers next to a live streak.
  const showWelcomeBack = streaks && streaks.read_streak_current === 0 && streaks.days_read > 0;
  const { data: welcomeBackVerse } = useQuery({
    queryKey: ['bible-welcome-back'],
    queryFn: () => api.getBibleWelcomeBackVerse(),
    enabled: showWelcomeBack,
    staleTime: 24 * 60 * 60 * 1000, // 24 hours
  });

  // Streak milestone verse: show when hitting a milestone (1, 3, 7, 14, 30, 100).
  const currentStreak = streaks?.read_streak_current ?? 0;
  const milestones = [1, 3, 7, 14, 30, 100];
  const hitMilestone = milestones.includes(currentStreak);
  const { data: milestoneVerse } = useQuery({
    queryKey: ['bible-streak-milestone', currentStreak],
    queryFn: () => api.getBibleStreakMilestoneVerse(currentStreak),
    enabled: hitMilestone,
    staleTime: 24 * 60 * 60 * 1000,
  });

  // Grace day mutation
  const queryClient = useQueryClient();
  const useGraceDayMutation = useMutation({
    mutationFn: () => api.useBibleGraceDay(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['bible-daily'] });
      queryClient.invalidateQueries({ queryKey: ['bible-stats'] });
    },
  });

  // Daily encouragement verse for the reminder section
  const { data: dailyEncouragement } = useQuery({
    queryKey: ['bible-daily-encouragement'],
    queryFn: () => api.getBibleDailyEncouragement(),
    staleTime: 24 * 60 * 60 * 1000,
  });

  // The verse card's press-and-hold menu. `longPressed` is read by the click
  // that follows a release so opening the menu never also opens the passage.
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [contextVerse, setContextVerse] = useState<BibleVerseOfDay | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const pressTimer = useRef<number | null>(null);
  const pressReset = useRef<number | null>(null);
  const pressStart = useRef<{ x: number; y: number } | null>(null);
  const longPressed = useRef(false);

  const clearPressTimer = () => {
    if (pressTimer.current !== null) {
      window.clearTimeout(pressTimer.current);
      pressTimer.current = null;
    }
    pressStart.current = null;
  };

  useEffect(
    () => () => {
      if (pressTimer.current !== null) window.clearTimeout(pressTimer.current);
      if (pressReset.current !== null) window.clearTimeout(pressReset.current);
    },
    [],
  );

  useEffect(() => {
    if (!menu) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMenu(null);
        return;
      }
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? []);
      if (items.length === 0) return;
      event.preventDefault();
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      const step = event.key === 'ArrowDown' ? 1 : -1;
      items[current === -1 ? 0 : (current + step + items.length) % items.length]?.focus();
    };
    document.addEventListener('keydown', onKey);
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    return () => document.removeEventListener('keydown', onKey);
  }, [menu]);

  const openMenuAt = (x: number, y: number) => {
    // First-paint clamp: three actions are about 180px tall, and a phone's
    // bottom edge must not cut the last one off.
    const width = 216;
    const height = 190;
    setMenu({
      x: Math.max(8, Math.min(x, window.innerWidth - width - 8)),
      y: Math.max(8, Math.min(y, window.innerHeight - height - 8)),
    });
  };

  const startPress = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    clearPressTimer();
    longPressed.current = false;
    pressStart.current = { x: event.clientX, y: event.clientY };
    pressTimer.current = window.setTimeout(() => {
      pressTimer.current = null;
      longPressed.current = true;
      void trigger('medium');
      openMenuAt(event.clientX, event.clientY);
    }, 500);
  };

  const movePress = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const start = pressStart.current;
    if (!start) return;
    if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > 10) clearPressTimer();
  };

  const endPress = () => {
    clearPressTimer();
    if (!longPressed.current) return;
    // Clear after the click that follows this release has been suppressed. The
    // timer is a fallback for browsers that do not send that click at all.
    pressReset.current = window.setTimeout(() => {
      longPressed.current = false;
      pressReset.current = null;
    }, 400);
  };

  const openVerse = () => {
    if (!verse) return;
    void trigger('light');
    onOpenRef(verse.reference);
  };

  return (
    <div className="space-y-4" data-testid="bible-today">
      {/* Verse of the Day: the hero of the tab, on the reader's own paper, with the one Read action.
          Streak is shown here only when no milestone/welcome-back/grace-day card will appear below. */}
      <section className="relative overflow-hidden rounded-3xl p-5 sm:p-8" style={pageStyle(page)} data-testid="bible-votd-hero">
        <div className="absolute inset-0 bg-gradient-to-br from-amber-500/10 via-transparent to-purple-500/10" aria-hidden />
        <div className="relative z-10 space-y-4">
          <div className="flex items-center gap-2">
            <BookOpen size={18} className="text-amber-300" aria-hidden />
            <h2 className="text-base font-bold text-white sm:text-lg">Verse of the Day</h2>
            {streaks && streaks.read_streak_current > 0 && !hitMilestone && !showWelcomeBack && !graceDayAvailable && (
              <span className="ml-auto inline-flex items-center gap-1.5 text-xs text-slate-400">
                <Flame size={13} className="text-orange-400" aria-hidden />
                {streaks.read_streak_current}-day streak
              </span>
            )}
          </div>

          {isLoading ? (
            <div className="space-y-3">
              <div className="skeleton h-4 w-32 rounded" />
              <div className="skeleton h-6 w-full rounded" />
              <div className="skeleton h-6 w-3/4 rounded" />
            </div>
          ) : failure || verseError ? (
            <p className="text-sm text-amber-300/90 leading-relaxed">{failure ?? verseError}</p>
          ) : verse ? (
            <div className="space-y-4">
              <button
                type="button"
                data-testid="bible-votd"
                aria-haspopup="menu"
                title="Press and hold for verse options"
                onPointerDown={startPress}
                onPointerMove={movePress}
                onPointerUp={endPress}
                onPointerCancel={endPress}
                onPointerLeave={clearPressTimer}
                onContextMenu={(event) => {
                  event.preventDefault();
                  clearPressTimer();
                  openMenuAt(event.clientX, event.clientY);
                }}
                onClick={() => {
                  if (longPressed.current) {
                    longPressed.current = false;
                    if (pressReset.current !== null) {
                      window.clearTimeout(pressReset.current);
                      pressReset.current = null;
                    }
                    return;
                  }
                  openVerse();
                }}
                className="w-full text-left min-h-11 pointer-coarse:min-h-11 rounded-xl select-none"
              >
                <p className="text-xs font-semibold uppercase tracking-wider text-[var(--page-number)]">{verse.reference}</p>
                <p className="mt-2 font-serif text-xl sm:text-2xl leading-relaxed text-[var(--page-ink)]">{verse.text}</p>
              </button>
              <button
                type="button"
                onClick={openVerse}
                data-testid="bible-votd-read"
                className="inline-flex min-h-12 pointer-coarse:min-h-12 items-center justify-center gap-2 rounded-xl bg-amber-400 px-6 py-3 text-base font-semibold text-slate-900 transition-colors hover:bg-amber-300"
              >
                <BookOpenText size={16} aria-hidden />
                <span>Read {verse.reference}</span>
              </button>
            </div>
          ) : (
            <p className="text-sm text-slate-400">No verse available for today.</p>
          )}
        </div>
      </section>

      {/* Welcome-back verse: shown when returning after a break, and never next to a milestone. */}
      {showWelcomeBack && welcomeBackVerse && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5 border border-green-400/15" data-testid="bible-welcome-back">
          <div className="flex items-center gap-2 mb-3">
            <Star size={16} className="text-green-300" aria-hidden />
            <h2 className="text-sm font-bold text-white">Welcome back</h2>
          </div>
          <div className="space-y-2">
            <p className="text-sm text-green-200/90 leading-relaxed">
              You&apos;ve read {streaks?.days_read} day{streaks?.days_read !== 1 ? 's' : ''} before. Starting again is the bravest part.
            </p>
            <button
              type="button"
              data-testid="bible-welcome-back-verse"
              onClick={() => onOpenRef(welcomeBackVerse.reference)}
              className="w-full text-left min-h-11 pointer-coarse:min-h-11 rounded-xl px-4 py-3 border border-[var(--page-rule)] transition-colors"
              style={pageStyle(page)}
            >
              <p className="text-xs font-semibold text-[var(--page-number)]">{welcomeBackVerse.reference}</p>
              <p className="mt-2 font-serif text-base sm:text-lg leading-relaxed text-[var(--page-ink)]">&ldquo;{welcomeBackVerse.text}&rdquo;</p>
            </button>
          </div>
        </section>
      )}

      {/* Streak milestone celebration: the one streak card on a milestone day. */}
      {hitMilestone && milestoneVerse && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5 border border-amber-400/15" data-testid="bible-streak-milestone">
          <div className="flex items-center gap-2 mb-3">
            <Flame size={16} className="text-amber-300" aria-hidden />
            <h2 className="text-sm font-bold text-white">{currentStreak} day{currentStreak !== 1 ? 's' : ''}!</h2>
          </div>
          <div className="space-y-2">
            <p className="text-sm text-amber-200/90 leading-relaxed">
              {currentStreak === 1 ? 'Your first day in the Word.' :
               currentStreak === 3 ? 'Three days, a cord not quickly broken.' :
               currentStreak === 7 ? 'A full week of faithfulness.' :
               currentStreak === 14 ? 'Two weeks, steadfast and growing.' :
               currentStreak === 30 ? 'A month of daily bread.' :
               'One hundred days, a testimony of grace.'}
            </p>
            <button
              type="button"
              data-testid="bible-streak-milestone-verse"
              onClick={() => onOpenRef(milestoneVerse.reference)}
              className="w-full text-left min-h-11 pointer-coarse:min-h-11 rounded-xl px-4 py-3 border border-[var(--page-rule)] transition-colors"
              style={pageStyle(page)}
            >
              <p className="text-xs font-semibold text-[var(--page-number)]">{milestoneVerse.reference}</p>
              <p className="mt-2 font-serif text-base sm:text-lg leading-relaxed text-[var(--page-ink)]">&ldquo;{milestoneVerse.text}&rdquo;</p>
            </button>
          </div>
        </section>
      )}

      {/* Grace day offer: the one streak card when a streak is at risk; a milestone day celebrates instead. */}
      {graceDayAvailable && !hitMilestone && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5 border border-blue-400/15" data-testid="bible-grace-day">
          <div className="flex items-center gap-2 mb-3">
            <Shield size={16} className="text-blue-300" aria-hidden />
            <h2 className="text-sm font-bold text-white">Grace day available</h2>
          </div>
          <div className="space-y-2">
            <p className="text-sm text-blue-200/90 leading-relaxed">
              You have a {streaks?.read_streak_current}-day streak. Missed today? Use your one grace day to keep it going. It covers one missed day.
            </p>
            <button
              type="button"
              onClick={() => useGraceDayMutation.mutate()}
              disabled={useGraceDayMutation.isPending}
              className="w-full min-h-11 pointer-coarse:min-h-11 rounded-xl px-4 py-2.5 bg-blue-400/10 border border-blue-400/30 text-blue-200 font-medium transition-colors hover:bg-blue-400/20 disabled:opacity-50"
            >
              {useGraceDayMutation.isPending ? 'Applying grace day...' : 'Use grace day'}
            </button>
            {useGraceDayMutation.isError && (
              <p className="text-xs text-red-300">{useGraceDayMutation.error instanceof Error ? useGraceDayMutation.error.message : 'Could not apply grace day'}</p>
            )}
          </div>
        </section>
      )}

      {data?.position?.reference && (
        <button
          type="button"
          onClick={() => {
            void trigger('light');
            onOpenRef(data.position?.reference ?? '');
          }}
          data-testid="bible-continue"
          className="w-full glass-panel rounded-2xl p-4 border border-white/10 flex items-center gap-3 text-left min-h-11 hover:border-amber-400/40"
        >
          <BookOpenText size={18} className="text-amber-300 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1">
            <span className="block text-[11px] uppercase tracking-wider text-slate-500">Continue reading</span>
            <span className="block text-base font-serif text-white">{data.position.reference}</span>
          </span>
          <ChevronRight size={16} className="text-slate-500" aria-hidden />
        </button>
      )}

      <BiblePlans onOpenRef={onOpenRef} />

      {onReminderTime && (
        // On a phone: what it is on top, the time and its off switch in a row under it; side by side from a tablet up.
        <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:flex sm:items-center sm:gap-4" data-testid="bible-reminder">
          <div className="flex min-w-0 items-start gap-3 sm:flex-1">
            <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${reminderTime ? 'bg-amber-500/15 text-amber-300' : 'bg-white/5 text-slate-500'}`}>
              {reminderTime ? <Bell size={16} aria-hidden /> : <BellOff size={16} aria-hidden />}
            </span>
            <div className="min-w-0">
              <p className="text-sm font-semibold text-white">Daily reminder</p>
              <p className="text-xs leading-relaxed text-slate-400">
                {reminderTime
                  ? "If you haven't read by then, Jarvis sends one nudge with today's reading."
                  : 'Off. Pick a time to get one nudge on days you have not read yet.'}
              </p>
              {dailyEncouragement && reminderTime && (
                <p className="text-xs leading-relaxed text-amber-200/80 mt-2 italic">
                  &ldquo;{dailyEncouragement.text}&rdquo; - {dailyEncouragement.reference}
                </p>
              )}
            </div>
          </div>
          <div className="mt-3 flex items-center gap-2 sm:mt-0 sm:shrink-0">
            <input
              type="time"
              value={reminderTime}
              onChange={(e) => onReminderTime(e.target.value)}
              aria-label="Reminder time"
              data-testid="bible-reminder-time"
              className="min-h-11 min-w-0 flex-1 rounded-xl border border-white/10 bg-black/30 px-3 text-sm text-white sm:w-36 sm:flex-none"
            />
            {reminderTime && (
              <button
                type="button"
                onClick={() => onReminderTime('')}
                className="min-h-11 shrink-0 rounded-xl border border-white/10 px-3 text-xs text-slate-300 hover:bg-white/5"
                data-testid="bible-reminder-off"
              >
                Turn off
              </button>
            )}
          </div>
        </section>
      )}

      <section className="glass-panel rounded-2xl p-4 sm:p-5 border border-white/10">
        <div className="flex items-center gap-2 mb-3">
          <Sparkles size={16} className="text-purple-300" aria-hidden />
          <h2 className="text-sm font-bold text-white">Today's devotional</h2>
          {(works.data?.works ?? []).length > 0 ? (
            <select
              value={devotionalWork}
              onChange={(event) => changeWork(event.target.value)}
              aria-label="Devotional book"
              data-testid="bible-devotional-work"
              className="ml-auto min-h-9 max-w-[10rem] rounded-lg bg-slate-800/80 border border-white/10 px-2 text-[11px] text-slate-200"
            >
              <option value="">Default sources</option>
              {(works.data?.works ?? []).map((work) => (
                <option key={work.id} value={`book:${work.id}`}>
                  {work.title}
                </option>
              ))}
            </select>
          ) : null}
        </div>

        {isLoading ? (
          <div className="space-y-2">
            <div className="skeleton h-3 w-40 rounded" />
            <div className="skeleton h-3 w-full rounded" />
          </div>
        ) : entry ? (
          <div className="space-y-2">
            {entry.reference && (
              <button
                type="button"
                onClick={() => onOpenRef(entry.reference)}
                className="text-xs font-semibold text-amber-300/90 min-h-11 pointer-coarse:min-h-11"
              >
                {entry.reference}
              </button>
            )}
            <p className="font-serif text-base leading-relaxed text-slate-200">
              {entry.kind === 'text' ? entry.text : entry.title}
            </p>
            {entry.kind === 'link' && entry.url && (
              <button
                type="button"
                onClick={() => {
                  void trigger('light');
                  window.open(entry.url, '_blank', 'noopener,noreferrer');
                }}
                data-testid="bible-devotional-open"
                className="glass-button px-3 py-2.5 text-xs min-h-11 inline-flex items-center gap-1.5"
              >
                Read at {data?.devotional.source === 'blb' ? 'Blue Letter Bible' : entry.source}
                <ExternalLink size={13} aria-hidden />
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-sm text-slate-400">
              {data?.devotional.reason ?? 'No devotional is available for today.'}
            </p>
            {skipped.length > 0 && (
              <ul className="space-y-1" data-testid="bible-devotional-skipped">
                {skipped.map((s) => (
                  <li key={s.source} className="text-xs text-slate-500 flex items-start gap-1.5">
                    <AlertTriangle size={12} className="mt-0.5 shrink-0 text-amber-400/70" aria-hidden />
                    {s.reason}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* Verse action menu (press and hold) */}
      {menu &&
        verse &&
        createPortal(
          <>
            <div
              className="fixed inset-0 z-40 bg-slate-950/30 backdrop-blur-sm"
              onClick={() => setMenu(null)}
              data-testid="bible-votd-menu-scrim"
            />
            <div
              ref={menuRef}
              style={{ top: menu.y, left: menu.x }}
              className="fixed z-50 glass-card min-w-[200px] max-h-[calc(100dvh-16px)] overflow-y-auto overscroll-contain p-2 animate-in fade-in"
              role="menu"
              aria-label={`${verse.reference} options`}
              data-testid="bible-votd-menu"
            >
              <div className="px-2 py-1 mb-1 text-xs font-semibold text-white">{verse.reference}</div>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  void trigger('light');
                  setMenu(null);
                  setContextVerse(verse);
                }}
                className="w-full text-left text-xs px-2 py-1.5 rounded-md min-h-11 pointer-coarse:min-h-11 hover:bg-slate-700/50 text-slate-300 hover:text-white transition-colors flex items-center gap-2"
                data-testid="bible-votd-context"
              >
                <Sparkles size={13} aria-hidden />
                Get context
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  void trigger('light');
                  setMenu(null);
                  onOpenRef(verse.reference);
                }}
                className="w-full text-left text-xs px-2 py-1.5 rounded-md min-h-11 pointer-coarse:min-h-11 hover:bg-slate-700/50 text-slate-300 hover:text-white transition-colors flex items-center gap-2"
              >
                <BookOpenText size={13} aria-hidden />
                Read passage
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  void trigger('success');
                  if (navigator.clipboard) {
                    void navigator.clipboard.writeText(`${verse.reference}\n${verse.text}`).catch(() => {});
                  }
                  setMenu(null);
                }}
                className="w-full text-left text-xs px-2 py-1.5 rounded-md min-h-11 pointer-coarse:min-h-11 hover:bg-slate-700/50 text-slate-300 hover:text-white transition-colors flex items-center gap-2"
              >
                <Copy size={13} aria-hidden />
                Copy verse
              </button>
            </div>
          </>,
          document.body,
        )}

      {contextVerse && (
        <VerseContextPanel
          verse={contextVerse}
          onClose={() => setContextVerse(null)}
          onOpenRef={onOpenRef}
        />
      )}
    </div>
  );
}