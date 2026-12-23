import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { dailyContent } from '../../../lib/beloved/content';
import type { Ymd } from '../../../lib/beloved/dates';
import type { BelovedData } from './useBeloved';
import type { BelovedStudy } from '../../../lib/beloved/studies';
import { TodaySection } from './BelovedSections';

const getToday = vi.fn();
const generate = vi.fn();
const useVerse = vi.fn();

vi.mock('../../../services/api', () => ({
  api: {
    getBelovedTodayStudy: (token: string, day: string) => getToday(token, day),
    generateBelovedTodayStudy: (token: string, body?: unknown) => generate(token, body),
  },
}));

vi.mock('./useBeloved', () => ({
  useVerse: (ref: string) => useVerse(ref),
}));

vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));

const today: Ymd = { y: 2026, m: 1, d: 15 };
const day = dailyContent(today).day;

const study: BelovedStudy = {
  day,
  title: 'A Covenant of Grace',
  book_id: 7,
  book_title: 'The Meaning of Marriage',
  book_author: 'Timothy Keller',
  section_label: 'Chapter 1',
  scripture_ref: 'Ephesians 5:25',
  reflection: 'Paul turns marriage toward self-giving love.',
  discussion_questions: ['Where did you see grace this week?', 'What would self-giving look like today?'],
  prayer: 'Lord, teach us to love as you love.',
  generated_at: 1,
};

function belovedData() {
  return {
    token: 'tok',
    view: { profile: undefined, days: [], notes: [], hearts: [], prayers: [], devotions: [], ideas: [], together: [], plans: [] },
    save: vi.fn(async () => ({ notified: true })),
  } as unknown as BelovedData;
}

function open(data = belovedData()) {
  render(<TodaySection data={data} today={today} />);
  return data;
}

