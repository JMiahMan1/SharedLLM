import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { BelovedStudyBooks } from './BelovedStudyBooks';

const getSources = vi.fn();
const getBooks = vi.fn();
const updateSources = vi.fn();

vi.mock('../../../services/api', () => ({
  api: {
    getBelovedStudySources: (token: string) => getSources(token),
    getBelovedCalibreBooks: (token: string, q?: string) => getBooks(token, q),
    updateBelovedStudySources: (token: string, body: unknown) => updateSources(token, body),
  },
}));

vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));

const marriage = {
  id: 7, title: 'The Meaning of Marriage', authors: 'Timothy Keller', tags: ['Marriage', 'Love'],
};
const respect = {
  id: 8, title: 'Love & Respect', authors: 'Emerson Eggerichs', tags: ['Marriage'],
};

const sources = { enabled: true, books: [], chapter_index: 0, updated_at: 1 };

function open() {
  render(<BelovedStudyBooks token="tok" />);
}

describe('choosing Calibre books for the daily study', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getSources.mockResolvedValue(sources);
    getBooks.mockResolvedValue({ available: true, books: [marriage, respect] });
    updateSources.mockImplementation(async (_token: string, body: Record<string, unknown>) => ({ ...sources, ...body }));
  });

  it('toggles the studies, searches the library, and adds a book', async () => {
    open();
    const toggle = await screen.findByTestId('beloved-calibre-enabled');
    expect((toggle as HTMLInputElement).checked).toBe(true);
    await waitFor(() => expect(screen.getByTestId('beloved-calibre-book-7')).toBeTruthy());
    expect(screen.getByTestId('beloved-calibre-book-7').textContent).toContain('The Meaning of Marriage');
    expect(screen.getByTestId('beloved-calibre-book-7').textContent).toContain('Timothy Keller');

    fireEvent.click(screen.getByTestId('beloved-calibre-chip-marriage'));
    await waitFor(() => expect(getBooks).toHaveBeenLastCalledWith('tok', 'Marriage'));

    fireEvent.click(screen.getByTestId('beloved-calibre-add-7'));
    await waitFor(() => expect(updateSources).toHaveBeenCalledWith('tok', {
      books: [{ id: 7, title: 'The Meaning of Marriage', authors: 'Timothy Keller' }],
    }));
    await waitFor(() => expect(screen.getByTestId('beloved-study-book-7')).toBeTruthy());
    expect(screen.getByTestId('beloved-study-selected').textContent).toContain('The Meaning of Marriage');
  });

  it('removes a selected book and turns the studies off', async () => {
    getSources.mockResolvedValue({ ...sources, books: [{ id: 7, title: 'The Meaning of Marriage', authors: 'Timothy Keller' }] });
    open();
    await screen.findByTestId('beloved-study-book-7');

    fireEvent.click(screen.getByLabelText('Remove The Meaning of Marriage'));
    await waitFor(() => expect(updateSources).toHaveBeenCalledWith('tok', { books: [] }));

    fireEvent.click(screen.getByTestId('beloved-calibre-enabled'));
    await waitFor(() => expect(updateSources).toHaveBeenCalledWith('tok', { enabled: false }));
  });

  it('says gently when the library is not available', async () => {
    getBooks.mockResolvedValue({ available: false, books: [], reason: 'Connect Calibre in your household settings.' });
    open();
    expect((await screen.findByTestId('beloved-calibre-reason')).textContent).toContain('Connect Calibre');
    expect(screen.queryByTestId('beloved-calibre-results')).toBeNull();
  });
});
