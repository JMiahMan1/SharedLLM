import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { Award, BookMarked, Brain, Flame, Trash2, Users, BookOpen, Target, Calendar, Heart } from 'lucide-react';
import { api } from '../../services/api';
import type { BibleMark } from '../../types/api';
import { chaptersThisWeek, pickCurrentPlan } from './progressNumbers';

interface BibleProgressProps {
  marks: BibleMark[];
  onDeleteMark: (markId: number) => void;
  onOpenRef: (ref: string) => void;
  /** Opens the reading plans (the Today tab), from the "No plan" card. */
  onOpenPlans?: () => void;
}

/**
 * Reading streaks, badges, saved verses, and who else in the house is reading.
 *
 * The family list is opt-in on both sides: a reader who has not shared their
 * Bible activity is simply not in the feed, and asking for one who has not
 * shared is a 404 that reads as "not shared" rather than as a failure.
 */
/** A day that was read: green in every site theme. */
const READ_DAY = 'bg-[#34d399]';

/** The day on the reader's own clock. toISOString() gives the day in UTC, which is yesterday east of it. */
function localDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export default function BibleProgress({ marks, onDeleteMark, onOpenRef, onOpenPlans }: BibleProgressProps) {
  const { data: stats } = useQuery({ queryKey: ['bible-stats'], queryFn: () => api.getBibleStats(365) });
  const { data: achievements } = useQuery({
    queryKey: ['bible-achievements'],
    queryFn: () => api.getBibleAchievements(),
  });
  const { data: plansData } = useQuery({
    queryKey: ['bible-plans'],
    queryFn: () => api.getBiblePlans(),
  });
  const { data: feed, isLoading: feedLoading, error: feedError } = useQuery({
    queryKey: ['bible-activity-feed'],
    queryFn: () => api.getBibleActivityFeed(),
    retry: 0,
  });

  const feedFailure = feedError instanceof Error ? feedError.message : null;

  const currentPlan = pickCurrentPlan(plansData?.mine, stats?.last_plan_id);

  // Calendar of days read - use the last 90 days for a compact view
  const chaptersWindow = stats?.chapters_window;
  const calendarDays = useMemo(() => {
    if (!chaptersWindow) return [];
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const days = [];
    for (let i = 89; i >= 0; i--) {
      const d = new Date(today);
      d.setDate(d.getDate() - i);
      const key = localDay(d);
      days.push({ date: d, read: (chaptersWindow[key] ?? 0) > 0 });
    }
    return days;
  }, [chaptersWindow]);

  // Key stats for the summary row - only show if non-zero or meaningful
  const keyStats = useMemo(() => {
    const s: Array<{ label: string; value: ReactNode; unit?: string; icon: typeof Flame; testId: string; note?: ReactNode }> = [];
    const week = chaptersThisWeek(chaptersWindow);
    if (week > 0) s.push({ label: 'This week', value: week, unit: week === 1 ? 'chapter' : 'chapters', icon: BookOpen, testId: 'bible-progress-week' });
    const streak = stats?.read_streak_current ?? 0;
    if (streak > 0) s.push({ label: 'Streak', value: streak, icon: Flame, testId: 'bible-progress-streak' });
    const daysRead = stats?.days_read ?? 0;
    if (daysRead > 0) s.push({ label: 'Days read', value: daysRead, icon: BookMarked, testId: 'bible-progress-days' });
    const chapters = stats?.metrics?.chapters_total ?? 0;
    if (chapters > 0) s.push({ label: 'Chapters', value: chapters, icon: BookOpen, testId: 'bible-progress-chapters' });
    const memorized = stats?.metrics?.memory_mastered ?? 0;
    if (memorized > 0) s.push({ label: 'Memorized', value: memorized, unit: memorized === 1 ? 'verse' : 'verses', icon: Brain, testId: 'bible-progress-memorized' });
    const booksRead = stats?.metrics?.books_read ?? 0;
    if (booksRead > 0) s.push({ label: 'Books', value: booksRead, icon: Award, testId: 'bible-progress-books' });
    if (currentPlan) {
      s.push({
        label: 'Plan',
        value: currentPlan.completed,
        unit: `of ${currentPlan.days} days`,
        icon: Target,
        testId: 'bible-progress-plan',
        note: (
          <p className="mt-0.5 text-xs text-slate-400 [overflow-wrap:anywhere]" title={currentPlan.name}>
            {currentPlan.finished ? `Finished: ${currentPlan.name}` : currentPlan.name}
          </p>
        ),
      });
    } else if (plansData) {
      s.push({
        label: 'Plan',
        value: 'No plan',
        icon: Target,
        testId: 'bible-progress-plan',
        note: onOpenPlans && (
          <button
            type="button"
            onClick={onOpenPlans}
            className="min-h-11 text-left text-xs text-sky-300 underline underline-offset-2"
            data-testid="bible-progress-start-plan"
          >
            Choose one in Today
          </button>
        ),
      });
    }
    return s;
  }, [stats, chaptersWindow, currentPlan, plansData, onOpenPlans]);

  // One encouraging line based on progress
  const encouragement = useMemo(() => {
    const streak = stats?.read_streak_current ?? 0;
    const daysRead = stats?.days_read ?? 0;
    const chapters = stats?.metrics?.chapters_total ?? 0;
    const memorized = stats?.metrics?.memory_mastered ?? 0;

    if (streak >= 30) return `${streak} day streak - you're building a habit that lasts.`;
    if (streak >= 7) return `${streak} day streak - wonderful consistency.`;
    if (streak >= 3) return `${streak} day streak - keep the momentum going.`;
    if (daysRead > 0) return `${daysRead} day${daysRead === 1 ? '' : 's'} with Scripture - every day counts.`;
    if (chapters > 0) return `${chapters} chapter${chapters === 1 ? '' : 's'} read - a beautiful start.`;
    if (memorized > 0) return `${memorized} verse${memorized === 1 ? '' : 's'} memorized - hiding His word in your heart.`;
    return 'Your journey begins with a single verse. Start today.';
  }, [stats]);

  return (
    <div className="space-y-4" data-testid="bible-progress">
      {/* Calendar of days read (last 90 days) - lead with this */}
      {calendarDays.length > 0 && (
        <section className="glass-panel rounded-2xl p-4 border border-white/10" data-testid="bible-progress-calendar">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <Calendar size={16} className="text-sky-300" />
              <h2 className="text-sm font-bold text-white">Reading calendar</h2>
            </div>
            <span className="text-xs text-slate-500">Last 90 days</span>
          </div>
          <div
            className="grid grid-cols-15 gap-1 sm:grid-cols-[repeat(30,minmax(0,1fr))]"
            role="img"
            aria-label={`${calendarDays.filter((day) => day.read).length} of the last 90 days with reading`}
          >
            {calendarDays.map((day) => (
              <span
                key={localDay(day.date)}
                title={`${day.date.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })}: ${day.read ? 'read' : 'no reading'}`}
                className={`aspect-square rounded ${day.read ? READ_DAY : 'bg-white/[0.07]'}`}
                data-read={day.read}
                data-date={localDay(day.date)}
              />
            ))}
          </div>
          <div className="mt-3 flex items-center gap-4 text-[11px] text-slate-500">
            <span className="flex items-center gap-1"><span className="w-3 h-3 rounded bg-white/5 border border-white/10" /> No reading</span>
            <span className="flex items-center gap-1"><span className={`h-3 w-3 rounded ${READ_DAY}`} /> Read</span>
          </div>
        </section>
      )}

      {/* Encouraging line */}
      <section className="glass-panel rounded-2xl p-4 border border-amber-400/20 bg-amber-500/10" data-testid="bible-progress-encouragement">
        <p className="text-sm text-amber-100 leading-relaxed flex items-center gap-2">
          <Heart size={16} className="fill-amber-300 text-amber-300 shrink-0" aria-hidden />
          {encouragement}
        </p>
      </section>

      {/* Key stats row - only non-zero/meaningful stats, smaller numbers */}
      {keyStats.length > 0 && (
        <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2" data-testid="bible-progress-stats">
          {keyStats.map(({ label, value, unit, icon: Icon, testId, note }) => (
            <div key={label} className="glass-panel rounded-2xl p-3" data-testid={testId}>
              <div className="flex items-center gap-1.5 text-slate-500 mb-1">
                <Icon size={12} />
                <span className="text-xs uppercase tracking-wider [overflow-wrap:anywhere]">{label}</span>
              </div>
              <p className="text-xl font-bold text-white tabular-nums">
                {value}
                {unit && <span className="text-xs font-normal text-slate-400"> {unit}</span>}
              </p>
              {note}
            </div>
          ))}
        </section>
      )}

      {/* Badges - only show if there are any */}
      {achievements && (achievements.earned.length > 0 || achievements.newly_earned.length > 0 || achievements.next_up.length > 0) && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5">
          <div className="flex items-center gap-2 mb-3">
            <Award size={16} className="text-amber-300" />
            <h2 className="text-sm font-bold text-white">Badges</h2>
            <span className="ml-auto text-xs text-slate-400">
              {achievements.points} point{achievements.points === 1 ? '' : 's'}
            </span>
          </div>

          {achievements.newly_earned.length > 0 && (
            <div className="mb-3 rounded-xl bg-amber-400/10 border border-amber-300/30 p-3" data-testid="bible-new-badge">
              <p className="text-xs font-semibold text-amber-200">
                Unlocked: {achievements.newly_earned.map((a) => a.name).join(', ')}
              </p>
              <p className="text-[11px] text-amber-200/70 mt-1">{achievements.stars.status}</p>
            </div>
          )}

          {achievements.earned.length > 0 && (
            <ul className="flex flex-wrap gap-2 mb-3">
              {achievements.earned.map((badge) => (
                <li
                  key={badge.id}
                  className="px-2.5 py-1.5 rounded-lg bg-amber-400/10 border border-amber-300/25 text-xs text-amber-200"
                  title={badge.description}
                >
                  {badge.name}
                </li>
              ))}
            </ul>
          )}

          {achievements.next_up.length > 0 && (
            <div className="space-y-2">
              {achievements.next_up.slice(0, 3).map((next) => (
                <div key={next.id} className="space-y-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-xs text-slate-300 [overflow-wrap:anywhere]">{next.name}</span>
                    <span className="text-[11px] text-slate-500 tabular-nums shrink-0">
                      {next.current}/{next.target}
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-white/5 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-purple-400/70"
                      style={{ width: `${Math.min(100, Math.max(0, next.percent))}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Saved verses - only show if there are any */}
      {marks.length > 0 && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5">
          <div className="flex items-center gap-2 mb-3">
            <BookMarked size={16} className="text-sky-300" />
            <h2 className="text-sm font-bold text-white">Saved verses</h2>
            <span className="ml-auto text-xs text-slate-500">{marks.length}</span>
          </div>
          <ul className="space-y-2">
            {marks.map((mark) => (
              <li
                key={mark.id}
                className="flex items-start gap-3 rounded-xl bg-black/20 border border-white/5 px-3 py-2.5"
              >
                <button
                  type="button"
                  onClick={() => onOpenRef(`${mark.book_name} ${mark.chapter}:${mark.verse_start}`)}
                  className="flex-1 min-w-0 text-left min-h-11 pointer-coarse:min-h-11"
                >
                  <span className="block text-xs font-semibold text-amber-300 [overflow-wrap:anywhere]">
                    {mark.book_name} {mark.chapter}:{mark.verse_start}
                    {mark.verse_end && mark.verse_end !== mark.verse_start ? `-${mark.verse_end}` : ''}
                  </span>
                  <span className="block text-xs text-slate-400 [overflow-wrap:anywhere]">
                    {mark.note_preview || (mark.kind === 'bookmark' ? 'Bookmark' : 'Highlight')}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => onDeleteMark(mark.id)}
                  aria-label={`Remove ${mark.book_name} ${mark.chapter}:${mark.verse_start}`}
                  className="min-h-11 min-w-11 shrink-0 flex items-center justify-center rounded-lg text-slate-500 hover:text-red-300"
                >
                  <Trash2 size={14} />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Reading together - the empty state says how to get family activity, so it stays visible */}
      <section className="glass-panel rounded-2xl p-4 sm:p-5" data-testid="bible-progress-family">
        <div className="flex items-center gap-2 mb-3">
          <Users size={16} className="text-emerald-300" aria-hidden />
          <h2 className="text-sm font-bold text-white">Reading together</h2>
        </div>
        {feedLoading ? (
          <div className="skeleton h-10 rounded-xl" />
        ) : feedFailure ? (
          <p className="text-xs text-amber-300/90">{feedFailure}</p>
        ) : !feed?.entries.length ? (
          <div className="space-y-2">
            <p className="text-xs text-slate-500">
              {feed?.note ?? 'Nobody has shared their reading yet. Share it in Settings > Share my activity.'}
            </p>
            <p className="text-[11px] text-slate-500/70 italic">
              When you share, family members can encourage each other with a simple &ldquo;Dad read today&rdquo; notice.
            </p>
          </div>
        ) : (
          <>
            <ul className="space-y-2 mb-3">
              {feed.entries.map((entry) => (
                <li key={entry.username} className="flex items-center gap-3 rounded-xl bg-black/20 border border-white/5 px-3 py-2.5">
                  <span className="flex-1 min-w-0">
                    <span className="block text-sm text-slate-200 [overflow-wrap:anywhere]">{entry.username}</span>
                    <span className="block text-[11px] text-slate-500">
                      {entry.read_streak_current} day streak | {entry.days_read} days read
                      {entry.achievements.length ? ` | ${entry.achievements.length} badges` : ''}
                    </span>
                  </span>
                  <span className="shrink-0 text-xs text-amber-300 tabular-nums">{entry.points} pts</span>
                </li>
              ))}
            </ul>
            <p className="text-[11px] text-slate-500/70 italic">
              Encourage each other: a family member sees &ldquo;Dad read today&rdquo; when you finish a chapter (opt-in in Settings).
            </p>
          </>
        )}
      </section>
    </div>
  );
}
