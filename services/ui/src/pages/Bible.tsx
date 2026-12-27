import AutoScrollControl from '../components/reading/AutoScrollControl';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookMarked, BookOpen, Brain, ChevronLeft, ChevronRight, Gamepad2, Sparkles, Trophy } from 'lucide-react';
import { api } from '../services/api';
import { useHaptics } from '../hooks/useHaptics';
import type {
  BibleBookInfo,
  BibleMark,
  BiblePosition,
  BibleEditionInfo,
  BiblePreferences,
  BibleStateResponse,
  BibleVerse,
  BibleVersionInfo,
} from '../types/api';
import ReferenceBar from '../components/bible/ReferenceBar';
import BibleSearchResults from '../components/bible/BibleSearchResults';
import { rememberSearch } from '../components/bible/recentSearches';
import { looksLikeReference } from '../components/bible/references';
import ChapterReader from '../components/bible/ChapterReader';
import ParallelReader from '../components/bible/ParallelReader';
import FocusReader from '../components/bible/FocusReader';
import { pageStyle, toneOf } from '../components/bible/readingPage';
import { anchorAt, measureVerses, scrollTopFor } from '../components/bible/verseAnchor';
import { useSwipe } from '../lib/useSwipe';
import { PHONE_QUERY, useMediaQuery } from '../hooks/useMediaQuery';
import VerseActionSheet from '../components/bible/VerseActionSheet';
import BibleReadAloud from '../components/bible/BibleReadAloud';
import ChapterNotes from '../components/bible/ChapterNotes';
import BibleToday from '../components/bible/BibleToday';
import BibleProgress from '../components/bible/BibleProgress';
import BibleGames from '../components/bible/BibleGames';
import BibleMemorize from '../components/bible/BibleMemorize';
import BibleStudySessions from '../components/bible/BibleStudySessions';
import BibleStudyBooks, { type StudyOpenRequest } from '../components/bible/BibleStudyBooks';
import { useAuth } from '../context/AuthContext';
import ImportedDevotionals from '../components/bible/ImportedDevotionals';
import { marksOnVerse } from '../components/bible/verseMarks';
import { errorText } from '../lib/errorText';

type Tab = 'read' | 'today' | 'play' | 'memorize' | 'studies' | 'progress';

const TAB_IDS: Tab[] = ['read', 'today', 'play', 'memorize', 'studies', 'progress'];

const TABS: Array<{ id: Tab; label: string; icon: typeof BookOpen }> = [
  { id: 'read', label: 'Read', icon: BookOpen },
  { id: 'today', label: 'Today', icon: Sparkles },
  { id: 'play', label: 'Play', icon: Gamepad2 },
  { id: 'memorize', label: 'Memorize', icon: Brain },
  { id: 'studies', label: 'Studies', icon: BookMarked },
  { id: 'progress', label: 'Progress', icon: Trophy },
];

const DEFAULT_PREFERENCES: BiblePreferences = {
  default_version: '',
  default_edition: '',
  favorite_version: '',
  compare_version: '',
  cross_version_notes: false,
  show_notes: false,
  font_scale: 1,
  line_height: 1.6,
  theme: 'serif',
  page: 'dark',
  reminder_time: '',
  read_aloud_voice: '',
  split_view: 'compare',
  layout: 'flow',
};


/** Something with digits in it is a passage; anything else is a search. */
function chapterRef(position: BiblePosition): string {
  return `${position.book} ${position.chapter}`;
}

/**
 * How far below the reader's top edge counts as "the top of the page". The
 * sticky passage bar floats over the text, so a verse hidden behind it is not
 * where the reader's eye rests; this inset is roughly that bar's height.
 */
const READER_TOP_INSET = 56;

/** How long a scroll must settle before the verse under the top edge is saved. */
const SCROLL_SETTLE_MS = 700;

/** The verse a reference names ("John 3:16" -> 16), or null for a whole chapter. */
function verseIn(ref: string | null): number | null {
  const match = ref?.match(/:(\d+)/);
  return match ? Number(match[1]) : null;
}

/** The nearest ancestor that scrolls, so the reader's verse can be measured against it. */
function scrollParent(el: HTMLElement | null): HTMLElement | null {
  let node = el?.parentElement ?? null;
  while (node) {
    const { overflowY } = window.getComputedStyle(node);
    if (overflowY === 'auto' || overflowY === 'scroll') return node;
    node = node.parentElement;
  }
  return null;
}

/** Scroll at once, even under a `scroll-behavior: smooth` container, so a resume lands rather than drifts. */
function jumpTo(container: HTMLElement, top: number) {
  const previous = container.style.scrollBehavior;
  container.style.scrollBehavior = 'auto';
  container.scrollTop = Math.max(0, top);
  container.style.scrollBehavior = previous;
}

/**
 * The reading surface: passage box, chapter controls, search results and the
 * per-verse actions.
 *
 * Split out of the page so its state can be *initialised* from the saved
 * reading position rather than corrected into place by an effect afterwards.
 * A restore effect means the first render shows the wrong chapter and then
 * swaps it, which is exactly what makes a reader tap the wrong thing.
 */
