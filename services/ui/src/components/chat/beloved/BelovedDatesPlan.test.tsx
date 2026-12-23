import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import BelovedPage from './BelovedPage';
import { DEFAULT_BELOVED_PREFS } from '../../../lib/beloved/activity';

const save = vi.fn(async () => ({ notified: true }));
const remove = vi.fn(async () => undefined);

vi.mock('../../../services/api', () => ({
  api: {
    belovedTestNotice: vi.fn(async () => ({ delivered: true })),
    uploadPrivateBlob: vi.fn(async () => ({ id: 'blob' })),
    getBelovedStudySources: vi.fn(async () => ({ enabled: false, books: [], chapter_index: 0, updated_at: 0 })),
    getBelovedCalibreBooks: vi.fn(async () => ({ available: false, books: [] })),
    updateBelovedStudySources: vi.fn(async () => ({ enabled: false, books: [], chapter_index: 0, updated_at: 0 })),
    getBelovedTodayStudy: vi.fn(async () => ({ study: null, enabled: false, books_count: 0 })),
    generateBelovedTodayStudy: vi.fn(async () => ({ study: null })),
    getBelovedCycleSupport: vi.fn(async () => ({ available: false })),
  },
}));

vi.mock('./useBeloved', () => ({
  useBeloved: () => ({
    token: 'abc',
    loading: false,
    error: null,
    me: { username: 'alex', display_name: 'Alex', avatar: null },
    couple: [
      { username: 'alex', display_name: 'Alex', me: true, avatar: null },
      { username: 'sam', display_name: 'Sam', me: false, avatar: null },
    ],
    spouse: { username: 'sam', display_name: 'Sam', avatar: null },
    family: [],
    view: {
      profile: undefined,
      days: [],
      notes: [],
      hearts: [],
      prayers: [],
      devotions: [],
      ideas: [],
      together: [],
      plans: [],
    },
    activity: [],
    prefs: DEFAULT_BELOVED_PREFS,
    setPrefs: vi.fn(),
    save: (...args: unknown[]) => (save as (...a: unknown[]) => Promise<{ notified: boolean }>)(...args),
    sendHeart: vi.fn(async () => ({ notified: false })),
    remove: (...args: unknown[]) => (remove as (...a: unknown[]) => Promise<void>)(...args),
    refresh: vi.fn(async () => undefined),
  }),
  useVerse: () => ({ text: 'The Lord is my shepherd.', loading: false, failed: false }),
}));

const vault = { unlocked: true } as never;

function openDates() {
  save.mockClear();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BelovedPage token="abc" vault={vault} initialTab="dates" onClose={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe('date-night planning from ideas', () => {
  it('plans a picked date idea onto the Just us calendar and requests a push reminder', async () => {
    openDates();
    const planButtons = screen.getAllByTestId('beloved-idea-plan');
    expect(planButtons.length).toBeGreaterThan(0);

    fireEvent.click(planButtons[0]);
    expect(screen.getByTestId('beloved-idea-plan-form')).toBeTruthy();

    fireEvent.change(screen.getByTestId('beloved-idea-plan-day'), { target: { value: '2099-06-10' } });
    fireEvent.change(screen.getByTestId('beloved-idea-plan-time'), { target: { value: '19:00' } });
    fireEvent.click(screen.getByTestId('beloved-idea-plan-save'));

    await waitFor(() => expect(save).toHaveBeenCalled());
    const [kind, record, options] = save.mock.calls[0] as unknown as [string, Record<string, unknown>, { notify: boolean }];
    expect(kind).toBe('plan');
    expect(record.b).toBe('plan');
    expect(record.day).toBe('2099-06-10');
    expect(record.time).toBe('19:00');
    expect(typeof record.idea).toBe('string');
    expect(String(record.idea)).toMatch(/^i\d+/);
    expect(options).toEqual({ notify: true });
  });
});
