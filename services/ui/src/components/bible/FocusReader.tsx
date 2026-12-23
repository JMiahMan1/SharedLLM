import { useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Minimize2 } from 'lucide-react';
import type { BibleMark, BibleVerse } from '../../types/api';
import { ambienceFor } from './focusAmbience';
import { MARK_WASH, pageStyle, toneOf } from './readingPage';
import { highlightOn } from './verseMarks';
import { useSwipe } from '../../lib/useSwipe';
import AutoScrollControl from '../reading/AutoScrollControl';

/**
 * A chapter read as a page rather than a screen.
 *
 * Everything the reader does not need while reading is gone: the toolbar, the
 * tabs, the chips. What is left is the text, at a comfortable measure and a
 * larger size, on the reader's own opaque page. A dark page takes a faint wash
 * that shifts with the hour, painted over solid paper so nothing behind the
 * overlay ever shows through the text.
 *
 * Tapping the text hides the little chrome that remains, because a reader who
 * wants no controls at all should be able to get there without leaving. The
 * controls come back the same way.
 *
 * The chapter is still the chapter: the same verses, the same marks, and the
 * same previous/next the reader already had. Focus mode is a way of looking at
 * the text, not a second copy of it, so nothing here can drift from the reader.
 */

export interface FocusReaderProps {
  reference: string;
  verses: BibleVerse[];
  marks: BibleMark[];
  fontScale: number;
  lineHeight: number;
  theme: 'serif' | 'sans';
  /** The page tone: dark, sepia or light. */
  page?: string;
  loading?: boolean;
  onPrev: () => void;
  onNext: () => void;
  onClose: () => void;
  /** Open the verse's actions (highlight, note, share, ask), as in the reader. */
  onVerseTap?: (verse: BibleVerse) => void;
  /** Hold auto scroll, e.g. while a verse's actions are open over the page. */
  autoScrollPaused?: boolean;
}


export default function FocusReader({
  reference,
  verses,
  marks,
  fontScale,
  lineHeight,
  theme,
  page,
  loading = false,
  onPrev,
  onNext,
  onClose,
  onVerseTap,
  autoScrollPaused = false,
}: FocusReaderProps) {
  const [chrome, setChrome] = useState(true);
  const rootRef = useRef<HTMLDivElement>(null);
  const tone = toneOf(page);
  const swipe = useSwipe(onNext, onPrev);

  return (
    <div
      ref={rootRef}
      className={`fixed inset-0 z-40 overflow-y-auto ${
        tone === 'dark' ? `bg-gradient-to-b ${ambienceFor(new Date().getHours())}` : ''
      }`}
      style={pageStyle(tone)}
      data-testid="bible-focus"
    >
      <div
        className={`sticky top-0 z-10 transition-opacity ${
          chrome ? 'opacity-100' : 'opacity-0 pointer-events-none'
        }`}
      >
        <div className="flex items-center justify-between gap-2 px-3 py-2 pt-[max(0.5rem,var(--safe-top))] border-b border-[var(--page-rule)] bg-[var(--page-paper)]">
          <button
            type="button"
            onClick={onPrev}
            aria-label="Previous chapter"
            className="min-h-11 min-w-11 flex items-center justify-center rounded-xl text-[var(--page-muted)]"
            data-testid="bible-focus-prev"
          >
            <ChevronLeft size={18} />
          </button>
          <p className="truncate text-sm text-[var(--page-ink)]" data-testid="bible-focus-reference">
            {reference}
          </p>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={onNext}
              aria-label="Next chapter"
              className="min-h-11 min-w-11 flex items-center justify-center rounded-xl text-[var(--page-muted)]"
              data-testid="bible-focus-next"
            >
              <ChevronRight size={18} />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Leave focus mode"
              className="min-h-11 min-w-11 flex items-center justify-center rounded-xl text-[var(--page-muted)]"
              data-testid="bible-focus-close"
            >
              <Minimize2 size={18} />
            </button>
          </div>
        </div>
      </div>

      {/* A tap on a verse opens its actions; a tap anywhere else on the page
          shows or hides the controls, the way e-readers do. */}
      <div
        onClick={(e) => {
          if (!(e.target as HTMLElement).closest('[data-verse]')) setChrome((current) => !current);
        }}
        {...swipe}
        data-testid="bible-focus-text"
        className="block w-full max-w-2xl mx-auto px-5 pb-clear-bottom-bar pt-6 text-left min-h-[80vh]"
      >
        {loading && verses.length === 0 && (
          <p className="py-10 text-center text-sm text-[var(--page-muted)]" data-testid="bible-focus-loading">
            Opening the chapter...
          </p>
        )}
        {verses.map((verse) => {
          const mark = highlightOn(marks, verse);
          return (
            <button
              type="button"
              key={`${verse.osis}-${verse.chapter}-${verse.verse}`}
              onClick={() => onVerseTap?.(verse)}
              aria-label={`${verse.reference}. ${verse.text}`}
              className="block w-full text-left rounded-md px-1 py-0.5 hover:bg-[var(--page-hover)] active:bg-[var(--page-hover)]"
              style={mark ? { backgroundColor: MARK_WASH[mark.color] ?? MARK_WASH.yellow } : undefined}
              data-mark={mark ? mark.color : undefined}
              data-verse
              data-testid={`bible-focus-verse-${verse.chapter}-${verse.verse}`}
            >
              <sup
                className="mr-1 font-sans text-[0.5em] font-semibold text-[var(--page-number)] select-none"
                aria-hidden="true"
              >
                {verse.verse}
              </sup>
              <span
                className={`text-[var(--page-ink)] ${theme === 'serif' ? 'font-serif' : 'font-sans'}`}
                style={{ fontSize: `${1.3 * fontScale}rem`, lineHeight: lineHeight + 0.25 }}
              >
                {verse.text}
              </span>
            </button>
          );
        })}
        {/* Room under the last verse, so the floating control never covers it. */}
        <div aria-hidden className="h-14" />
      </div>
      {/* Auto-scroll as a compact icon in the content area, clear of the text via the bottom spacer. */}
      <AutoScrollControl
        target={() => rootRef.current}
        paused={autoScrollPaused}
        placement="compact"
        testId="bible-focus-auto-scroll"
      />
    </div>
  );
}