function BibleReaderPane({
  state,
  resumePositionRef,
  honoredSeqRef,
  requestedRef,
  requestedVerse,
  requestedSeq,
  onOpenRef,
  onRequestRef,
  marks,
  onMarksChanged,
  preferences,
  onPreferences,
  versions,
  editions,
  version,
  books,
}: {
  state: BibleStateResponse;
  /**
   * The verse last under the reader's eye, carried across tab switches (which
   * remount this pane) so Read resumes at the verse, not the chapter's first
   * line. The pane both reads it to land and writes it as the reader scrolls.
   */
  resumePositionRef: { current: BiblePosition | null };
  /**
   * The identity of the arrival whose named verse has already been landed on.
   * Kept by the parent so a remount (a tab switch) resumes the reader's
   * scrolled place rather than jumping back to the link they arrived by.
   * Numbered, so asking for the same reference again is a new arrival.
   */
  honoredSeqRef: { current: number | null };
  requestedRef: string | null;
  /** Verse from deep link (e.g., ?verse=16) to scroll to on chapter load. */
  requestedVerse: number | null;
  /** Count of explicit requests (search hits, cross-reference taps, Go). */
  requestedSeq: number;
  onOpenRef: (ref: string, verse?: number) => void;
  onRequestRef: (ref: string, verse?: number) => void;
  marks: BibleMark[];
  onMarksChanged: () => Promise<void>;
  preferences: BiblePreferences;
  onPreferences: (patch: Partial<BiblePreferences>) => void;
  versions: BibleVersionInfo[];
  editions: BibleEditionInfo[];
  version: string;
  books: BibleBookInfo[];
}) {
  const { trigger } = useHaptics();
  // The verse to land on is applied by the restore effect below (which reads the
  // resume ref inside the effect, where a ref is allowed). The initial position
  // only decides which chapter loads, and the saved chapter is the right one.
  const [position, setPosition] = useState<BiblePosition>(
    requestedRef ? { book: 'Gen', chapter: 1, verse: 1 } : state.position ?? { book: 'Gen', chapter: 1, verse: 1 }
  );
  // The verse under the reader's eye, keyed by the chapter it belongs to, so the
  // passage pill reads "Psalms 23:3" and follows the page instead of freezing
  // wherever the restore happened to land. A turned page falls back to verse 1
  // until the scroll (or the restore) catches up.
  const [tracked, setTracked] = useState<{ key: string; verse: number } | null>(() => {
    const seed = requestedRef ? { book: 'Gen', chapter: 1, verse: 1 } : state.position ?? { book: 'Gen', chapter: 1, verse: 1 };
    return { key: `${seed.book} ${seed.chapter}`, verse: seed.verse };
  });
  const [input, setInput] = useState(requestedRef ?? chapterRef(position));
  const [searchTerm, setSearchTerm] = useState<string | null>(null);
  const [activeVerse, setActiveVerse] = useState<BibleVerse | null>(null);
  // A verse landed on from a deep link is highlighted until the reader taps another verse.
  const [highlightedKey, setHighlightedKey] = useState<string | null>(null);
  const [speakingVerses, setSpeakingVerses] = useState<{ start: number; end: number } | null>(null);
  const [focusing, setFocusing] = useState(false);
  const [listening, setListening] = useState(false);
  // On a phone the header slides away while reading down the page and comes
  // back on the first scroll up, as in the Bible App, so the text has the
  // whole screen.
  const isPhone = useMediaQuery(PHONE_QUERY);
  const [toolbarVisible, setToolbarVisible] = useState(true);
  // The reading surface, so the verse under the top edge can be measured against
  // the page that actually scrolls it (the shell's `<main>`), and the verse last
  // written to the server, so a settled scroll is not saved twice.
  const surfaceRef = useRef<HTMLElement>(null);
  const lastSavedVerse = useRef<number | null>(null);
  const lastScrollTop = useRef(0);
  const [scrollProgress, setScrollProgress] = useState(0);
  useEffect(() => {
    if (!isPhone) return undefined;
    const onScroll = (event: Event) => {
      const target = event.target;
      if (target instanceof Element && target.closest('[role="dialog"]')) return;
      const top = target instanceof HTMLElement ? target.scrollTop : window.scrollY;
      if (Math.abs(top - lastScrollTop.current) < 8) return;
      const scrollingDown = top > lastScrollTop.current;
      // Hide toolbar when scrolling down past the first screen, show on scroll up or near top
      if (scrollingDown && top > 160) {
        setToolbarVisible(false);
      } else if (!scrollingDown || top <= 160) {
        setToolbarVisible(true);
      }
      lastScrollTop.current = top;
    };
    const onTouchStart = () => {
      // Tap anywhere brings the toolbar back
      setToolbarVisible(true);
    };
    document.addEventListener('scroll', onScroll, { capture: true, passive: true });
    document.addEventListener('touchstart', onTouchStart, { passive: true } as AddEventListenerOptions);
    return () => {
      document.removeEventListener('scroll', onScroll, { capture: true });
      document.removeEventListener('touchstart', onTouchStart, { passive: true } as EventListenerOptions);
    };
  }, [isPhone]);
  // A new requested passage (a link, a search hit, a cross-reference, a turned
  // page) replaces the search and fills the passage box. Adjusted during render
  // rather than by remounting the pane, so Focus mode and the rest of the
  // reader's state survive turning the page.
  const [seenRef, setSeenRef] = useState(requestedRef);
  if (requestedRef !== seenRef) {
    setSeenRef(requestedRef);
    setSearchTerm(null);
    if (requestedRef) setInput(requestedRef);
  }

  const requestRef = searchTerm ?? requestedRef ?? chapterRef(position);
  const searching = searchTerm !== null;

  const { data: passage, isFetching, error, refetch } = useQuery({
    queryKey: ['bible-passage', version, requestRef],
    queryFn: () => api.getBiblePassage(requestRef, version),
    enabled: Boolean(version) && !searching,
    retry: 0,
  });

  // The second translation is only fetched when the reader asked to compare, and
  // when it fails it reads as a comparison that could not load rather than as a
  // missing chapter: the primary passage is still on screen.
  const compareVersion = preferences.compare_version;
  const {
    data: compareData,
    isFetching: compareLoading,
    error: compareError,
    refetch: refetchCompare,
  } = useQuery({
    queryKey: ['bible-passage', compareVersion, requestRef],
    queryFn: () => api.getBiblePassage(requestRef, compareVersion),
    enabled: Boolean(version) && Boolean(compareVersion) && !searching,
    retry: 0,
  });
  const compareName = versions.find((v) => v.code === compareVersion)?.name ?? compareVersion;
  const primaryName = versions.find((v) => v.code === version)?.name ?? version;
  // `parallel` is two whole chapters in panes that scroll together; `compare`
  // (the default) is one row per verse. Either way the comparison must be on.
  const parallel = Boolean(compareVersion) && preferences.split_view === 'parallel';
  const compareFailure = compareError ? errorText(compareError) : null;

  // Position and chapter-complete both follow the chapter that was actually
  // shown, which is the requested ref when one came in from a link. The
  // displayed position is derived rather than copied into state, so a deep link
  // shows the right chapter on the very first paint instead of after an effect.
  const shownChapter = passage?.spans[0];
  const studyScope =
    shownChapter && !shownChapter.whole_book
      ? `${shownChapter.book_name} ${shownChapter.chapter_start}`
      : null;
  // A study Bible explains one translation; after switching translation the
  // saved one may not fit, and the server refuses it ("explains nkjv, not
  // kjv"). Only an edition installed for this translation is asked for.
  const edition =
    preferences.default_edition && editions.some((e) => e.code === preferences.default_edition && e.installed)
      ? preferences.default_edition
      : undefined;
  const { data: studyData, isFetching: studyLoading } = useQuery({
    queryKey: ['bible-study-index', studyScope, version, edition ?? '', preferences.cross_version_notes],
    queryFn: () =>
      api.getBibleStudyNotes(studyScope as string, version, {
        edition,
        crossVersion: preferences.cross_version_notes,
      }),
    enabled: Boolean(studyScope) && Boolean(version),
    retry: false,
    staleTime: 10 * 60 * 1000,
  });
  // Which verses of the chapter carry study material. Loaded once per chapter so
  // the reader can show it, then the notes themselves are fetched only on demand.
  // Commentary sits beside the text rather than behind a tap when the reader asks
  // for it, and only for a real chapter: a whole-book span has no verses to
  // attach a note to, so an empty column there would be noise.
  const notesAlongside = preferences.show_notes && Boolean(studyScope);
  const noteUnavailable =
    studyData && !studyData.notes.length ? (studyData.note ?? null) : null;
  const studiedVerses = useMemo(
    () =>
      new Set(
        (studyData?.notes ?? []).map(
          (n) => `${n.chapter}:${n.verse}`,
        ),
      ),
    [studyData],
  );
  const shownKey =
    shownChapter && !shownChapter.whole_book ? `${shownChapter.book} ${shownChapter.chapter_start}` : null;
  const trackedVerse = shownKey && tracked?.key === shownKey ? tracked.verse : 1;
  const displayPosition: BiblePosition = shownKey && shownChapter
    ? { book: shownChapter.book, chapter: shownChapter.chapter_start, verse: trackedVerse }
    : position;

  // Landing on a chapter puts the reader back where they were: a reference that
  // names a verse (a linked passage, a search hit, a cross-reference) lands on
  // that verse; otherwise the saved place in this chapter, or the top of it.
  // The request counter is part of the key: without it, asking for the same
  // reference again produces the same key and React never re-runs the effect,
  // so a second tap on a search hit did nothing.
  const restoreKey = shownChapter && !shownChapter.whole_book
    ? `${shownChapter.book} ${shownChapter.chapter_start} ${requestedRef ?? ''} @${requestedSeq} v${requestedVerse ?? ''}`
    : null;
  const restoredKey = useRef<string | null>(null);
  useEffect(() => {
    // Wait for the words themselves: the reader shows a loading skeleton while a
    // chapter is in flight, and a skeleton has no verses to measure or land on.
    if (!passage || !restoreKey || parallel || isFetching) return undefined;
    if (restoredKey.current === restoreKey) return undefined;
    const container = scrollParent(surfaceRef.current);
    if (!container) {
      restoredKey.current = restoreKey;
      return undefined;
    }
    const shown = shownChapter!;
    // A tap that names a verse is honored once, then the reader's own
    // scrolling is the truth: otherwise a tab switch would drag them back to
    // the link they arrived by instead of the verse they read on from. Each
    // openRef bump is a fresh arrival that names its verse again.
    const linkIsNew = Boolean(requestedRef && honoredSeqRef.current !== requestedSeq);
    const linked = linkIsNew ? verseIn(requestedRef!) : null;
    const resume = resumePositionRef.current;
    const sameChapter = Boolean(
      resume && resume.book === shown.book && resume.chapter === shown.chapter_start
    );
    // Priority: deep link verse > linked verse from ref > saved position > verse 1
    const verse = requestedVerse ?? linked ?? (sameChapter ? resume!.verse : 1);
    const fraction = (requestedVerse || linked) ? 0 : sameChapter ? (resume!.fraction ?? 0) : 0;
    if (linked !== null || requestedVerse) honoredSeqRef.current = requestedSeq;
    if (requestedVerse || linked !== null) {
      setHighlightedKey(`${shown.chapter_start}:${verse}`);
    }
    setTracked({ key: `${shown.book} ${shown.chapter_start}`, verse });
    resumePositionRef.current = { book: shown.book, chapter: shown.chapter_start, verse, fraction };
    lastSavedVerse.current = verse;
    // A frame for the chapter to lay out before its verses can be measured.
    const frame = requestAnimationFrame(() => {
      const boxes = measureVerses(container);
      if (!boxes.length) return;
      // The fraction was measured at the reading line (below the sticky passage
      // bar), so the content offset that reproduces it sits READER_TOP_INSET
      // above where the bar starts. jumpTo clamps at 0 for verse 1.
      const top = scrollTopFor(boxes, { chapter: shown.chapter_start, verse, fraction });
      if (top !== null) jumpTo(container, top - READER_TOP_INSET);
      restoredKey.current = restoreKey;
    });
    return () => cancelAnimationFrame(frame);
    // `resumePositionRef` is a ref: it is read inside, not a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [passage, restoreKey, requestedRef, requestedVerse, requestedSeq, parallel, isFetching]);

  // Saving now rather than after the settle delay: the scroll debounce writes
  // once the reader pauses, so flicking away (back to another Jarvis page, back
  // to another app) before that would drop the place. This is the same PUT
  // /state the debounce makes; it only fires when a fresher position is
  // pending. Fires before React's cleanup; never updates lastSavedVerse, the
  // debounce owns that.
  const flush = () => {
    const resume = resumePositionRef.current;
    if (!resume?.book || !resume.chapter || !resume.verse) return;
    if (resume.verse === lastSavedVerse.current) return;
    void api.putBibleState({
      book: resume.book,
      chapter: resume.chapter,
      verse: resume.verse,
      verse_fraction: resume.fraction ?? 0,
    });
  };

  // As the reader scrolls, the verse under the top edge becomes the place the
  // next open resumes from. Saved only after the scroll settles, so flicking
  // through a chapter is a stream of writes no more than it is of reads.
  useEffect(() => {
    if (!shownChapter || shownChapter.whole_book || parallel) return undefined;
    const container = scrollParent(surfaceRef.current);
    if (!container) return undefined;
    let timer = 0;
    let frame = 0;
    const key = `${shownChapter.book} ${shownChapter.chapter_start}`;
    const onScroll = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const anchor = anchorAt(measureVerses(container), container.scrollTop + READER_TOP_INSET);
        if (!anchor) return;
        // Update scroll progress for the progress line (verse-based)
        const totalVerses = passage?.verses.length ?? 1;
        const progress = Math.max(0, Math.min(1, (anchor.verse - 1) / Math.max(1, totalVerses - 1)));
        setScrollProgress(progress);
        resumePositionRef.current = { book: shownChapter.book, chapter: anchor.chapter, verse: anchor.verse, fraction: anchor.fraction };
        if (anchor.chapter !== shownChapter.chapter_start) return;
        if (anchor.verse === lastSavedVerse.current) return;
        setTracked((prev) => {
          if (prev?.key === key && prev.verse === anchor.verse) return prev;
          return { key, verse: anchor.verse };
        });
        window.clearTimeout(timer);
        timer = window.setTimeout(() => {
          if (anchor.verse === lastSavedVerse.current) return;
          lastSavedVerse.current = anchor.verse;
          void api.putBibleState({ book: shownChapter.book, chapter: anchor.chapter, verse: anchor.verse, verse_fraction: anchor.fraction });
        }, SCROLL_SETTLE_MS);
      });
    };
    container.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(frame);
      container.removeEventListener('scroll', onScroll);
      flush();
    };
    // `resumePositionRef` is a ref (written as the reader scrolls, never a
    // dependency), so scrolling does not re-subscribe the listener.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shownChapter, parallel, passage?.verses.length]);

  // Away from the reading: another Jarvis page unmounts this pane, and another
  // app hides the document. Either way the place must be written now, not
  // after the settle the reader may never give us.
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === 'hidden') flush();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!passage || !shownChapter || shownChapter.whole_book) return;
    // Only a chapter the reader stays on is recorded. Paging through eighteen
    // chapters in three seconds once sent four requests per chapter at once,
    // stalled the Bible service for twenty seconds, and logged every chapter
    // flicked past as read.
    const timer = window.setTimeout(() => {
      // The verse under the reader's eye, but only when it belongs to this
      // chapter: in parallel split view the scroll is not tracked, so a resume
      // left over from another chapter must not be written against this one.
      const resume = resumePositionRef.current;
      const inThisChapter =
        resume && resume.book === shownChapter.book && resume.chapter === shownChapter.chapter_start;
      void api.putBibleState({
        book: shownChapter.book,
        chapter: shownChapter.chapter_start,
        verse: inThisChapter ? resume!.verse : 1,
        verse_fraction: inThisChapter ? resume!.fraction ?? 0 : 0,
      });
      void api.recordBibleEvent(
        'chapter_complete',
        `${shownChapter.book_name} ${shownChapter.chapter_start}`
      );
      // The same chapter lands on the person's activity feed (parents-only), so
      // the digital profile sees what was actually read.
      void api
        .postActivity({
          feature: 'bible',
          item: `${shownChapter.book_name} ${shownChapter.chapter_start}`,
          event: 'read',
        })
        .catch(() => undefined);
    }, CHAPTER_DWELL_MS);
    return () => window.clearTimeout(timer);
    // `resumePositionRef` is a ref (read at fire time, not a dependency), and
    // the chapter -- not the verse -- is what this effect keys on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [passage, shownChapter?.book, shownChapter?.chapter_start]);

  const submit = () => {
    void trigger('light');
    const value = input.trim();
    if (!value) return;
    if (looksLikeReference(value)) {
      setSearchTerm(null);
      onRequestRef(value);
      return;
    }
    rememberSearch(value);
    setSearchTerm(value);
  };

  const applyPosition = (patch: Partial<BiblePosition>) => {
    const next = { ...displayPosition, ...patch };
    setSearchTerm(null);
    setPosition(next);
    setInput(chapterRef(next));
    onRequestRef(chapterRef(next));
  };

  /**
   * Next/Previous reads as "the next chapter", so it steps the chapter and only
   * rolls into the neighbouring book at the edges -- the same thing every printed
   * Bible does, and the same thing a thumb expects at the end of a short book.
   */
  const step = (delta: number) => {
    const index = books.findIndex((b) => b.osis === displayPosition.book);
    const current = books[index];
    const nextChapter = displayPosition.chapter + delta;
    if (current && nextChapter >= 1 && nextChapter <= current.chapters) {
      applyPosition({ chapter: nextChapter });
      return;
    }
    const target = books[index + delta];
    if (!target) return;
    applyPosition({
      book: target.osis,
      chapter: delta > 0 ? 1 : target.chapters,
    });
  };

  // Swiping the page turns it: left for the next chapter, right for the last.
  const swipe = useSwipe(() => step(1), () => step(-1));

  // The arrow keys turn the page on a keyboard, as they do on Bible.com,
  // unless the reader is typing or a panel is open.
  const stepRef = useRef(step);
  useEffect(() => {
    stepRef.current = step;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.closest('input, textarea, select, [contenteditable="true"], [role="dialog"]'))) return;
      if (event.key === 'ArrowRight') stepRef.current(1);
      else if (event.key === 'ArrowLeft') stepRef.current(-1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const toggleMark = async (kind: 'highlight' | 'bookmark', color: string) => {
    if (!activeVerse) return;
    const ref = activeVerse.reference;
    const existing = marksOnVerse(marks, activeVerse).find((m) => m.kind === kind);
    // A highlight in another colour is recoloured (the server keeps one mark
    // per verse and kind); the same colour again, or a bookmark, comes off.
    const recolour = kind === 'highlight' && existing && existing.color !== color;
    if (existing && existing.verse_end === existing.verse_start && !recolour) {
      await api.deleteBibleMark(existing.id);
    } else {
      await api.putBibleMark({ ref, kind, color, version_code: version });
    }
    await api.recordBibleEvent('verse_tapped', ref);
    await onMarksChanged();
    setActiveVerse(null);
  };

  return (
    <>
      {/* Solid toolbar: opaque background, hides on scroll down, shows on scroll up or tap */}
      <div
        className="sticky top-2 z-30 rounded-full bg-slate-950/95 backdrop-blur-sm border border-white/10 px-1.5 py-1 shadow-lg transition-all duration-200"
        style={
          isPhone && !toolbarVisible && !activeVerse
            ? { transform: 'translateY(-120%)', opacity: 0, pointerEvents: 'none' }
            : undefined
        }
        data-testid="bible-reader-header"
        data-hidden={(isPhone && !toolbarVisible && !activeVerse) || undefined}
      >
        <ReferenceBar
          books={books}
          versions={versions}
          editions={editions}
          position={displayPosition}
          preferences={preferences}
          input={input}
          onInput={setInput}
          onSubmit={submit}
          onPosition={applyPosition}
          onPreferences={onPreferences}
          onFocus={() => setFocusing(true)}
          listening={listening}
          onListen={() => setListening((on) => !on)}
          readingVersion={version}
          onRecentSearch={(term) => {
            rememberSearch(term);
            setInput(term);
            setSearchTerm(term);
          }}
        />
      </div>
      {passage?.reference && !searching ? (
        // Kept mounted while hidden, so closing the player never cuts off the voice.
        <div className={listening ? '' : 'hidden'} data-testid="bible-listen-panel">
          <BibleReadAloud
            reference={passage.reference}
            version={version}
            voice={preferences.read_aloud_voice}
            onVoiceChange={(read_aloud_voice) => onPreferences({ read_aloud_voice })}
            text={passage.verses.map((verse) => verse.text).join(' ')}
            onVersesChange={setSpeakingVerses}
          />
        </div>
      ) : null}

      {searching ? (
        <BibleSearchResults
          key={searchTerm ?? ''}
          term={searchTerm ?? ''}
          version={version}
          versions={versions}
          onOpen={(reference) => {
            setSearchTerm(null);
            setInput(reference);
            onOpenRef(reference);
          }}
          onClear={() => {
            setSearchTerm(null);
            setInput('');
          }}
        />
      ) : (
        <div className={notesAlongside ? 'lg:grid lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)] lg:gap-4 lg:items-start' : ''}>
          <section
            ref={surfaceRef}
            className="px-4 pb-8 pt-8 sm:px-6 sm:pt-10 md:px-12 lg:px-16 xl:px-20"
            style={pageStyle(preferences.page)}
            data-testid="bible-page-surface"
            data-page={toneOf(preferences.page)}
            {...swipe}
          >
            <header className="mb-6 text-center sm:mb-8 max-w-[65ch] mx-auto">
              <h2
                className={`text-[1.75rem] font-bold leading-tight text-[var(--page-ink)] sm:text-4xl ${preferences.theme === 'sans' ? 'font-sans' : 'font-serif'}`}
                data-testid="bible-chapter-heading"
              >
                {shownChapter ? `${shownChapter.book_name} ${shownChapter.chapter_start}` : 'Reading'}
              </h2>
              {passage?.version && (
                <p className="mt-1 text-sm text-[var(--page-muted)]">
                  {passage.version}
                  {passage.offline && (
                    <span data-testid="bible-offline-copy" title="The server could not be reached; this is the copy saved on this device.">
                      {' '}| Offline copy
                    </span>
                  )}
                </p>
              )}
            </header>
            {/* Progress line: thin bar showing scroll progress through the chapter */}
            <div
              className="mb-4 h-0.5 w-full max-w-[65ch] mx-auto bg-[var(--page-rule)] overflow-hidden"
              aria-hidden="true"
              data-testid="bible-progress-line"
            >
              <div
                className="h-full bg-amber-400/70 transition-all duration-300 ease-out"
                style={{ width: `${scrollProgress * 100}%` }}
              />
            </div>
            {compareFailure && !parallel && (
              <div
                className="mb-3 flex flex-wrap items-center gap-2 text-[12px] text-[var(--page-muted)]"
                data-testid="bible-compare-error"
              >
                <span>{compareName} could not be loaded alongside: {compareFailure}</span>
                <button
                  type="button"
                  onClick={() => void refetchCompare()}
                  className="min-h-11 px-3 rounded-xl border border-[var(--page-rule)] hover:bg-[var(--page-hover)]"
                >
                  Try again
                </button>
              </div>
            )}
            {parallel ? (
              <ParallelReader
                primaryVerses={passage?.verses ?? []}
                passageKey={`${version}|${requestRef}`}
                primaryName={primaryName}
                compareName={compareName}
                compareVerses={compareData?.verses ?? []}
                compareLoading={compareLoading}
                compareError={compareFailure}
                onCompareRetry={() => void refetchCompare()}
                fontScale={preferences.font_scale}
                lineHeight={preferences.line_height}
                theme={preferences.theme}
              >
                {(pane) => (
                  <ChapterReader
                    verses={passage?.verses ?? []}
                    marks={marks}
                    studiedVerses={studiedVerses}
                    speakingVerses={speakingVerses}
                    differingVerses={pane.differingVerses}
                    differingFrom={compareName}
                    fontScale={pane.fontScale}
                    lineHeight={preferences.line_height}
                    theme={preferences.theme}
                    loading={isFetching}
                    error={error instanceof Error ? error.message : null}
                    onVerseTap={(v) => { setHighlightedKey(null); setActiveVerse(v); }}
                    onRetry={() => void refetch()}
                    // Two panes line up verse by verse, so each keeps one verse to a line.
                    layout="verses"
                    selectedKey={activeVerse ? `${activeVerse.chapter}:${activeVerse.verse}` : highlightedKey}
                  />
                )}
              </ParallelReader>
            ) : (
              <ChapterReader
                verses={passage?.verses ?? []}
                marks={marks}
                studiedVerses={studiedVerses}
                compareVerses={compareData?.verses}
                compareName={compareName}
                speakingVerses={speakingVerses}
                fontScale={preferences.font_scale}
                lineHeight={preferences.line_height}
                theme={preferences.theme}
                loading={isFetching}
                error={error instanceof Error ? error.message : null}
                onVerseTap={(v) => { setHighlightedKey(null); setActiveVerse(v); }}
                onRetry={() => void refetch()}
                layout={preferences.layout ?? 'flow'}
                selectedKey={activeVerse ? `${activeVerse.chapter}:${activeVerse.verse}` : highlightedKey}
              />
            )}
            {/* Chapter navigation: swipe anywhere, or tap the buttons at the bottom. */}
            <nav
              aria-label="Chapters"
              className="mt-10 flex justify-between gap-3 max-w-[65ch] mx-auto"
            >
              <button
                type="button"
                onClick={() => step(-1)}
                aria-label="Previous chapter"
                data-testid="bible-prev-chapter"
                className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--page-rule)] px-4 text-sm text-[var(--page-ink)] hover:bg-[var(--page-hover)] md:h-12 md:w-12 md:justify-center md:px-0 bg-[var(--page-paper)]"
              >
                <ChevronLeft size={20} aria-hidden />
                <span className="md:hidden">Previous</span>
              </button>
              <button
                type="button"
                onClick={() => step(1)}
                aria-label="Next chapter"
                data-testid="bible-next-chapter"
                className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--page-rule)] px-4 text-sm text-[var(--page-ink)] hover:bg-[var(--page-hover)] md:h-12 md:w-12 md:justify-center md:px-0 bg-[var(--page-paper)]"
              >
                <span className="md:hidden">Next</span>
                <ChevronRight size={20} aria-hidden />
              </button>
            </nav>
          </section>
          {notesAlongside && (
            <div className="mt-4 lg:mt-0">
              <ChapterNotes
                notes={studyData?.notes ?? []}
                editionName={studyData?.edition_name}
                availableKinds={studyData?.available_kinds}
                unavailable={noteUnavailable}
                loading={studyLoading}
                onOpenVerse={onRequestRef}
                onClose={() => onPreferences({ show_notes: false })}
              />
            </div>
          )}
        </div>
      )}



      {focusing && (
        <FocusReader
          reference={displayPosition ? `${shownChapter?.book_name ?? displayPosition.book} ${displayPosition.chapter}` : 'Reading'}
          verses={passage?.verses ?? []}
          marks={marks}
          fontScale={preferences.font_scale}
          lineHeight={preferences.line_height}
          theme={preferences.theme}
          page={preferences.page}
          loading={isFetching}
          onPrev={() => step(-1)}
          onNext={() => step(1)}
          onClose={() => setFocusing(false)}
          onVerseTap={(v) => { setHighlightedKey(null); setActiveVerse(v); }}
          autoScrollPaused={Boolean(activeVerse)}
        />
      )}

      {/* Two linked panes scroll themselves; focus mode has its own control. */}
      {passage && !searching && !parallel && !focusing ? (
        <>
          {/* Room under the last verse, so the floating control never covers it. */}
          <div aria-hidden className="h-14" />
          <AutoScrollControl
            target={() => scrollParent(surfaceRef.current)}
            paused={Boolean(activeVerse)}
            testId="bible-auto-scroll"
          />
        </>
      ) : null}

      {activeVerse && (
        <VerseActionSheet
          verse={activeVerse}
          marks={marksOnVerse(marks, activeVerse)}
          version={version}
          page={preferences.page}
          edition={edition ?? ''}
          crossVersion={preferences.cross_version_notes}
          onEditionChange={(code) => onPreferences({ default_edition: code })}
          onCrossVersionChange={(on) => onPreferences({ cross_version_notes: on })}
          onClose={() => setActiveVerse(null)}
          onToggleMark={(kind, color) => void toggleMark(kind, color)}
          onNoteSaved={() => {
            void trigger('success');
            // The sheet stored both the note and the pointer to it; the reader
            // only needs the marks refreshed so the verse shows the glyph.
            void onMarksChanged();
          }}
          onOpenRef={onOpenRef}
          onShared={(target) => {
            void trigger('success');
            void api.recordBibleEvent('share_tap', activeVerse.reference, target === 'system' ? 1 : 0);
          }}
          onListen={() => {
            setListening(true);
            // The BibleReadAloud component will start from the beginning of the chapter
            // but we could scroll to the verse first if needed
          }}
        />
      )}
    </>
  );
}

