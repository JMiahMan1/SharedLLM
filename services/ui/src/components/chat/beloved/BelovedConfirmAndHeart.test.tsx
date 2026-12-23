import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import BelovedPage from './BelovedPage';
import { BelovedConfirmStrip } from './BelovedConfirm';
import { useBelovedConfirm } from './useBelovedConfirm';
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
    view: { profile: { id: 'p', kind: 'profile', own: true, at: 1, updatedAt: 1, record: { v: 1, wedding: '2024-01-01' } }, days: [], notes: [], hearts: [], prayers: [], devotions: [], ideas: [], together: [], plans: [] },
    activity: [],
    prefs: DEFAULT_BELOVED_PREFS,
    setPrefs: vi.fn(),
    save,
    sendHeart: vi.fn(async () => ({ notified: false })),
    remove,
    refresh: vi.fn(async () => undefined),
  }),
  useVerse: () => ({ text: 'The Lord is my shepherd.', loading: false, failed: false }),
}));

const vault = { unlocked: true } as never;

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <BelovedPage token="abc" vault={vault} initialTab={null} onClose={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe('Beloved confirmations and heart', () => {
  beforeEach(() => { save.mockClear(); });

  it('shows one confirmation at a time and does not stack duplicates', async () => {
    function Harness() {
      const { confirm, show } = useBelovedConfirm();
      return (
        <div>
          <button onClick={() => { show({ text: 'Saved', tone: 'quiet' }); show({ text: 'Saved', tone: 'quiet' }); }}>go</button>
          <BelovedConfirmStrip confirm={confirm} />
        </div>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByText('go'));
    const statuses = await screen.findAllByRole('status');
    expect(statuses).toHaveLength(1);
    expect(statuses[0]).toHaveTextContent('Saved');
  });

  it('sends the heart once per tap/click activation', async () => {
    renderPage();
    const btn = await screen.findByTestId('beloved-heart');
    fireEvent.click(btn);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  });

  it('renders the desktop rail', async () => {
    renderPage();
    expect(await screen.findByTestId('beloved-rail')).toBeInTheDocument();
    expect(screen.getByTestId('beloved-rail-home')).toBeInTheDocument();
  });
});
