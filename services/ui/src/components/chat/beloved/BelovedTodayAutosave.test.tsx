import { fireEvent, render, screen, act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Ymd } from '../../../lib/beloved/dates';
import type { BelovedData } from './useBeloved';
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
vi.mock('./useBeloved', () => ({ useVerse: (ref: string) => useVerse(ref) }));
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));

const today: Ymd = { y: 2026, m: 1, d: 15 };

function belovedData(saveImpl?: () => Promise<{ notified: boolean }>) {
  return {
    token: 'tok',
    view: { profile: undefined, days: [], notes: [], hearts: [], prayers: [], devotions: [], ideas: [], together: [], plans: [] },
    save: vi.fn(saveImpl ?? (async () => ({ notified: true }))),
  } as unknown as BelovedData;
}

describe('Today answer autosave', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.clearAllMocks();
    getToday.mockResolvedValue({ study: null, enabled: false, books_count: 0 });
    useVerse.mockReturnValue({ text: 'A verse', loading: false, failed: false });
  });
  afterEach(() => { vi.useRealTimers(); });

  it('autosaves after a pause and keeps the text when offline', async () => {
    const data = belovedData(async () => { throw new Error('offline'); });
    render(<TodaySection data={data} today={today} />);
    const box = await screen.findByTestId('beloved-answer');
    fireEvent.change(box, { target: { value: 'My answer' } });
    expect((box as HTMLTextAreaElement).value).toBe('My answer');
    await act(async () => { await vi.advanceTimersByTimeAsync(1300); });
    expect((data.save as ReturnType<typeof vi.fn>).mock.calls.length).toBeGreaterThan(0);
    // Text is not lost when the save fails.
    expect((screen.getByTestId('beloved-answer') as HTMLTextAreaElement).value).toBe('My answer');
    expect(screen.getByTestId('beloved-answer-status').textContent).toContain('Saved on this device');
  });
});
