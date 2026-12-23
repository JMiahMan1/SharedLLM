import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, BellRing, BookOpen, CalendarHeart, Check, CheckCircle2, HandHeart, Heart, Loader2, Plus, RefreshCw, Send, Shuffle, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import { countdownLabel, dayLabel, formatDay, localToday, type Ymd } from '../../../lib/beloved/dates';
import { DATE_IDEAS, dailyContent, dateIdea } from '../../../lib/beloved/content';
import type { BelovedStudyQueued, BelovedTodayStudy } from '../../../lib/beloved/studies';
import type { SpecialDay } from '../../../lib/beloved/days';
import { markPrayed, prayedCount, type DevotionRecord, type IdeaRecord, type Opened, type PrayerRecord } from '../../../lib/beloved/records';
import type { ReminderState } from '../../../plugins/belovedReminders';
import { friendlyStamp } from '../../../lib/beloved/dates';
import { errorText } from '../privateChatModel';
import { hasRead } from '../../../lib/beloved/activity';
import { Lily, Pomegranate, Vine } from './BelovedArt';
import { ExpandableSpouseItem, ReadMarker } from './BelovedHighlights';
import { Card, Field } from './BelovedUi';
import { MilestonesSection } from './MilestonesSection';
import { BelovedWeather } from './BelovedWeather';
import { useVerse } from './useBeloved';
import type { BelovedData } from './useBeloved';

const button = 'flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3 text-sm font-semibold disabled:opacity-50';
const primary = `${button} bg-rose-600 text-white`;
const quiet = `${button} bg-white/[0.07] text-[#f2e7db] hover:bg-white/[0.12]`;

function useBusy(): [boolean, (job: () => Promise<void>, failure: string) => Promise<void>] {
  const [busy, setBusy] = useState(false);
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
  return [busy, run];
}

function Heading({ children }: { children: ReactNode }) {
  return <h3 className="mb-2 mt-1 font-serif text-base font-semibold text-[#f2d7c9]">{children}</h3>;
}

// --- Special days -----------------------------------------------------------------

export function DaysSection({
  data,
  days,
  reminders,
  token,
  initialView = 'days',
  onConfirm,
}: {
  data: BelovedData;
  days: SpecialDay[];
  reminders: ReminderState | null;
  token?: string;
  initialView?: 'days' | 'milestones';
  onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void;
}) {
  const [view, setView] = useState<'days' | 'milestones'>(initialView);
  const [name, setName] = useState('');
  const [date, setDate] = useState('');
  const [yearly, setYearly] = useState(true);
  const [busy, run] = useBusy();

  const add = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !date) return;
    void run(async () => {
      // A new special day is something the other spouse should hear about.
      await data.save('day', { b: 'day', name: name.trim().slice(0, 120), date, yearly }, { notify: true });
      setName('');
      setDate('');
      onConfirm?.({ text: 'Added', tone: 'quiet' });
    }, 'Could not add the day');
  };

  return (
    <div className="space-y-4" data-testid="beloved-days">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Heading>{view === 'milestones' ? 'Timeline' : 'Special days'}</Heading>
        {token && (
          <div className="inline-flex rounded-xl border border-rose-300/15 bg-white/[0.04] p-0.5" role="tablist" aria-label="Days and timeline views">
            <button
              type="button"
              role="tab"
              aria-selected={view === 'days'}
              onClick={() => setView('days')}
              data-testid="beloved-days-subtab-days"
              className={`min-h-11 rounded-lg px-3 text-xs font-semibold transition-colors ${
                view === 'days' ? 'bg-rose-500/25 text-rose-100' : 'text-[#cdb8a8] hover:text-[#ead9ca]'
              }`}
            >
              Special days
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'milestones'}
              onClick={() => setView('milestones')}
              data-testid="beloved-days-subtab-milestones"
              className={`min-h-11 rounded-lg px-3 text-xs font-semibold transition-colors ${
                view === 'milestones' ? 'bg-rose-500/25 text-rose-100' : 'text-[#cdb8a8] hover:text-[#ead9ca]'
              }`}
            >
              Timeline
            </button>
          </div>
        )}
      </div>
      {view === 'milestones' && token ? (
        <MilestonesSection token={token} />
      ) : (
        <>
      {!data.view.profile?.record.wedding && (
        <p className="rounded-2xl border border-rose-300/15 bg-rose-500/10 p-3 text-sm text-rose-100">
          Add your wedding date in Our details to count your days and see your milestones.
        </p>
      )}
      <ul className="space-y-2">
        {days.map((day) => (
          <li key={day.key} className="flex min-w-0 items-center gap-3 rounded-2xl border border-rose-300/10 bg-white/[0.04] p-3" data-testid="beloved-day">
            <span className={`flex h-12 w-12 shrink-0 flex-col items-center justify-center rounded-xl text-center leading-none ${
              day.inDays === 0 ? 'bg-rose-500 text-white' : 'bg-rose-500/15 text-rose-100'
            }`}>
              <span className="text-base font-bold tabular-nums">{day.inDays > 999 ? '999+' : day.inDays}</span>
              <span className="text-[10px]">{day.inDays === 1 ? 'day' : 'days'}</span>
            </span>
            <span className="min-w-0 flex-1">
              <span className="block break-words font-semibold text-white">{day.name}</span>
              <span className="block text-xs text-[#cdb8a8]">{countdownLabel(day.inDays)} | {dayLabel(day.date)}</span>
            </span>
            <BelovedWeather day={day.date} compact />
            {day.recordId && (
              <button
                type="button"
                aria-label={`Remove ${day.name}`}
                onClick={() => void run(() => data.remove('day', day.recordId as string), 'Could not remove it')}
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[#cdb8a8] hover:bg-white/10"
              >
                <Trash2 size={16} />
              </button>
            )}
          </li>
        ))}
        {!days.length && <li className="py-6 text-center text-sm text-[#cdb8a8]">No special days yet.</li>}
      </ul>
      <form onSubmit={add} className="space-y-3 rounded-2xl border border-rose-300/10 bg-white/[0.03] p-3" data-testid="beloved-day-form">
        <p className="text-sm font-semibold text-rose-100">Add a day of your own</p>
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} placeholder="The day we got the keys" data-testid="beloved-day-name"
            className="glass-input min-h-11 w-full text-base sm:text-sm" />
        </Field>
        <Field label="Date">
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} data-testid="beloved-day-date" className="glass-input min-h-11 w-full text-base sm:text-sm" />
        </Field>
        <label className="flex min-h-11 items-center gap-3 text-sm text-[#ead9ca]">
          <input type="checkbox" checked={yearly} onChange={(e) => setYearly(e.target.checked)} className="h-5 w-5" /> Every year
        </label>
        <button type="submit" disabled={busy || !name.trim() || !date} data-testid="beloved-day-add" className={`${primary} w-full`}>
          {busy ? <Loader2 size={15} className="animate-spin" /> : <Plus size={15} />} Add day
        </button>
      </form>
      <p className="flex items-start gap-2 text-xs text-[#cdb8a8]">
        <BellRing size={14} className="mt-0.5 shrink-0" aria-hidden />
        {reminders === 'on'
          ? 'This phone reminds you the evening before and the morning of each day.'
          : 'Reminders come on the Jarvis Android app; the server never knows your dates.'}
      </p>
        </>
      )}
    </div>
  );
}