/**
 * The reader. Everything else in Bible study hangs off this screen.
 *
 * Opening the app lands on whatever the reader last had open, and every chapter
 * change is written back to the server so the next device picks up where this
 * one stopped. The passage query is keyed on the requested text rather than a
 * parsed result, so a reference the server cannot parse shows that error
 * instead of silently falling back to the previous chapter.
 */
/** How long a chapter stays on screen before it counts as read (and is saved as the place to resume). */
const CHAPTER_DWELL_MS = 3000;

export default function Bible() {
  const { trigger } = useHaptics();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const [tab, setTab] = useState<Tab>(() => {
    const asked = searchParams.get('tab');
    if (asked === 'devotional') return 'today';
    return TAB_IDS.includes(asked as Tab) ? (asked as Tab) : 'read';
  });
  // A counter for every explicit request to open a reference. Scroll tracking
  // and chapter turns reach the pane through requestRef without bumping this,
  // so the reader's own scrolling is never overruled by a remount. Requests
  // made by tapping something (a search hit, a cross-reference, the Go button)
  // come through openRef, and the bump is what lets tapping the same link
  // twice land on its verse each time instead of the first tap's scrolled place.
  const [requestedSeq, setRequestedSeq] = useState(0);
  const [requestedRef, setRequestedRef] = useState<string | null>(null);
  // Verse parameter from deep links (e.g., ?verse=16) for scrolling to a specific verse
  const [requestedVerse, setRequestedVerse] = useState<number | null>(() => {
    const verse = searchParams.get('verse');
    return verse ? Number(verse) : null;
  });

  // Parse deep link path on mount: /bible/{book}/{chapter}?verse={v}#v{v}
  useEffect(() => {
    // Defer state updates to avoid ESLint warning about sync setState in effect
    setTimeout(() => {
      if (!requestedRef) {
        const pathParts = location.pathname.split('/').filter(Boolean);
        if (pathParts[0] === 'bible' && pathParts[1] && pathParts[2]) {
          setRequestedRef(`${pathParts[1]} ${pathParts[2]}`);
        } else {
          setRequestedRef(searchParams.get('ref'));
        }
      }
      const verse = searchParams.get('verse');
      if (verse && !requestedVerse) {
        setRequestedVerse(Number(verse));
      }
    }, 0);
  }, [location.pathname, searchParams, requestedRef, requestedVerse]);

const { user } = useAuth();
  // A link into a study book: ?tab=studies&book=7&section=s-lesson-3 (or
  // &ordinal=3), with an optional paragraph as #p-1a2b3c4d or &anchor=.
  const studyOpenRequest = useMemo<StudyOpenRequest | null>(() => {
    const bookId = Number(searchParams.get('book'));
    if (!bookId) return null;
    const ordinal = Number(searchParams.get('ordinal'));
    const hash = typeof window !== 'undefined' ? window.location.hash.replace(/^#/, '') : '';
    return {
      bookId,
      section: searchParams.get('section') || undefined,
      ordinal: ordinal > 0 ? ordinal : undefined,
      anchor: searchParams.get('anchor') || hash || undefined,
    };
  }, [searchParams]);
  // Where Read was last left: the verse under the reader's eye, kept across tab
  const resumePosition = useRef<BiblePosition | null>(null);
  // The identity (the openRef counter) of the requested reference whose named
  // verse has already been honored, so a return to Read resumes where the
  // reader scrolled instead of re-jumping to the link. Numbered requests, so
  // tapping the same reference again counts as a new arrival.
  const honoredSeq = useRef<number | null>(null);

  const {
    data: stateData,
    isLoading: stateLoading,
    error: stateError,
    refetch: refetchState,
  } = useQuery({
    queryKey: ['bible-state'],
    queryFn: () => api.getBibleState(),
  });
  const {
    data: versionData,
    error: versionError,
    refetch: refetchVersions,
  } = useQuery({ queryKey: ['bible-versions'], queryFn: () => api.getBibleVersions() });
  // Without the translation list or the saved place nothing can open, so a
  // failure to fetch either is said (with a retry) rather than left as a
  // skeleton that never resolves.
  const loadError = (!versionData && versionError) || (!stateData && stateError) || null;
  const { data: markData } = useQuery({ queryKey: ['bible-marks'], queryFn: () => api.getBibleMarks() });

  const versions = useMemo(() => versionData?.versions ?? [], [versionData]);
  const marks = useMemo(() => markData?.marks ?? [], [markData]);

  // Saved preferences are the base and a local change is an overlay, never a
  // replacement: spreading a local copy wholesale would blank every setting the
  // reader had already saved the moment they changed one of them.
  const [preferencePatch, setPreferencePatch] = useState<Partial<BiblePreferences>>({});
  const effectivePreferences = {
    ...DEFAULT_PREFERENCES,
    ...(stateData?.preferences ?? {}),
    ...preferencePatch,
  };

  // The picker shows every translation we know about so a missing one is a
  // visible task rather than a mystery, but only installed ones can be read.
  const installedCodes = useMemo(
    () => new Set(versions.filter((v) => v.installed).map((v) => v.code)),
    [versions]
  );
  const savedVersion = effectivePreferences.default_version;
  const noVersionsMessage =
    versionData?.message ||
    'No Bible text is installed on this server, so there is nothing to read yet. An administrator needs to load a translation in Admin > Bible.';
  const version =
    savedVersion && installedCodes.has(savedVersion)
      ? savedVersion
      : (versions.find((v) => v.installed)?.code ?? '');
  const unavailableVersion = useMemo(
    () => versions.find((v) => v.code === savedVersion && !v.installed),
    [versions, savedVersion]
  );
  const { data: editionData } = useQuery({
    queryKey: ['bible-editions', version],
    queryFn: () => api.getBibleEditions(version || undefined),
    enabled: Boolean(version),
    retry: false,
  });
  const editions = useMemo(() => editionData?.editions ?? [], [editionData]);
  const { data: bookData } = useQuery({
    queryKey: ['bible-books', version],
    queryFn: () => api.getBibleBooks(version),
    enabled: Boolean(version),
  });

  useEffect(() => {
    void api.recordBibleEvent('app_open');
  }, []);

  const openRef = useCallback(
    (ref: string, verse?: number) => {
      void trigger('light');
      const params: Record<string, string> = { ref };
      if (verse !== undefined && verse > 0) {
        params.verse = String(verse);
        setRequestedVerse(verse);
      } else {
        setRequestedVerse(null);
      }
      setSearchParams(params);
      setRequestedRef(ref);
      setRequestedSeq((seq) => seq + 1);
      setTab('read');
    },
    [setSearchParams, trigger]
  );

  // Turning the page keeps the address in step (replacing, not pushing, so Back
  // still leaves the Bible rather than walking back through every chapter).
  const requestRef = useCallback(
    (ref: string, verse?: number) => {
      const params: Record<string, string> = { ref };
      if (verse !== undefined && verse > 0) {
        params.verse = String(verse);
        setRequestedVerse(verse);
      } else {
        setRequestedVerse(null);
      }
      setSearchParams(params, { replace: true });
      setRequestedRef(ref);
    },
    [setSearchParams]
  );

  const applyPreferences = (patch: Partial<BiblePreferences>) => {
    setPreferencePatch((current) => ({ ...current, ...patch }));
    void api.putBibleState(patch);
  };

  const refreshMarks = () => queryClient.invalidateQueries({ queryKey: ['bible-marks'] });

  // Seeded once from the server's saved place; after that the pane owns it, so a
  // background refetch of the state never yanks the reader back to an older verse.
  useEffect(() => {
    if (resumePosition.current === null && stateData?.position) {
      resumePosition.current = stateData.position;
    }
  }, [stateData]);

  return (
    <div className="mx-auto max-w-4xl space-y-4 px-1 pb-28 sm:space-y-5 sm:px-0" data-testid="bible-page">
      {/* A slim section bar in the Bible App's manner: the reader is the page,
          and the sections sit above it as tabs rather than a header card. All
          six stay in view with their whole name on every screen: never a
          sideways scroll, never a "more" menu. The header is a size container
          so the pill row is chosen by the room the page actually has (in rem,
          so a large system font counts), not by the window alone: a desktop
          sidebar with a large font leaves too little room for pills. */}
      <div className="@container">
      <header className="flex min-w-0 flex-col gap-2 lg:@2xl:flex-row lg:@2xl:items-center lg:@2xl:gap-4">
        <h1 className="shrink-0 text-lg font-bold text-slate-100 sm:text-xl">
          Bible
          <span className="sr-only">
            {version ? ` (${version.toUpperCase()})` : ' (no translation loaded yet)'}
          </span>
        </h1>
        {/* Six columns with the icon over the label on a phone or tablet, a
            row of pills on a wide screen. A column is never narrower than its
            label (minmax(max-content, 1fr)): the short names (Read, Play) give
            up width to the long ones (Memorize, Progress), so on a 320 px phone
            every name is whole instead of cut to "Memo...". */}
        <nav
          className="grid min-w-0 grid-cols-[repeat(6,minmax(max-content,1fr))] gap-0 min-[400px]:gap-1 lg:@2xl:flex lg:@2xl:flex-1"
          role="group"
          aria-label="Bible sections"
        >
          {TABS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              aria-pressed={tab === id}
              onClick={() => {
                void trigger('light');
                setTab(id);
              }}
              data-testid={`bible-tab-${id}`}
              className={`flex min-h-12 flex-col items-center justify-center gap-0.5 rounded-2xl px-0 min-[400px]:px-1 text-[12px] leading-tight transition-colors lg:@2xl:min-h-11 lg:@2xl:flex-row lg:@2xl:gap-1.5 lg:@2xl:rounded-full lg:@2xl:px-3.5 lg:@2xl:text-sm ${
                tab === id
                  ? 'bg-gradient-to-br from-purple-500 to-indigo-600 text-white font-semibold shadow'
                  : 'text-slate-300 hover:bg-white/10 hover:text-white'
              }`}
            >
              <Icon size={16} aria-hidden className="hidden shrink-0 min-[400px]:block" />
              <span className="whitespace-nowrap">{label}</span>
            </button>
          ))}
        </nav>
      </header>
      </div>

      {tab === 'read' && (
        loadError ? (
          <div className="glass-panel rounded-2xl p-4 space-y-3" data-testid="bible-load-error">
            <p className="text-sm text-amber-300/90 leading-relaxed">
              The Bible could not be opened: {errorText(loadError)}
            </p>
            <button
              type="button"
              onClick={() => {
                void refetchVersions();
                void refetchState();
              }}
              className="glass-button px-4 py-2.5 text-sm min-h-11"
            >
              Try again
            </button>
          </div>
        ) : versions.length === 0 && !versionData ? (
          <div className="glass-panel rounded-2xl p-4 space-y-2">
            <div className="skeleton h-4 w-1/3 rounded" />
            <div className="skeleton h-4 w-full rounded" />
          </div>
        ) : installedCodes.size === 0 ? (
          <p className="glass-panel rounded-2xl p-4 text-sm text-amber-300/90 leading-relaxed" data-testid="bible-no-versions">
            {noVersionsMessage}
          </p>
        ) : stateLoading || !stateData ? (
          <div className="glass-panel rounded-2xl p-4 space-y-2">
            <div className="skeleton h-4 w-1/3 rounded" />
            <div className="skeleton h-4 w-full rounded" />
          </div>
        ) : (
          <div className="space-y-3">
            {unavailableVersion && (
              <div
                className="glass-panel rounded-2xl p-4 space-y-1"
                data-testid="bible-saved-version-missing"
              >
                <p className="text-sm text-amber-300/90 leading-relaxed">
                  Your saved translation, {unavailableVersion.name}, is not on this server,
                  so you are reading {versions.find((v) => v.installed)?.name} instead.
                </p>
                <p className="text-xs text-slate-400 leading-relaxed">
                  {unavailableVersion.note}
                </p>
              </div>
            )}
            <BibleReaderPane
              key={stateData.username}
              state={stateData}
              resumePositionRef={resumePosition}
              requestedSeq={requestedSeq}
              honoredSeqRef={honoredSeq}
              requestedRef={requestedRef}
              requestedVerse={requestedVerse}
              onOpenRef={openRef}
              onRequestRef={requestRef}
              marks={marks}
              onMarksChanged={refreshMarks}
              preferences={effectivePreferences}
              onPreferences={applyPreferences}
              versions={versions}
              editions={editions}
              version={version}
              books={bookData?.books ?? []}
            />
          </div>
        )
      )}

      {tab === 'today' && (
        <div className="space-y-6">
          <BibleToday
            onOpenRef={openRef}
            page={effectivePreferences.page}
            reminderTime={effectivePreferences.reminder_time ?? ''}
            onReminderTime={(reminder_time) => applyPreferences({ reminder_time })}
            devotionalWork={effectivePreferences.devotional_work ?? ''}
            onDevotionalWork={(devotional_work) => applyPreferences({ devotional_work })}
          />
          <ImportedDevotionals
            preferences={{
              page: effectivePreferences.page,
              font_scale: effectivePreferences.font_scale,
              line_height: effectivePreferences.line_height,
              theme: effectivePreferences.theme,
            }}
            onPreferences={applyPreferences}
          />
        </div>
      )}

      {tab === 'play' && <BibleGames page={effectivePreferences.page} />}

      {tab === 'memorize' && <BibleMemorize page={effectivePreferences.page} />}

      {tab === 'studies' && (
        <div className="space-y-6">
          <BibleStudySessions
            reference={
              requestedRef
              ?? stateData?.position?.reference
              ?? (stateData?.position ? chapterRef(stateData.position) : '')
            }
            version={version}
            onOpenRef={openRef}
          />
          <BibleStudyBooks
            preferences={{
              page: effectivePreferences.page,
              font_scale: effectivePreferences.font_scale,
              line_height: effectivePreferences.line_height,
              theme: effectivePreferences.theme,
              read_aloud_voice: effectivePreferences.read_aloud_voice,
            }}
            onPreferences={applyPreferences}
            openRequest={studyOpenRequest}
            onOpenRef={openRef}
            canReformat={Boolean(user?.is_admin)}
          />
        </div>
      )}

      {tab === 'progress' && (
        <BibleProgress
          marks={marks}
          onDeleteMark={async (id) => {
            await api.deleteBibleMark(id);
            await refreshMarks();
          }}
          onOpenRef={openRef}
          onOpenPlans={() => setTab('today')}
        />
      )}
    </div>
  );
}