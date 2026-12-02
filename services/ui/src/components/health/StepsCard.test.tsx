import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import StepsCard from './StepsCard';
import { api } from '../../services/api';
import type { HealthProfile, StepsResponse } from '../../types/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getDailySteps: vi.fn(),
      getHealthProfile: vi.fn(),
    },
  };
});

vi.mock('../../lib/healthHub', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/healthHub')>()),
  localDay: () => '2026-10-22',
}));

const DAILY = {
  '2026-10-16': 4000,
  '2026-10-17': 6000,
  '2026-10-18': 8000,
  '2026-10-19': 10000,
  '2026-10-20': 5000,
  '2026-10-21': 7000,
  '2026-10-22': 8234,
};

function steps(daily: Record<string, number> = DAILY, today = 8234): StepsResponse {
  return {
    user_id: 'alex',
    daily_steps: daily,
    today,
    goal: 10000,
    sources: { phone: today },
  };
}

function renderCard(onOpen?: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <StepsCard onOpen={onOpen} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getHealthProfile).mockResolvedValue({
    height_cm: 180,
    sex: 'male',
  } as unknown as HealthProfile);
});

describe('StepsCard', () => {
  it('shows the count, goal, seven-day average, best day and distance estimate', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps());
    renderCard();

    await screen.findByText('8,234');
    const card = screen.getByTestId('steps-card');
    expect(card).toHaveTextContent('of 10,000 goal');
    expect(screen.getByTestId('steps-tile-avg')).toHaveTextContent('6,891');
    expect(screen.getByTestId('steps-tile-best')).toHaveTextContent('10,000');
    expect(screen.getByTestId('steps-tile-miles')).toHaveTextContent('3.8');
    expect(screen.getByTestId('step-history-chart')).toBeInTheDocument();
  });

  it('draws a missing day as a gap, not as a zero-step day', async () => {
    const sparse = Object.fromEntries(
      Object.entries(DAILY).filter(([day]) => day !== '2026-10-20'),
    );
    vi.mocked(api.getDailySteps).mockResolvedValue(steps(sparse));
    renderCard();

    expect(await screen.findByTestId('bar-2026-10-20')).toHaveAttribute('data-gap', 'true');
    expect(screen.getByTestId('chart-gap-note')).toHaveTextContent('1 day has no reading');
  });

  it('does not invent numbers when the pedometer has never reported', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps({}, 0));
    renderCard();

    await screen.findByText('Nothing recorded yet. Walk a little and this fills in.');
    const card = screen.getByTestId('steps-card');
    expect(card).toHaveTextContent('No data');
    expect(card).toHaveTextContent('Nothing recorded yet');
    expect(screen.queryByTestId('step-history-chart')).not.toBeInTheDocument();
    expect(screen.queryByTestId('steps-tiles')).not.toBeInTheDocument();
  });

  it('taps through to the existing step history', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps());
    const onOpen = vi.fn();
    renderCard(onOpen);
    fireEvent.click(await screen.findByRole('button', { name: 'Open step history' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});