// --- Today: verse, devotion, question ----------------------------------------------

export function TodaySection({
  data,
  today,
  onConfirm,
}: {
  data: BelovedData;
  today: Ymd;
  onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void;
}) {
  const content = dailyContent(today);
  const [studyView, setStudyView] = useState<{ day: string; study: BelovedTodayStudy | null }>({ day: content.day, study: null });
  const studyState = studyView.day === content.day ? studyView.study : null;
  const studyLoading = studyState === null;
  const [studyBusy, setStudyBusy] = useState(false);
  const [studyProblem, setStudyProblem] = useState<{ day: string; message: string } | null>(null);
  const [studyQueued, setStudyQueued] = useState<BelovedStudyQueued | null>(null);
  const [catalogChoice, setCatalogChoice] = useState<{ day: string; on: boolean }>({ day: content.day, on: false });
  const preferCatalog = catalogChoice.day === content.day && catalogChoice.on;
  const showCatalog = () => setCatalogChoice({ day: content.day, on: true });
  const showStudy = () => setCatalogChoice({ day: content.day, on: false });
  const study = preferCatalog ? null : studyState?.study ?? null;
  const verse = useVerse(study?.scripture_ref ?? content.devotion.ref);
  const mine = data.view.devotions.find((d) => d.own && d.record.day === content.day) as Opened<DevotionRecord> | undefined;
  const theirs = data.view.devotions.find((d) => !d.own && d.record.day === content.day) as Opened<DevotionRecord> | undefined;
  const [answer, setAnswer] = useState(mine?.record.answer ?? '');
  const [busy, run] = useBusy();
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'offline'>('idle');
  const lastSaved = useRef(mine?.record.answer ?? '');
  const answerRef = useRef(answer);
  useEffect(() => { answerRef.current = answer; }, [answer]);

  useEffect(() => {
    let live = true;
    void api.getBelovedTodayStudy(data.token, content.day)
      .then((next) => {
        if (live) {
          setStudyView({ day: content.day, study: next });
          setStudyProblem(null);
        }
      })
      .catch(() => {
        // The regular devotion below is complete on its own; a quiet fallback
        // is kinder than a broken Today tab.
        if (live) {
          setStudyView({ day: content.day, study: { study: null, enabled: false, books_count: 0 } });
          setStudyProblem({
            day: content.day,
            message: 'The book study could not be loaded. The regular daily devotion is shown below.',
          });
        }
      });
    return () => {
      live = false;
    };
  }, [data.token, content.day]);

  // While a study request is queued (the household model was down), keep
  // polling for the finished study.
  useEffect(() => {
    if (!studyQueued) return;
    let live = true;
    const poll = async () => {
      try {
        const next = await api.getBelovedTodayStudy(data.token, content.day);
        if (live && next.study) {
          setStudyQueued(null);
          setStudyView({ day: content.day, study: next });
          setStudyProblem(null);
        }
      } catch {
        // Keep polling; the study may still arrive.
      }
    };
    void poll();
    const interval = setInterval(() => void poll(), 5000);
    return () => {
      live = false;
      clearInterval(interval);
    };
  }, [studyQueued, data.token, content.day]);

  const generate = async (advance = false, force = false) => {
    setStudyBusy(true);
    try {
      const made = await api.generateBelovedTodayStudy(data.token, {
        day: content.day,
        ...(advance ? { advance: true } : {}),
        ...(force ? { force: true } : {}),
      });
      if (made && 'queued' in made) {
        // The model is down: the study is queued and will appear when the
        // background job finishes. Keep polling for it.
        setStudyQueued(made);
        return;
      }
      setStudyView({ day: content.day, study: { study: made.study, enabled: true, books_count: studyState?.books_count ?? 1 } });
      setStudyProblem(null);
      setStudyQueued(null);
      showStudy();
    } catch (error) {
      const detail = errorText(error, 'The book study could not be generated just now.');
      setStudyProblem({
        day: content.day,
        message: `${detail} The regular daily devotion is still available below.`,
      });
      toast.error(detail);
    } finally {
      setStudyBusy(false);
    }
  };

  const store = (next: DevotionRecord) =>
    run(async () => {
      await data.save('devotion', next, mine ? { id: mine.id, notify: true } : { notify: true });
      lastSaved.current = next.answer ?? '';
      setSaveState('saved');
      onConfirm?.({ text: 'Saved', tone: 'quiet' });
    }, 'Could not save');

  // Autosave the answer quietly after a pause (fault 9).
  useEffect(() => {
    const trimmed = answer.trim();
    if (trimmed === (lastSaved.current ?? '').trim()) return;
    if (!trimmed) return;
    const t = window.setTimeout(() => {
      void (async () => {
        try {
          const current = answerRef.current.trim();
          if (!current || current === (lastSaved.current ?? '').trim()) return;
          await data.save('devotion', { b: 'devotion', day: content.day, done: mine?.record.done ?? false, answer: current }, mine ? { id: mine.id, notify: true } : { notify: true });
          lastSaved.current = current;
          setSaveState('saved');
        } catch {
          // Keep the text in place; it will try again on the next edit.
          setSaveState('offline');
        }
      })();
    }, 1200);
    return () => window.clearTimeout(t);
  }, [answer, content.day, data, mine]);

  const readyToGenerate = !studyLoading && Boolean(studyState?.enabled) && (studyState?.books_count ?? 0) > 0 && !studyState?.study;
  let fallbackNotice: string | null = null;
  if (!study && !preferCatalog) {
    if (studyProblem?.day === content.day) {
      // A quiet fallback: the regular devotion is still ready below.
      fallbackNotice = studyProblem.message;
    }
    // Book-study setup lives in Settings, not on this page (fault 8).
  }

  return (
    <div className="space-y-4" data-testid="beloved-today">
      {studyQueued && (
        <p role="status" className="rounded-xl bg-amber-500/10 px-3 py-2 text-xs leading-relaxed text-amber-100" data-testid="beloved-study-queued">
          {studyQueued.message}
        </p>
      )}
      {fallbackNotice && (
        <p role="status" className="rounded-xl bg-amber-500/10 px-3 py-2 text-xs leading-relaxed text-amber-100" data-testid="beloved-study-fallback-notice">
          {fallbackNotice}
        </p>
      )}
      {readyToGenerate && (
        <Card>
          <span className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-amber-200/80">
            <BookOpen size={13} aria-hidden /> Book &amp; Bible study
          </span>
          <p className="mt-1 text-sm leading-relaxed text-[#ead9ca]">
            Read a little from the book you chose, alongside Scripture, and talk it over together.
          </p>
          <button type="button" disabled={studyBusy} onClick={() => void generate()} data-testid="beloved-study-generate"
            className={`${primary} mt-3 w-full`}>
            {studyBusy ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <BookOpen size={15} aria-hidden />}
            Generate today's book &amp; Bible study
          </button>
        </Card>
      )}

      {study ? (
        <Card>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="rounded-full bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-rose-100" data-testid="beloved-study-section">
              {study.section_label}
            </span>
            <button type="button" onClick={showCatalog} data-testid="beloved-study-show-devotion"
              className="flex min-h-11 items-center rounded-xl px-2 text-xs font-semibold text-rose-200 hover:bg-white/5">
              Regular devotion
            </button>
          </div>
          <span className="mt-2 block text-xs font-semibold uppercase tracking-wide text-amber-200/80">{dayLabel(today)}</span>
          <h3 className="mt-1 font-serif text-xl font-semibold text-white" data-testid="beloved-study-title">{study.title}</h3>
          <p className="mt-1 text-xs text-[#cdb8a8]" data-testid="beloved-study-book">
            From <span className="font-semibold text-rose-100">{study.book_title}</span>
            {study.book_author ? <> by {study.book_author}</> : null}
          </p>
          {study.related_books && study.related_books.length > 0 && (
            <p className="mt-1 text-xs text-[#cdb8a8]" data-testid="beloved-study-related-books">
              Also drawing from:{' '}
              {study.related_books.map((rb, idx) => (
                <span key={`${rb.book_id}-${idx}`}>
                  {idx > 0 ? ', ' : null}
                  <span className="font-medium text-rose-100/90">{rb.book_title}</span>
                  {rb.section_label ? ` (${rb.section_label})` : ''}
                </span>
              ))}
            </p>
          )}
          <blockquote className="mt-3 border-l-2 border-rose-400/50 pl-3 font-serif text-[15px] leading-relaxed text-rose-50" data-testid="beloved-verse-text">
            {verse.loading ? 'Loading...' : verse.failed ? 'The verse could not be loaded; open the Bible to read it.' : verse.text}
            <cite className="mt-1 block text-xs font-semibold not-italic text-rose-200" data-testid="beloved-study-ref">{study.scripture_ref}</cite>
          </blockquote>
          <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-[#ead9ca]" data-testid="beloved-study-reflection">{study.reflection}</p>
          {study.related_scriptures && study.related_scriptures.length > 0 && (
            <div className="mt-3 rounded-xl bg-white/5 px-3 py-2.5" data-testid="beloved-study-related-scriptures">
              <span className="block text-[11px] font-semibold uppercase tracking-wide text-amber-200/80">
                Related Scripture
              </span>
              <ul className="mt-1.5 space-y-2">
                {study.related_scriptures.map((item) => (
                  <li key={item.ref} className="text-xs leading-relaxed text-rose-50/90">
                    <span className="font-semibold text-rose-200">{item.ref}:</span> {item.text}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="mt-3 text-sm italic text-rose-100" data-testid="beloved-study-prayer">Pray together: {study.prayer}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" disabled={studyBusy} onClick={() => void generate(true)} data-testid="beloved-study-next" className={quiet}>
              {studyBusy ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <ArrowRight size={15} aria-hidden />} Next section
            </button>
            <button type="button" disabled={studyBusy} onClick={() => void generate(false, true)} data-testid="beloved-study-regenerate" className={quiet}>
              {studyBusy ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <RefreshCw size={15} aria-hidden />} Regenerate
            </button>
          </div>
        </Card>
      ) : (
        <Card>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">{dayLabel(today)}</span>
            {studyState?.study && (
              <button type="button" onClick={showStudy} data-testid="beloved-study-show-book"
                className="flex min-h-11 items-center rounded-xl px-2 text-xs font-semibold text-rose-200 hover:bg-white/5">
                Back to the book study
              </button>
            )}
          </div>
          <h3 className="mt-1 font-serif text-xl font-semibold text-white">{content.devotion.title}</h3>
          <blockquote className="mt-3 border-l-2 border-rose-400/50 pl-3 font-serif text-[15px] leading-relaxed text-rose-50" data-testid="beloved-verse-text">
            {verse.loading ? 'Loading...' : verse.failed ? 'The verse could not be loaded; open the Bible to read it.' : verse.text}
            <cite className="mt-1 block text-xs font-semibold not-italic text-rose-200">{content.devotion.ref}</cite>
          </blockquote>
          <p className="mt-3 text-sm leading-relaxed text-[#ead9ca]" data-testid="beloved-reflection">{content.devotion.reflection}</p>
          <p className="mt-3 text-sm italic text-rose-100">Pray together: {content.devotion.prayer}</p>
        </Card>
      )}

      <Vine className="text-rose-300/30" />
      <Card>
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">Talk about it together</span>
        {study ? (
          <ul className="mt-2 space-y-2" data-testid="beloved-study-questions">
            {study.discussion_questions.map((question, index) => (
              <li key={index} className="flex gap-2 break-words text-base text-white" data-testid="beloved-study-question">
                <span className="text-rose-300" aria-hidden>{index + 1}.</span>
                <span>{question}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 break-words text-base font-semibold text-white" data-testid="beloved-question">{content.question}</p>
        )}
        <Field label="Your answer (only the two of you see it)">
          <textarea value={answer} onChange={(e) => { setAnswer(e.target.value); setSaveState('idle'); }} rows={3} maxLength={4000} data-testid="beloved-answer"
            className="glass-input mt-2 w-full resize-y text-base sm:text-sm" />
        </Field>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button type="button" disabled={busy} data-testid="beloved-devotion-done" className={mine?.record.done ? quiet : primary}
            onClick={() => void store({ b: 'devotion', day: content.day, done: !mine?.record.done, ...(answer.trim() ? { answer: answer.trim() } : {}) })}>
            {mine?.record.done ? <><CheckCircle2 size={15} aria-hidden /> Done today</> : <><Check size={15} aria-hidden /> Done today</>}
          </button>
          <span className="min-h-11 inline-flex items-center px-1 text-xs text-[#cdb8a8]" aria-live="polite" data-testid="beloved-answer-status">
            {saveState === 'saving' ? 'Saving…' : saveState === 'saved' ? 'Saved' : saveState === 'offline' ? 'Saved on this device for now' : ''}
          </span>
          <button type="button" disabled={busy || !answer.trim()} data-testid="beloved-answer-save" className="min-h-11 rounded-xl px-2 text-xs font-medium text-[#cdb8a8] underline decoration-rose-300/30 underline-offset-2 hover:text-[#ead9ca] disabled:opacity-50"
            onClick={() => void store({ b: 'devotion', day: content.day, done: mine?.record.done ?? false, answer: answer.trim() })}>
            Save now
          </button>
        </div>
        {mine?.record.answer && theirs?.record.answer ? (
          <div className="mt-3 rounded-2xl border border-rose-300/20 bg-rose-500/10 p-3" data-testid="beloved-their-answer">
            <p className="text-xs font-semibold uppercase tracking-wide text-[#e6c99a]">You both answered</p>
            <div className="mt-2 space-y-2 text-sm text-[#f2e7db]">
              <div>
                <span className="block text-xs font-semibold text-rose-200">You</span>
                <span className="mt-0.5 block whitespace-pre-wrap break-words">{mine.record.answer}</span>
              </div>
              <div>
                <span className="block text-xs font-semibold text-rose-200">{theirs.byName}</span>
                <span className="mt-0.5 block whitespace-pre-wrap break-words">{theirs.record.answer}</span>
              </div>
            </div>
          </div>
        ) : theirs ? (
          <div className="mt-3 rounded-xl bg-rose-500/10 p-3 text-sm text-rose-50" data-testid="beloved-their-answer">
            <span className="block text-xs font-semibold text-rose-200">
              {theirs.byName}{theirs.record.done ? " finished today's devotion" : ''}
            </span>
            {theirs.record.answer && <span className="mt-1 block whitespace-pre-wrap break-words">{theirs.record.answer}</span>}
          </div>
        ) : null}
      </Card>
    </div>
  );
}

// --- Love notes and prayer -----------------------------------------------------------

export function NotesSection({ data, onConfirm }: { data: BelovedData; onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void }) {
  const [note, setNote] = useState('');
  const [prayer, setPrayer] = useState('');
  const [prayerFor, setPrayerFor] = useState(data.me);
  const [answering, setAnswering] = useState<string | null>(null);
  const [answerText, setAnswerText] = useState('');
  const [busy, run] = useBusy();
  const spouseName = data.spouse?.display_name ?? 'your spouse';
  const spouseUsername = data.spouse?.username ?? '';
  const open = data.view.prayers.filter((p) => !p.record.answeredAt);
  const answered = data.view.prayers.filter((p) => p.record.answeredAt);

  const sendNote = (event: FormEvent) => {
    event.preventDefault();
    if (!note.trim()) return;
    void run(async () => {
      await data.save('note', { b: 'note', text: note.trim().slice(0, 4000) }, { notify: true });
      setNote('');
      onConfirm?.({ text: `Sent to ${spouseName}`, tone: 'love' });
    }, 'Could not send the note');
  };

  const addPrayer = (event: FormEvent) => {
    event.preventDefault();
    if (!prayer.trim()) return;
    void run(async () => {
      await data.save('prayer', { b: 'prayer', text: prayer.trim().slice(0, 4000), ...(prayerFor ? { for: prayerFor } : {}) }, { notify: true });
      setPrayer('');
      onConfirm?.({ text: 'Shared', tone: 'quiet' });
    }, 'Could not share the prayer request');
  };

  const prayed = (p: Opened<PrayerRecord>) =>
    run(async () => {
      await data.save('prayer', markPrayed(p.record, data.me, Date.now() / 1000), { id: p.id });
      onConfirm?.({ text: 'Prayed', tone: 'quiet' });
    }, 'Could not save');

  const markAnswered = (p: Opened<PrayerRecord>) =>
    run(async () => {
      await data.save('prayer', { ...p.record, answeredAt: Math.floor(Date.now() / 1000), ...(answerText.trim() ? { answer: answerText.trim() } : {}) }, { id: p.id, notify: true });
      setAnswering(null);
      setAnswerText('');
      onConfirm?.({ text: 'Praise God!', tone: 'love' });
    }, 'Could not save');

  const whoFor = (p: PrayerRecord) => data.couple.find((c) => c.username === p.for)?.display_name;

  return (
    <div className="space-y-5" data-testid="beloved-notes">
      <section>
        <Heading>Love notes</Heading>
        <form onSubmit={sendNote} className="space-y-2">
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={4000} placeholder={`Write something for ${spouseName}...`}
            aria-label="Love note" data-testid="beloved-note-input" className="glass-input w-full resize-y text-base sm:text-sm" />
          <button type="submit" disabled={busy || !note.trim()} data-testid="beloved-note-send" className={`${primary} w-full`}>
            <Send size={15} aria-hidden /> Send note
          </button>
        </form>
        <ul className="mt-3 space-y-2">
          {data.view.notes.slice(0, 30).map((n) => (
            <li key={n.id} data-testid="beloved-note"
              className={`min-w-0 rounded-2xl p-3 text-sm ${n.own ? 'ml-6 bg-gradient-to-br from-rose-600/40 to-fuchsia-600/30 text-white' : 'mr-6 border border-rose-300/15 bg-white/[0.04] text-[#f2e7db]'}`}>
              {n.own ? (
                <span className="block whitespace-pre-wrap break-words">{n.record.b === 'note' ? n.record.text : ''}</span>
              ) : (
                <ExpandableSpouseItem token={data.token} kind="note" recordId={n.id} testId="beloved-note-body">
                  <span className="block whitespace-pre-wrap break-words">{n.record.b === 'note' ? n.record.text : ''}</span>
                </ExpandableSpouseItem>
              )}
              <span className="mt-1 flex items-center justify-between gap-2 text-[11px] text-[#d4bcac]">
                <span className="min-w-0 truncate">{n.own ? 'You' : n.byName} | {friendlyStamp(n.at)}</span>
                {n.own && <ReadMarker read={hasRead(data.activity, 'note', n.at, spouseUsername)} />}
                {n.own && (
                  <button type="button" aria-label="Delete note" onClick={() => void run(() => data.remove('note', n.id), 'Could not delete')}
                    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-[#d4bcac] hover:bg-white/10">
                    <Trash2 size={14} />
                  </button>
                )}
              </span>
            </li>
          ))}
          {!data.view.notes.length && <li className="py-3 text-center text-sm text-[#cdb8a8]">No notes yet. Leave the first one.</li>}
        </ul>
      </section>

      <Vine className="text-rose-300/30" />

      <section>
        <Heading>Praying for each other</Heading>
        <form onSubmit={addPrayer} className="space-y-2">
          <textarea value={prayer} onChange={(e) => setPrayer(e.target.value)} rows={2} maxLength={4000} placeholder="What can we pray about?"
            aria-label="Prayer request" data-testid="beloved-prayer-input" className="glass-input w-full resize-y text-base sm:text-sm" />
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex min-h-11 min-w-0 flex-1 items-center gap-2 text-sm text-[#d4bcac]">
              For
              <select value={prayerFor} onChange={(e) => setPrayerFor(e.target.value)} data-testid="beloved-prayer-for" className="glass-input min-h-11 min-w-0 flex-1 text-base sm:text-sm">
                {data.couple.map((c) => (
                  <option key={c.username} value={c.username}>{c.me ? 'Me' : c.display_name}</option>
                ))}
                <option value="">Both of us</option>
              </select>
            </label>
            <button type="submit" disabled={busy || !prayer.trim()} data-testid="beloved-prayer-add" className={primary}>
              <HandHeart size={15} aria-hidden /> Share
            </button>
          </div>
        </form>
        <ul className="mt-3 space-y-2">
          {open.map((p) => (
            <li key={p.id} className="rounded-2xl border border-rose-300/10 bg-white/[0.04] p-3" data-testid="beloved-prayer">
              {p.own ? (
                <span className="block whitespace-pre-wrap break-words text-sm text-[#f2e7db]">{p.record.text}</span>
              ) : (
                <ExpandableSpouseItem token={data.token} kind="prayer" recordId={p.id} testId="beloved-prayer-body">
                  <span className="block whitespace-pre-wrap break-words text-sm text-[#f2e7db]">{p.record.text}</span>
                </ExpandableSpouseItem>
              )}
              <span className="mt-1 flex flex-wrap items-center gap-x-2 text-[11px] text-[#cdb8a8]">
                <span className="min-w-0 break-words">
                  {p.own ? 'You' : p.byName}{whoFor(p.record) ? ` | for ${whoFor(p.record)}` : ' | for both of you'}
                  {prayedCount(p.record) > 0 && ` | prayed ${prayedCount(p.record)} ${prayedCount(p.record) === 1 ? 'time' : 'times'}`}
                </span>
                {p.own && <ReadMarker read={hasRead(data.activity, 'prayer', p.at, spouseUsername)} />}
              </span>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" disabled={busy} onClick={() => void prayed(p)} data-testid="beloved-prayed" className={quiet}>
                  <Heart size={14} aria-hidden /> Prayed for this
                </button>
                <button type="button" disabled={busy} onClick={() => setAnswering(answering === p.id ? null : p.id)} data-testid="beloved-answered-open" className={quiet}>
                  <CheckCircle2 size={14} aria-hidden /> Answered
                </button>
              </div>
              {answering === p.id && (
                <div className="mt-2 space-y-2">
                  <input value={answerText} onChange={(e) => setAnswerText(e.target.value)} placeholder="How did God answer? (optional)" maxLength={4000}
                    aria-label="How it was answered" data-testid="beloved-answer-how" className="glass-input min-h-11 w-full text-base sm:text-sm" />
                  <button type="button" disabled={busy} onClick={() => void markAnswered(p)} data-testid="beloved-answered-save" className={`${primary} w-full`}>
                    Mark answered
                  </button>
                </div>
              )}
            </li>
          ))}
          {!open.length && <li className="py-3 text-center text-sm text-[#cdb8a8]">No open prayer requests.</li>}
        </ul>
        {answered.length > 0 && (
          <div className="mt-4" data-testid="beloved-answered">
            <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-amber-100">
              <Pomegranate size={16} /> Answered prayers ({answered.length})
            </p>
            <ul className="space-y-2">
              {answered.map((p) => (
                <li key={p.id} className="rounded-2xl border border-amber-300/15 bg-amber-400/[0.06] p-3 text-sm text-[#f2e7db]" data-testid="beloved-answered-prayer">
                  <span className="block whitespace-pre-wrap break-words">{p.record.text}</span>
                  {p.record.answer && <span className="mt-1 block whitespace-pre-wrap break-words text-amber-100">{p.record.answer}</span>}
                  <span className="mt-1 block text-[11px] text-[#cdb8a8]">Answered {friendlyStamp(p.record.answeredAt ?? p.at)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </div>
  );
}

// --- Date night ideas -----------------------------------------------------------------

const KIND_LABEL: Record<string, string> = { home: 'At home', out: 'Out', outdoors: 'Outdoors', serve: 'Serve together', faith: 'Faith' };

export function DatesSection({ data, onConfirm }: { data: BelovedData; onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void }) {
  const [busy, run] = useBusy();
  const [custom, setCustom] = useState('');
  const [showAll, setShowAll] = useState(false);
  const [planning, setPlanning] = useState<{ key: string; idea?: string; title: string } | null>(null);
  const [planDay, setPlanDay] = useState('');
  const [planTime, setPlanTime] = useState('');
  // Surprise us card state
  const [surpriseMood, setSurpriseMood] = useState<'all' | 'home' | 'out' | 'outdoors' | 'serve' | 'faith'>('all');
  const [surpriseFlipped, setSurpriseFlipped] = useState(false);
  const [surpriseIdea, setSurpriseIdea] = useState<typeof DATE_IDEAS[0] | null>(null);
  const spouseName = data.spouse?.display_name ?? 'your spouse';
  const spouseUsername = data.spouse?.username ?? '';
  const suggested = data.view.ideas.filter((i) => !i.record.doneAt);
  const done = data.view.ideas.filter((i) => i.record.doneAt);
  const taken = new Set(suggested.map((i) => i.record.idea).filter(Boolean));
  const todayKey = formatDay(localToday());
  // A fresh handful each day, the same on both phones.
  const offset = (dailyContent(localToday()).day.split('-').reduce((a, b) => a + Number(b), 0) * 7) % DATE_IDEAS.length;
  const rotated = [...DATE_IDEAS.slice(offset), ...DATE_IDEAS.slice(0, offset)].filter((i) => !taken.has(i.id));
  const list = showAll ? rotated : rotated.slice(0, 8);

  // Filter ideas by mood for surprise card
  const ideasForSurprise = surpriseMood === 'all' ? rotated : rotated.filter((i) => i.kind === surpriseMood);

  const shuffleSurprise = () => {
    if (!ideasForSurprise.length) return;
    const pick = ideasForSurprise[Math.floor(Math.random() * ideasForSurprise.length)];
    setSurpriseIdea(pick);
    setSurpriseFlipped(true);
  };

  const suggest = (record: IdeaRecord) =>
    run(async () => {
      await data.save('idea', record, { notify: true });
      onConfirm?.({ text: `Suggested to ${spouseName}`, tone: 'love' });
    }, 'Could not suggest it');

  const title = (r: IdeaRecord) => (r.idea ? dateIdea(r.idea)?.title : undefined) ?? r.custom ?? 'A date';

  const openPlan = (key: string, idea: string | undefined, ideaTitle: string) => {
    setPlanning((current) => (current?.key === key ? null : { key, idea, title: ideaTitle }));
    setPlanDay('');
    setPlanTime('');
  };

  const planIt = (event: FormEvent) => {
    event.preventDefault();
    if (!planning || !planDay) return;
    void run(async () => {
      const record = { b: 'plan' as const, day: planDay, ...(planTime ? { time: planTime } : {}), ...(planning.idea ? { idea: planning.idea } : {}), ...(planning.idea ? {} : { note: planning.title }) };
      await data.save('plan', record, { notify: true });
      setPlanning(null);
      setPlanDay('');
      setPlanTime('');
      onConfirm?.({ text: `Planned. ${spouseName} will get a reminder.`, tone: 'love' });
    }, 'Could not plan it');
  };

  const planForm = planning ? (
    <form onSubmit={planIt} className="mt-2 space-y-2 rounded-xl border border-indigo-300/15 bg-indigo-500/[0.07] p-3" data-testid="beloved-idea-plan-form">
      <p className="text-xs font-semibold text-[#f2d7c9]">Plan "{planning.title}"</p>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold text-[#d4bcac]">Day</span>
          <input type="date" value={planDay} min={todayKey} onChange={(e) => setPlanDay(e.target.value)} data-testid="beloved-idea-plan-day"
            className="glass-input min-h-11 w-full text-base sm:text-sm" />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold text-[#d4bcac]">Time (optional)</span>
          <input type="time" value={planTime} onChange={(e) => setPlanTime(e.target.value)} data-testid="beloved-idea-plan-time"
            className="glass-input min-h-11 w-full text-base sm:text-sm" />
        </label>
      </div>
      <div className="flex gap-2">
        <button type="submit" disabled={busy || !planDay} data-testid="beloved-idea-plan-save" className={`${primary} flex-1`}>
          {busy ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <CalendarHeart size={15} aria-hidden />} Add to calendar
        </button>
        <button type="button" onClick={() => setPlanning(null)} data-testid="beloved-idea-plan-cancel" className={quiet}>Cancel</button>
      </div>
      <p className="text-[11px] text-[#cdb8a8]">Added to Just us. {spouseName} gets a quiet notice and you both get a reminder.</p>
    </form>
  ) : null;

  return (
    <div className="space-y-5" data-testid="beloved-dates">
      {suggested.length > 0 && (
        <section>
          <Heading>Suggested</Heading>
          <ul className="space-y-2">
            {suggested.map((i) => {
              const ideaTitle = title(i.record);
              return (
                <li key={i.id} className="rounded-2xl border border-rose-300/15 bg-rose-500/10 p-3" data-testid="beloved-suggested">
                  <div className="flex min-w-0 items-start gap-3">
                    <span className="min-w-0 flex-1">
                      {i.own ? (
                        <span className="block break-words font-semibold text-white">{ideaTitle}</span>
                      ) : (
                        <ExpandableSpouseItem token={data.token} kind="idea" recordId={i.id} testId="beloved-idea-body">
                          <span className="block break-words font-semibold text-white">{ideaTitle}</span>
                        </ExpandableSpouseItem>
                      )}
                      <span className="flex flex-wrap items-center gap-x-2 text-xs text-[#d4bcac]">
                        <span className="min-w-0 break-words">{i.own ? 'You suggested it' : `${i.byName} suggested it`} | {friendlyStamp(i.at)}</span>
                        {i.own && <ReadMarker read={hasRead(data.activity, 'idea', i.at, spouseUsername)} />}
                      </span>
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button type="button" disabled={busy} data-testid="beloved-idea-plan" className={quiet}
                      onClick={() => openPlan(`suggested:${i.id}`, i.record.idea, ideaTitle)}>
                      <CalendarHeart size={14} aria-hidden /> Plan it
                    </button>
                    <button type="button" disabled={busy} data-testid="beloved-idea-done" className={quiet}
                      onClick={() => void run(() => data.save('idea', { ...i.record, doneAt: Math.floor(Date.now() / 1000) }, { id: i.id, notify: true }).then(() => undefined), 'Could not save')}>
                      <Check size={14} aria-hidden /> Done
                    </button>
                  </div>
                  {planning?.key === `suggested:${i.id}` && planForm}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      <section>
        <Heading>Date night ideas</Heading>
        <ul className="grid gap-2 sm:grid-cols-2">
          {list.map((idea) => (
            <li key={idea.id} className="flex min-w-0 flex-col rounded-2xl border border-rose-300/10 bg-white/[0.04] p-3" data-testid="beloved-idea">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-amber-200/80">{KIND_LABEL[idea.kind]}</span>
              <span className="mt-0.5 break-words font-semibold text-white">{idea.title}</span>
              <span className="mt-1 flex-1 break-words text-sm text-[#d4bcac]">{idea.detail}</span>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" disabled={busy} onClick={() => void suggest({ b: 'idea', idea: idea.id })} data-testid="beloved-idea-suggest" className={quiet}>
                  <Heart size={14} aria-hidden /> Suggest to {spouseName}
                </button>
                <button type="button" disabled={busy} onClick={() => openPlan(`idea:${idea.id}`, idea.id, idea.title)} data-testid="beloved-idea-plan" className={quiet}>
                  <CalendarHeart size={14} aria-hidden /> Plan it
                </button>
              </div>
              {planning?.key === `idea:${idea.id}` && planForm}
            </li>
          ))}
        </ul>
        {!showAll && rotated.length > list.length && (
          <button type="button" onClick={() => setShowAll(true)} className={`${quiet} mt-2 w-full`} data-testid="beloved-ideas-more">
            Show all {rotated.length} ideas
          </button>
        )}

        {/* Surprise Us card */}
        <div className="mt-4" data-testid="beloved-surprise">
          <div className="relative perspective-1000">
            <div className={`relative w-full transition-transform duration-700 transform-style-3d ${surpriseFlipped ? 'rotate-y-180' : ''}`} data-testid="beloved-surprise-inner">
              {/* Front: Surprise Us */}
              <div className="absolute inset-0 backface-hidden rounded-2xl border border-rose-300/15 bg-gradient-to-br from-[#6a2f45]/40 via-[#7a3a4a]/30 to-[#8a5a3a]/30 p-6 text-center">
                <div className="flex flex-col items-center gap-3">
                  <div className="flex items-center justify-center gap-2">
                    <Lily size={24} className="text-rose-300" />
                    <span className="font-serif text-xl font-semibold text-[#f7efe7]">Surprise us</span>
                    <Pomegranate size={24} className="text-amber-300" />
                  </div>
                  <p className="text-sm text-[#ead9ca]">Shuffle for a spontaneous date idea</p>
                  <div className="flex flex-wrap items-center justify-center gap-2 mt-2">
                    <label className="flex items-center gap-2 text-xs text-[#d4bcac]">
                      <span>Mood:</span>
                      <select value={surpriseMood} onChange={(e) => setSurpriseMood(e.target.value as typeof surpriseMood)} className="glass-input min-h-9 text-xs sm:text-sm bg-white/[0.07]">
                        <option value="all">All moods</option>
                        <option value="home">At home</option>
                        <option value="out">Out</option>
                        <option value="outdoors">Outdoors</option>
                        <option value="serve">Serve together</option>
                        <option value="faith">Faith</option>
                      </select>
                    </label>
                  </div>
                  <button
                    type="button"
                    disabled={busy || !ideasForSurprise.length}
                    onClick={shuffleSurprise}
                    data-testid="beloved-surprise-shuffle"
                    className="mt-3 inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-[#b84563] to-[#8a3a5f] px-4 py-2 text-sm font-semibold text-[#fff7f2] disabled:opacity-50"
                  >
                    <Shuffle size={16} aria-hidden /> Shuffle
                  </button>
                  {!ideasForSurprise.length && <p className="mt-2 text-xs text-[#cdb8a8]">No ideas match this mood</p>}
                </div>
              </div>

              {/* Back: Revealed idea */}
              {surpriseFlipped && surpriseIdea && (
                <div className="absolute inset-0 backface-hidden rotate-y-180 rounded-2xl border border-rose-300/15 bg-white/[0.04] p-4 text-center">
                  <Vine className="mx-auto text-rose-300/40" />
                  <span className="block text-[11px] font-semibold uppercase tracking-wide text-amber-200/80">{KIND_LABEL[surpriseIdea.kind]}</span>
                  <span className="mt-1 block break-words font-serif text-lg font-semibold text-white">{surpriseIdea.title}</span>
                  <span className="mt-2 block break-words text-sm text-[#d4bcac]">{surpriseIdea.detail}</span>
                  <div className="mt-4 flex flex-wrap justify-center gap-2">
                    <button type="button" disabled={busy} onClick={() => void suggest({ b: 'idea', idea: surpriseIdea!.id })} data-testid="beloved-surprise-suggest" className={quiet}>
                      <Heart size={14} aria-hidden /> Suggest to {spouseName}
                    </button>
                    <button type="button" disabled={busy} onClick={() => openPlan(`surprise:${surpriseIdea.id}`, surpriseIdea.id, surpriseIdea.title)} data-testid="beloved-surprise-plan" className={quiet}>
                      <CalendarHeart size={14} aria-hidden /> Plan it
                    </button>
                    <button type="button" onClick={() => { setSurpriseFlipped(false); setSurpriseIdea(null); }} data-testid="beloved-surprise-again" className="min-h-11 rounded-xl px-3 text-xs font-medium text-[#cdb8a8] underline decoration-rose-300/30 underline-offset-2 hover:text-[#ead9ca]">
                      Shuffle again
                    </button>
                  </div>
                  {planning?.key === `surprise:${surpriseIdea.id}` && planForm}
                </div>
              )}
            </div>
          </div>
        </div>

        <form
          className="mt-3 flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (!custom.trim()) return;
            void suggest({ b: 'idea', custom: custom.trim().slice(0, 200) }).then(() => setCustom(''));
          }}
        >
          <input value={custom} onChange={(e) => setCustom(e.target.value)} maxLength={200} placeholder="Your own idea" aria-label="Your own date idea"
            className="glass-input min-h-11 min-w-0 flex-1 text-base sm:text-sm" />
          <button type="submit" disabled={busy || !custom.trim()} className={primary} aria-label="Suggest your idea">
            <Send size={15} />
          </button>
        </form>
      </section>
      {done.length > 0 && (
        <section>
          <Heading>Dates we have had ({done.length})</Heading>
          <ul className="space-y-1.5">
            {done.map((i) => (
              <li key={i.id} className="flex items-center gap-2 text-sm text-[#d4bcac]" data-testid="beloved-idea-had">
                <CheckCircle2 size={14} className="shrink-0 text-emerald-300" aria-hidden />
                <span className="min-w-0 flex-1 truncate">{title(i.record)}</span>
                <span className="shrink-0 text-xs text-slate-500">{friendlyStamp(i.record.doneAt ?? i.at)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

export function SupportSection({ token, spouseName }: { token: string; spouseName: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ['beloved-cycle-support', token],
    queryFn: () => api.getBelovedCycleSupport(token),
    staleTime: 60_000,
    retry: false,
  });

  if (isLoading) {
    return <p className="flex items-center justify-center gap-2 py-10 text-sm text-[#cdb8a8]"><Loader2 size={16} className="animate-spin" /> Loading...</p>;
  }
  if (error || !data?.available) {
    return (
      <section className="space-y-3" data-testid="beloved-support-unavailable">
        <Heading>Support</Heading>
        <Card>
          <p className="text-sm text-[#d4bcac]">Cycle support is not available right now.</p>
          <p className="mt-1 text-xs text-slate-500">Your wife can turn this on from her Cycle settings when she wants to share it.</p>
        </Card>
      </section>
    );
  }

  return (
    <section className="space-y-4" data-testid="beloved-support">
      <Heading>Support for {spouseName}</Heading>
      <Card>
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">Current phase</span>
        <p className="mt-1 text-lg font-semibold text-white">{data.phase_label}</p>
        {data.gentle_reminder && <p className="mt-1 text-sm text-[#d4bcac]">{data.gentle_reminder}</p>}
        {data.days_until_next_period != null && (
          <p className="mt-1 text-xs text-[#cdb8a8]">Next period estimate: {data.next_period_start ?? 'unknown'} ({data.days_until_next_period} days)</p>
        )}
        <p className="mt-2 text-[10px] text-slate-500">Confidence: {data.confidence}. {data.disclaimer}</p>
      </Card>

      <Card>
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">{data.title || 'Ways to support'}</span>
        <ul className="mt-2 space-y-2">
          {(data.tips ?? []).map((tip, i) => (
            <li key={i} className="text-sm text-[#ead9ca]">{tip}</li>
          ))}
        </ul>
      </Card>

      <Card>
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">Encouragement and care</span>
        <ul className="mt-2 space-y-2">
          {(data.encouragement ?? []).map((tip, i) => (
            <li key={i} className="text-sm text-[#ead9ca]">{tip}</li>
          ))}
        </ul>
      </Card>

      <Card>
        <span className="text-xs font-semibold uppercase tracking-wide text-amber-200/80">Meal or treat ideas</span>
        <p className="mt-1 text-sm text-[#d4bcac]">A simple meal or treat can be a kind support.</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {(data.meal_ideas ?? []).map((link) => (
            <Link key={link.href} to={link.href} className="rounded-full border border-rose-300/20 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-100 hover:bg-rose-500/20">
              {link.label}
            </Link>
          ))}
        </div>
      </Card>

      <p className="text-[11px] text-slate-500">This view shows only gentle phase and support information. It never shows raw logs, symptoms, flow, temperature, or notes.</p>
    </section>
  );
}
