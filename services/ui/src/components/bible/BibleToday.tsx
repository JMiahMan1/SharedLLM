import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Bell,
  BellOff,
  BookOpen,
  BookOpenText,
  ChevronRight,
  Copy,
  ExternalLink,
  Flame,
  Sparkles,
} from 'lucide-react';
import { api } from '../../services/api';
import { useHaptics } from '../../hooks/useHaptics';
import type { BibleVerseOfDay } from '../../types/api';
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
 * Verse of the Day plus today's devotional, the way the Bible App puts them at
 * the top of Home.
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

  // The verse card's press-and-hold menu.
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [contextVerse, setContextVerse] = useState<BibleVerseOfDay | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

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
    const width = 216;
    const height = 190;
    setMenu({
      x: Math.max(8, Math.min(x, window.innerWidth - width - 8)),
      y: Math.max(8, Math.min(y, window.innerHeight - height - 8)),
    });
  };

  return (
    <div className="space-y-4" data-testid="bible-today">
      {/* Verse of the Day as hero card with single Read action */}
      <section className="relative overflow-hidden rounded-3xl p-5 sm:p-8" style={pageStyle(page)} data-testid="bible-votd-hero">
        {/* Subtle background pattern */}
        <div className="absolute inset-0 bg-gradient-to-br from-amber-500/10 via-transparent to-purple-500/10" aria-hidden />
        
        <div className="relative z-10 space-y-4">
          {/* Header with streak */}
          <div className="flex items-center gap-2">
            <BookOpen size={18} className="text-amber-300" />
            <h2 className="text-base font-bold text-white sm:text-lg">Verse of the Day</h2>
            {data?.streaks && data.streaks.read_streak_current > 0 && (
              <span className="ml-auto inline-flex items-center gap-1.5 text-xs text-slate-300">
                <Flame size={13} className="text-orange-400" />
                {data.streaks.read_streak_current} day streak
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
            <div className="text-center py-4">
              <p className="text-sm text-amber-300/90 leading-relaxed">{failure ?? verseError}</p>
            </div>
          ) : verse ? (
            <div className="space-y-4">
              {/* Verse reference */}
              <p className="text-xs font-semibold uppercase tracking-wider text-amber-300/90">{verse.reference}</p>
              
              {/* Verse text - hero size, with context menu for verse actions */}
              <blockquote
                className="font-serif text-xl sm:text-2xl md:text-3xl leading-relaxed text-[var(--page-ink)]"
                onContextMenu={(event) => {
                  event.preventDefault();
                  openMenuAt(event.clientX, event.clientY);
                }}
              >
                &ldquo;{verse.text}&rdquo;
              </blockquote>
              
              {/* Single Read action button */}
              <button
                type="button"
                onClick={() => {
                  void trigger('light');
                  onOpenRef(verse.reference);
                }}
                data-testid="bible-votd-read"
                className="w-full sm:w-auto mx-auto min-h-12 pointer-coarse:min-h-12 rounded-xl bg-amber-400 px-6 py-3 text-base font-semibold text-slate-900 hover:bg-amber-300 transition-colors flex items-center justify-center gap-2"
              >
                <BookOpenText size={16} />
                <span>Read {verse.reference}</span>
              </button>
              
              {/* Quiet streak encouragement */}
              {data?.streaks && data.streaks.read_streak_current > 0 && (
                <p className="text-xs text-slate-400 text-center">
                  {data.streaks.read_streak_current === 1
                    ? 'Day one — a strong start.'
                    : data.streaks.read_streak_current < 7
                    ? 'Building a rhythm, one day at a time.'
                    : data.streaks.read_streak_current < 30
                    ? 'A cord of three strands is not quickly broken.'
                    : data.streaks.read_streak_current < 100
                    ? 'Faithful in the daily discipline.'
                    : 'A hundred days — a testimony of grace.'}
                </p>
              )}
            </div>
          ) : (
            <div className="text-center py-4">
              <p className="text-sm text-slate-400">No verse available for today.</p>
            </div>
          )}
        </div>
      </section>

      {/* Continue reading - quiet secondary action */}
      {data?.position?.reference && (
        <button
          type="button"
          onClick={() => {
            void trigger('light');
            onOpenRef(data.position?.reference ?? '');
          }}
          data-testid="bible-continue"
          className="w-full glass-panel rounded-2xl p-4 border border-white/10 flex items-center gap-3 text-left min-h-11 hover:border-amber-400/40 transition-colors"
        >
          <BookOpenText size={18} className="text-amber-300 shrink-0" />
          <span className="min-w-0 flex-1">
            <span className="block text-[11px] uppercase tracking-wider text-slate-500">Continue reading</span>
            <span className="block text-base font-serif text-white">{data.position.reference}</span>
          </span>
          <ChevronRight size={16} className="text-slate-500" />
        </button>
      )}

      {/* Reminder setting - compact */}
      {onReminderTime && (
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

      {/* Devotional work selector - minimal */}
      <section className="glass-panel rounded-2xl p-4 border border-white/10">
        <div className="flex items-center gap-2 mb-3">
          <Sparkles size={16} className="text-purple-300" />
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
                <ExternalLink size={13} />
              </button>
            )}
          </div>
        ) : (
          <p className="text-sm text-slate-400">
            {data?.devotional.reason ?? 'No devotional is available for today.'}
          </p>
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
                <Sparkles size={13} />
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
                <BookOpenText size={13} />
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
                <Copy size={13} />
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