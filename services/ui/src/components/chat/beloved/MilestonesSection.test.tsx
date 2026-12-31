import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MilestonesSection } from './MilestonesSection';
import type { BelovedMilestone, BelovedMilestonesResponse } from '../../../lib/beloved/studies';

let currentMilestones: BelovedMilestonesResponse;

vi.mock('../../../services/api', () => ({
  api: {
    getBelovedMilestones: vi.fn(async () => ({
      ...currentMilestones,
      milestones: [...currentMilestones.milestones],
    })),
    addBelovedMilestone: vi.fn(async (_token: string, body: Record<string, unknown>) => {
      const newMs: BelovedMilestone = {
        id: 'ms3',
        title: String(body.title ?? ''),
        date: String(body.date ?? ''),
        type: (body.type as BelovedMilestone['type']) ?? 'other',
        years: (body.years as number | null | undefined) ?? null,
        description: String(body.description ?? ''),
        created_at: 2_000_000_000,
        celebrated: false,
        is_past: false,
        is_today: false,
        days_until: 30,
      };
      currentMilestones.milestones.push(newMs);
      return newMs;
    }),
    updateBelovedMilestone: vi.fn(async (_token: string, id: string, body: Record<string, unknown>) => {
      const idx = currentMilestones.milestones.findIndex((m) => m.id === id);
      if (idx >= 0) {
        currentMilestones.milestones[idx] = { ...currentMilestones.milestones[idx], ...body };
      }
      return currentMilestones.milestones[idx];
    }),
    deleteBelovedMilestone: vi.fn(async (_token: string, id: string) => {
      currentMilestones.milestones = currentMilestones.milestones.filter((m) => m.id !== id);
    }),
  },
}));

function renderMilestones() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MilestonesSection token="abc" />
    </QueryClientProvider>,
  );
}

describe('MilestonesSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentMilestones = {
      me: 'alex',
      milestones: [
        {
          id: 'ms1',
          title: '10th Anniversary',
          date: '2026-06-15',
          type: 'anniversary',
          years: 10,
          description: 'A decade together',
          created_at: 1_000_000_000,
          celebrated: false,
          is_past: false,
          is_today: false,
          days_until: 30,
        },
        {
          id: 'ms2',
          title: 'First Date',
          date: '2016-03-20',
          type: 'first_date',
          years: null,
          description: 'Where it all began',
          created_at: 1_000_000_001,
          celebrated: true,
          is_past: true,
          is_today: false,
          days_until: -100,
        },
      ],
      updated_at: 1_000_000_002,
    };
  });

  it('renders existing milestones with countdown badges and celebrated state', async () => {
    renderMilestones();

    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());
    expect(screen.getAllByTestId('beloved-milestone')).toHaveLength(2);
    expect(screen.getByText('10th Anniversary')).toBeInTheDocument();
    expect(screen.getByText('First Date')).toBeInTheDocument();
    expect(screen.getByText('days ago')).toBeInTheDocument();

    const celebratedButtons = screen.getAllByTestId('beloved-milestone-celebrated');
    expect(celebratedButtons[0]).toHaveAttribute('aria-pressed', 'false');
    expect(celebratedButtons[1]).toHaveAttribute('aria-pressed', 'true');
  });

  it('allows adding a historical (past) milestone without min-date restriction', async () => {
    renderMilestones();
    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('beloved-milestone-add-btn'));
    const dateInput = screen.getByTestId('beloved-milestone-date');
    expect(dateInput).not.toHaveAttribute('min');

    fireEvent.change(screen.getByTestId('beloved-milestone-name'), { target: { value: 'Wedding Day' } });
    fireEvent.change(dateInput, { target: { value: '2015-08-01' } });
    fireEvent.change(screen.getByTestId('beloved-milestone-type'), { target: { value: 'wedding' } });
    fireEvent.change(screen.getByTestId('beloved-milestone-years'), { target: { value: '11' } });
    fireEvent.change(screen.getByTestId('beloved-milestone-description'), { target: { value: 'Our big day' } });
    fireEvent.click(screen.getByTestId('beloved-milestone-submit'));

    const { api } = await import('../../../services/api');
    await waitFor(() =>
      expect(vi.mocked(api.addBelovedMilestone)).toHaveBeenCalledWith(
        'abc',
        expect.objectContaining({ title: 'Wedding Day', date: '2015-08-01', type: 'wedding', years: 11 }),
      ),
    );
    await waitFor(() => expect(screen.getByText('Wedding Day')).toBeInTheDocument());
  });

  it('toggles celebrated status', async () => {
    renderMilestones();
    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());

    const celebratedButtons = screen.getAllByTestId('beloved-milestone-celebrated');
    fireEvent.click(celebratedButtons[0]);

    const { api } = await import('../../../services/api');
    await waitFor(() =>
      expect(vi.mocked(api.updateBelovedMilestone)).toHaveBeenCalledWith('abc', 'ms1', { celebrated: true }),
    );
  });

  it('edits an existing milestone', async () => {
    renderMilestones();
    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());

    fireEvent.click(screen.getAllByTestId('beloved-milestone-edit')[0]);
    expect(screen.getByTestId('beloved-milestone-form')).toBeInTheDocument();
    expect(screen.getByTestId('beloved-milestone-name')).toHaveValue('10th Anniversary');

    fireEvent.change(screen.getByTestId('beloved-milestone-name'), {
      target: { value: '10th Wedding Anniversary' },
    });
    fireEvent.click(screen.getByTestId('beloved-milestone-submit'));

    const { api } = await import('../../../services/api');
    await waitFor(() =>
      expect(vi.mocked(api.updateBelovedMilestone)).toHaveBeenCalledWith(
        'abc',
        'ms1',
        expect.objectContaining({ title: '10th Wedding Anniversary' }),
      ),
    );
    await waitFor(() => expect(screen.getByText('10th Wedding Anniversary')).toBeInTheDocument());
  });

  it('deletes a milestone', async () => {
    renderMilestones();
    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());

    fireEvent.click(screen.getAllByTestId('beloved-milestone-delete')[0]);

    const { api } = await import('../../../services/api');
    await waitFor(() => expect(vi.mocked(api.deleteBelovedMilestone)).toHaveBeenCalledWith('abc', 'ms1'));
  });

  it('shows empty state when no milestones exist', async () => {
    currentMilestones = { me: 'alex', milestones: [], updated_at: 0 };
    renderMilestones();
    await waitFor(() =>
      expect(screen.getByText('No milestones yet. Add your first one above.')).toBeInTheDocument(),
    );
  });

  it('groups milestones into upcoming and remembered sections', async () => {
    renderMilestones();
    await waitFor(() => expect(screen.getByTestId('beloved-milestones')).toBeInTheDocument());

    const upcoming = screen.getByTestId('beloved-milestones-upcoming');
    const past = screen.getByTestId('beloved-milestones-past');
    expect(upcoming).toHaveTextContent('Coming up');
    expect(upcoming).toHaveTextContent('10th Anniversary');
    expect(upcoming).not.toHaveTextContent('First Date');
    expect(past).toHaveTextContent('Remembered');
    expect(past).toHaveTextContent('First Date');
    expect(past).not.toHaveTextContent('10th Anniversary');
  });
});
