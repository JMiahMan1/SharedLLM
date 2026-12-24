import { useEffect, useState } from 'react';
import { BookOpen, Loader2, Plus, Search, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import type {
  BelovedStudySources,
  BelovedStudySourcesUpdate,
  CalibreBook,
} from '../../../lib/beloved/studies';
import { errorText } from '../privateChatModel';

const FILTERS = ['Marriage', 'Love', 'Family'];

/**
 * The couple's study picker in Our details.
 *
 * Both spouses choose from the same household library, and the server keeps
 * only the books' names and ids so either phone can name the study. The book
 * text itself is read from Calibre when a study is made, never stored here.
 */
export function BelovedStudyBooks({ token }: { token: string }) {
  const [sources, setSources] = useState<BelovedStudySources | null>(null);
  const [books, setBooks] = useState<CalibreBook[]>([]);
  const [reason, setReason] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    void Promise.allSettled([
      api.getBelovedStudySources(token),
      api.getBelovedCalibreBooks(token),
    ]).then(([sourcesResult, booksResult]) => {
      if (!live) return;
      if (sourcesResult.status === 'fulfilled') setSources(sourcesResult.value);
      else setError('Could not load your study settings.');
      if (booksResult.status === 'fulfilled') {
        setBooks(booksResult.value.books);
        setReason(booksResult.value.available ? null : booksResult.value.reason ?? 'Calibre is not available right now.');
      } else {
        setReason('Calibre is not available right now.');
      }
      setLoading(false);
    });
    return () => {
      live = false;
    };
  }, [token]);

  const search = async (value: string) => {
    const q = value.trim();
    setSearching(true);
    setError(null);
    try {
      const found = await api.getBelovedCalibreBooks(token, q || undefined);
      setBooks(found.books);
      setReason(found.available ? null : found.reason ?? 'Calibre is not available right now.');
    } catch (problem) {
      setReason(null);
      setError(errorText(problem, 'Could not search your Calibre library'));
    } finally {
      setSearching(false);
    }
  };

  const change = async (next: BelovedStudySourcesUpdate) => {
    if (!sources) return;
    const before = sources;
    setSources({ ...sources, ...next });
    setSaving(true);
    try {
      setSources(await api.updateBelovedStudySources(token, next));
    } catch (problem) {
      setSources(before);
      toast.error(errorText(problem, 'Could not save your study books'));
    } finally {
      setSaving(false);
    }
  };

  const selected = new Set((sources?.books ?? []).map((book) => book.id));
  const canAdd = (book: CalibreBook) => !selected.has(book.id) && (sources?.books.length ?? 0) < 20;

  const add = (book: CalibreBook) => {
    if (!sources || !canAdd(book)) return;
    void change({
      books: [...sources.books, { id: book.id, title: book.title, authors: book.authors }],
    });
  };

  const remove = (id: number) => {
    if (!sources) return;
    void change({ books: sources.books.filter((book) => book.id !== id) });
  };

  return (
    <section className="space-y-2 rounded-xl border border-white/10 p-3" data-testid="beloved-study-books">
      <h4 className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
        <BookOpen size={13} aria-hidden /> Bible study books (Calibre)
      </h4>
      {loading ? (
        <p className="flex items-center gap-2 text-sm text-slate-400" data-testid="beloved-study-books-loading">
          <Loader2 size={14} className="animate-spin" aria-hidden /> Looking at your library...
        </p>
      ) : error && !sources ? (
        <p className="text-sm text-[var(--site-accent-text)]" data-testid="beloved-study-books-error">{error}</p>
      ) : sources ? (
        <>
          <label className="flex min-h-11 items-start gap-3 text-sm text-slate-200">
            <input
              type="checkbox"
              checked={sources.enabled}
              disabled={saving}
              onChange={(event) => void change({ enabled: event.target.checked })}
              className="mt-0.5 h-5 w-5 shrink-0"
              data-testid="beloved-calibre-enabled"
            />
            <span className="min-w-0 break-words">
              Generate daily studies from Calibre books + Bible
              <span className="mt-0.5 block text-xs text-slate-400">
                A little of the book, read with Scripture each day, shared by both of you.
              </span>
            </span>
          </label>

          {sources.books.length > 0 && (
            <ul className="space-y-1" data-testid="beloved-study-selected">
              {sources.books.map((book) => (
                <li key={book.id} className="flex min-h-11 items-center gap-2 rounded-xl bg-white/[0.05] px-3 py-1.5" data-testid={`beloved-study-book-${book.id}`}>
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-sm font-semibold text-white">{book.title}</span>
                    <span className="block break-words text-xs text-slate-400">{book.authors}</span>
                  </span>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => remove(book.id)}
                    aria-label={`Remove ${book.title}`}
                    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-400 hover:bg-white/10 disabled:opacity-50"
                  >
                    <Trash2 size={15} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}

          {sources.enabled && (
            <>
              <div className="flex min-h-11 items-center gap-2">
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault();
                      void search(query);
                    }
                  }}
                  maxLength={200}
                  placeholder="Search your library"
                  aria-label="Search your Calibre library"
                  data-testid="beloved-calibre-search"
                  className="glass-input min-h-11 min-w-0 flex-1 text-base sm:text-sm"
                />
                <button
                  type="button"
                  disabled={searching}
                  onClick={() => void search(query)}
                  aria-label="Search Calibre books"
                  data-testid="beloved-calibre-search-button"
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-white/[0.07] text-slate-100 disabled:opacity-50"
                >
                  {searching ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <Search size={15} aria-hidden />}
                </button>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {FILTERS.map((filter) => (
                  <button
                    key={filter}
                    type="button"
                    onClick={() => {
                      setQuery(filter);
                      void search(filter);
                    }}
                    data-testid={`beloved-calibre-chip-${filter.toLowerCase()}`}
                    className="flex min-h-11 items-center rounded-full border border-rose-300/25 bg-rose-500/10 px-3 text-sm text-rose-100"
                  >
                    {filter}
                  </button>
                ))}
              </div>

              {reason && <p className="text-xs text-[var(--site-accent-text)]" data-testid="beloved-calibre-reason">{reason}</p>}
              {error && <p className="text-xs text-[var(--site-accent-text)]" data-testid="beloved-calibre-error">{error}</p>}

              {books.length > 0 && (
                <ul className="space-y-1" data-testid="beloved-calibre-results">
                  {books.map((book) => (
                    <li key={book.id} className="flex min-h-11 items-center gap-2 rounded-xl border border-white/5 px-3 py-1.5" data-testid={`beloved-calibre-book-${book.id}`}>
                      <span className="min-w-0 flex-1">
                        <span className="block break-words text-sm font-semibold text-white">{book.title}</span>
                        <span className="block break-words text-xs text-slate-400">{book.authors}</span>
                        {book.tags.length > 0 && (
                          <span className="block break-words text-xs text-slate-500">{book.tags.slice(0, 3).join(' | ')}</span>
                        )}
                      </span>
                      <button
                        type="button"
                        disabled={saving || !canAdd(book)}
                        onClick={() => add(book)}
                        aria-label={`Add ${book.title}`}
                        data-testid={`beloved-calibre-add-${book.id}`}
                        className="flex min-h-11 shrink-0 items-center gap-1 rounded-xl px-2 text-xs font-semibold text-rose-100 disabled:opacity-50"
                      >
                        {selected.has(book.id) ? 'Added' : <><Plus size={14} aria-hidden /> Add</>}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </>
      ) : null}
    </section>
  );
}
