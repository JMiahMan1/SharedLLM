import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, ChevronRight, Loader2 } from 'lucide-react';

import { api } from '../../services/api';
import type { BibleImportedBook, BiblePreferences } from '../../types/api';
import { errorText } from '../../lib/errorText';
import ImportedBookReader from './ImportedBookReader';

type ReadingPreferences = Pick<BiblePreferences, 'page' | 'font_scale' | 'line_height' | 'theme'> &
  Partial<Pick<BiblePreferences, 'read_aloud_voice'>>;

/**
 * A request to open a book at a place: from a link such as
 * `/bible?tab=studies&book=7&section=s-lesson-3#p-1a2b3c4d`, or a reminder.
 * `section` is the stable section id; `ordinal` the section number; `anchor` a block id.
 */
export interface StudyOpenRequest {
  bookId: number;
  section?: string;
  ordinal?: number;
  anchor?: string;
}

const DEFAULT_READING: ReadingPreferences = {
  page: 'dark',
  font_scale: 1,
  line_height: 1.6,
  theme: 'serif',
};

interface BibleStudyBooksProps {
  /** Shared with the Scripture reader so both surfaces feel like one app. */
  preferences?: ReadingPreferences;
  onPreferences?: (patch: Partial<BiblePreferences>) => void;
  /** Open a book straight away at a section or paragraph. */
  openRequest?: StudyOpenRequest | null;
  /** A scripture reference tapped in a book opens the Bible reader there. */
  onOpenRef?: (ref: string) => void;
  /** Admins see "Reformat this book" in a book's page actions. */
  canReformat?: boolean;
}

/**
 * Imported study books: a shelf, then a reading surface.
 *
 * The shelf opens a book into a page-at-a-time reader rather than printing
 * every extracted page as a chip. The reader keeps the Bible reader's paper,
 * type and size settings, remembers where the reader stopped, and can hand a
 * page to Jarvis, Notes or a family chat.
 */
export default function BibleStudyBooks({
  preferences = DEFAULT_READING,
  onPreferences = () => {},
  openRequest = null,
  onOpenRef,
  canReformat = false,
}: BibleStudyBooksProps) {
  const [picked, setPicked] = useState<BibleImportedBook | null>(null);
  // The link that was last closed, so closing a linked book returns to the shelf.
  const [closedRequest, setClosedRequest] = useState<StudyOpenRequest | null>(null);

  const books = useQuery({
    queryKey: ['bible-imported-books', 'study'],
    queryFn: () => api.getBibleImportedBooks('study'),
    retry: false,
  });

  // Show every imported study book that has readable sections. Hiding books
  // without author metadata made a perfectly good PDF look as if the import
  // had failed; the author is optional, the book is not. Admin > Bible still
  // owns deletion, so a bad import is removed there rather than silently
  // disappearing from the shelf.
  const studyBooks = (books.data?.books ?? []).filter((item) => item.chapter_count > 0);

  // A link names the book by id; it opens once the shelf has it.
  const linked =
    openRequest && openRequest !== closedRequest
      ? (books.data?.books ?? []).find((item) => item.id === openRequest.bookId) ?? null
      : null;
  const book = picked ?? linked;
  const place = !picked && linked ? openRequest : null;
  const setBook = (next: BibleImportedBook | null) => {
    if (!next && openRequest) setClosedRequest(openRequest);
    setPicked(next);
  };

  const detail = useQuery({
    queryKey: ['bible-imported-book', book?.id],
    queryFn: () => api.getBibleImportedBook(book!.id),
    enabled: Boolean(book),
    retry: false,
  });

  if (book) {
    if (detail.data) {
      return (
        <ImportedBookReader
          book={detail.data.book ?? book}
          chapters={detail.data.chapters}
          aliases={detail.data.aliases}
          startOrdinal={place?.bookId === book.id ? place.ordinal : undefined}
          startSection={place?.bookId === book.id ? place.section : undefined}
          startAnchor={place?.bookId === book.id ? place.anchor : undefined}
          preferences={preferences}
          onPreferences={onPreferences}
          onOpenRef={onOpenRef}
          canReformat={canReformat}
          onClose={() => setBook(null)}
        />
      );
    }
    return (
      <section className="space-y-3" data-testid="bible-study-book-reader">
        <button
          type="button"
          onClick={() => setBook(null)}
          className="min-h-9 text-xs text-slate-400"
        >
          &lt;- All study books
        </button>
        {detail.isLoading ? (
          <p className="flex items-center gap-2 text-xs text-slate-500">
            <Loader2 size={13} className="animate-spin" /> Opening {book.title}...
          </p>
        ) : (
          <p className="text-xs text-rose-300">
            {errorText(detail.error, 'That book could not be opened.')}
          </p>
        )}
      </section>
    );
  }

  return (
    <section className="space-y-3" data-testid="bible-study-books">
      <h2 className="flex items-center gap-2 text-base font-bold text-white">
        <BookOpen size={18} className="text-amber-300" />
        Study books
      </h2>
      {books.isLoading ? (
        <p className="text-sm text-slate-500">Loading...</p>
      ) : studyBooks.length === 0 ? (
        <div className="glass-panel rounded-2xl p-6 border border-white/10 text-center">
          <BookOpen size={32} className="mx-auto text-slate-500" aria-hidden />
          <p className="mt-3 text-sm text-slate-300">No study books yet. Import one in Admin &gt; Bible.</p>
          <p className="mt-1 text-xs text-slate-500">Each book keeps its place, so you can pick up where you left off.</p>
        </div>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="bible-study-books-shelf">
          {studyBooks.map((item) => {
            // Each book keeps its own cover colour. The site theme repaints named colours, so plain values.
            const hue = (item.id * 47) % 360;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => setBook(item)}
                  className="group flex h-full w-full items-stretch gap-4 rounded-2xl border border-white/10 bg-white/[0.03] p-3 text-left transition-colors hover:border-white/20 hover:bg-white/[0.06]"
                >
                  <span
                    aria-hidden
                    className="flex aspect-[2/3] w-20 shrink-0 flex-col justify-between rounded-r-lg rounded-l-sm border-l-4 border-black/30 p-2 shadow-lg"
                    style={{ background: `linear-gradient(150deg, hsl(${hue} 45% 42%), hsl(${(hue + 25) % 360} 50% 20%))` }}
                  >
                    <span className="line-clamp-4 font-serif text-[11px] font-semibold leading-tight text-white">{item.title}</span>
                    <BookOpen size={14} className="text-white/70" />
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col py-1">
                    <span className="line-clamp-2 text-base font-semibold text-white">{item.title}</span>
                    {item.author?.trim() && <span className="mt-0.5 line-clamp-1 text-sm text-slate-400">{item.author.trim()}</span>}
                    <span className="mt-auto flex items-center justify-between gap-2 pt-3 text-sm">
                      <span className="text-slate-400">{item.chapter_count} section{item.chapter_count === 1 ? '' : 's'}</span>
                      <span className="flex items-center gap-1 font-medium text-amber-200">Open <ChevronRight size={15} aria-hidden /></span>
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}