describe('Today with a Calibre book and Bible study', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useVerse.mockImplementation((ref: string) => ({ text: `Verse for ${ref}`, loading: false, failed: false }));
  });

  it('renders the shared study, its book, verbatim verse, every question, and prayer', async () => {
    getToday.mockResolvedValue({ study, enabled: true, books_count: 1 });
    open();

    expect((await screen.findByTestId('beloved-study-title')).textContent).toBe('A Covenant of Grace');
    expect(screen.getByTestId('beloved-study-section').textContent).toBe('Chapter 1');
    expect(screen.getByTestId('beloved-study-book').textContent).toContain('The Meaning of Marriage');
    expect(screen.getByTestId('beloved-study-book').textContent).toContain('Timothy Keller');
    expect(screen.getByTestId('beloved-verse-text').textContent).toContain('Verse for Ephesians 5:25');
    expect(screen.getByTestId('beloved-study-ref').textContent).toBe('Ephesians 5:25');
    expect(screen.getByTestId('beloved-study-reflection').textContent).toContain('self-giving love');
    expect(screen.getAllByTestId('beloved-study-question')).toHaveLength(2);
    expect(screen.getByTestId('beloved-study-prayer').textContent).toContain('teach us to love');
    expect(screen.queryByTestId('beloved-question')).toBeNull();
    expect(getToday).toHaveBeenCalledWith('tok', day);
    expect(useVerse).toHaveBeenLastCalledWith('Ephesians 5:25');
  });

  it('moves to the next section and can regenerate the same one', async () => {
    getToday.mockResolvedValue({ study, enabled: true, books_count: 1 });
    generate.mockResolvedValueOnce({ study: { ...study, title: 'Next Section', section_label: 'Chapter 2' } });
    open();
    await screen.findByTestId('beloved-study-title');

    fireEvent.click(screen.getByTestId('beloved-study-next'));
    await waitFor(() => expect(generate).toHaveBeenCalledWith('tok', { day, advance: true }));
    await waitFor(() => expect(screen.getByTestId('beloved-study-title').textContent).toBe('Next Section'));
    expect(screen.getByTestId('beloved-study-section').textContent).toBe('Chapter 2');

    generate.mockResolvedValueOnce({ study });
    fireEvent.click(screen.getByTestId('beloved-study-regenerate'));
    await waitFor(() => expect(generate).toHaveBeenLastCalledWith('tok', { day, force: true }));
  });

  it('offers to generate one when studies are on and none is written yet', async () => {
    getToday.mockResolvedValue({ study: null, enabled: true, books_count: 2 });
    generate.mockResolvedValue({ study });
    open();
    const button = await screen.findByTestId('beloved-study-generate');

    fireEvent.click(button);
    await waitFor(() => expect(generate).toHaveBeenCalledWith('tok', { day }));
    expect((await screen.findByTestId('beloved-study-title')).textContent).toBe('A Covenant of Grace');
  });

  it('keeps the regular devotion when studies are off, with no broken loading state', async () => {
    getToday.mockResolvedValue({ study: null, enabled: false, books_count: 0 });
    open();
    await waitFor(() => expect(getToday).toHaveBeenCalled());
    const content = dailyContent(today);
    expect(screen.queryByTestId('beloved-study-generate')).toBeNull();
    expect(screen.getByTestId('beloved-reflection').textContent).toBe(content.devotion.reflection);
    expect(screen.getByTestId('beloved-question').textContent).toBe(content.question);
    // Book-study setup is managed in Settings, not shown as a technical notice on the devotion page (fault 8).
    expect(screen.queryByTestId('beloved-study-fallback-notice')).toBeNull();
    expect(useVerse).toHaveBeenLastCalledWith(content.devotion.ref);
  });

  it('keeps the catalog usable when no book is selected (setup stays in Settings)', async () => {
    getToday.mockResolvedValueOnce({ study: null, enabled: true, books_count: 0 });
    open();
    await waitFor(() => expect(getToday).toHaveBeenCalled());
    // No technical setup notice on the devotion page (fault 8); the regular devotion is ready.
    expect(screen.queryByTestId('beloved-study-fallback-notice')).toBeNull();
    expect(screen.getByTestId('beloved-reflection').textContent).toBe(dailyContent(today).devotion.reflection);
  });

  it('keeps the catalog usable with a quiet notice when the study service is unreachable', async () => {
    getToday.mockRejectedValue(new Error('offline'));
    open();
    expect((await screen.findByTestId('beloved-study-fallback-notice')).textContent).toContain('could not be loaded');
    expect(screen.getByTestId('beloved-reflection').textContent).toBe(dailyContent(today).devotion.reflection);
    expect(screen.getByTestId('beloved-answer')).toBeTruthy();
  });

  it('shows a queued message and keeps polling when the model is unavailable', async () => {
    getToday.mockResolvedValueOnce({ study: null, enabled: true, books_count: 1 })
      .mockResolvedValue({ study, enabled: true, books_count: 1 });
    generate.mockResolvedValue({ queued: true, day, message: 'The study is queued until the household model is back.' });
    open();
    const button = await screen.findByTestId('beloved-study-generate');
    fireEvent.click(button);

    const queued = await screen.findByTestId('beloved-study-queued');
    expect(queued.textContent).toContain('The study is queued until the household model is back.');
    expect(generate).toHaveBeenCalledWith('tok', { day });
    await screen.findByTestId('beloved-study-title');
    expect((await screen.findByTestId('beloved-study-title')).textContent).toBe('A Covenant of Grace');
  });

  it('still saves the answer end-to-end encrypted under a generated study', async () => {
    getToday.mockResolvedValue({ study, enabled: true, books_count: 1 });
    const data = open();
    await screen.findByTestId('beloved-study-title');

    fireEvent.change(screen.getByTestId('beloved-answer'), { target: { value: 'Grace at breakfast.' } });
    fireEvent.click(screen.getByTestId('beloved-answer-save'));
    await waitFor(() => expect(data.save).toHaveBeenCalledWith('devotion', {
      b: 'devotion', day, done: false, answer: 'Grace at breakfast.',
    }, { notify: true }));
  });

  it('shows the actual backend error detail in the notice when generation fails', async () => {
    getToday.mockResolvedValue({ study: null, enabled: true, books_count: 1 });
    generate.mockRejectedValue({
      response: { data: { detail: 'Librarian model (Qwen4-bad) failed: HTTP 404: Model not found' } },
    });
    open();
    const button = await screen.findByTestId('beloved-study-generate');
    fireEvent.click(button);

    const notice = await screen.findByTestId('beloved-study-fallback-notice');
    expect(notice.textContent).toContain('Librarian model (Qwen4-bad) failed: HTTP 404: Model not found');
    expect(notice.textContent).toContain('regular daily devotion');
  });

  it('renders companion books and related Scripture when the study draws across books', async () => {
    getToday.mockResolvedValue({
      study: {
        ...study,
        related_books: [
          { book_id: 8, book_title: 'Cherish', book_author: 'Gary Thomas', section_label: 'Chapter 4' },
        ],
        related_scriptures: [
          { ref: 'Colossians 3:13', text: 'Bearing with one another and forgiving one another.' },
        ],
      },
      enabled: true,
      books_count: 2,
    });
    open();

    const books = await screen.findByTestId('beloved-study-related-books');
    expect(books.textContent).toContain('Also drawing from:');
    expect(books.textContent).toContain('Cherish (Chapter 4)');

    const scriptures = screen.getByTestId('beloved-study-related-scriptures');
    expect(scriptures.textContent).toContain('Colossians 3:13');
    expect(scriptures.textContent).toContain('Bearing with one another');
  });
});
