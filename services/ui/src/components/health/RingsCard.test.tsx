import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import RingsCard from './RingsCard';
import { api } from '../../services/api';
import type { HealthActiveMinutes, HealthSummary, StepsResponse } from '../../types/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getDailySteps: vi.fn(),
      getHealthActiveMinutes: vi.fn(),
      getHealthSummary: vi.fn(),
    },
  };
});

vi.mock('../../lib/healthHub', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/healthHub')>()),
  localDay: () => '2026-10-22',
}));

function steps(): StepsResponse {
  return {
    user_id: 'alex',
    daily_steps: { '2026-10-22': 8234 },
    today: 8234,
    goal: 10000,
    sources: { phone: 8234 },
  };
}

function active(overrides: Partial<HealthActiveMinutes> = {}): HealthActiveMinutes {
  return {
    week_start: '2026-10-19',
    week_end: '2026-10-25',
    target_minutes: 150,
    total_minutes: 70,
    percent: 47,
    days: [],
    sources: ['steps'],
    estimate: true,
    notes: [],
    unavailable: [],
    ...overrides,
  };
}

function summary(overrides: Record<string, unknown> = {}): HealthSummary {
  return {
    water: { ml: 1200, goal_ml: 2000, percent: 60, logged: true },
    ...overrides,
  } as unknown as HealthSummary;
}

function renderCard(onOpen?: () => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RingsCard onOpen={onOpen} />
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe('RingsCard', () => {
  it('draws real step, active-minute and water goals with the shared rings', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps());
    vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active());
    vi.mocked(api.getHealthSummary).mockResolvedValue(summary());
    renderCard();

    expect(await screen.findByTestId('ring-steps')).toHaveTextContent('8,234');
    expect(screen.getByTestId('ring-active')).toHaveTextContent('70');
    expect(screen.getByTestId('ring-water')).toHaveTextContent('1,200');
    expect(screen.getByText('Goal progress today')).toBeInTheDocument();
  });

  it('leaves out a ring whose goal is not set', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps());
    vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active({ target_minutes: null }));
    vi.mocked(api.getHealthSummary).mockResolvedValue(
      summary({ water: { ml: 1200, goal_ml: null, percent: null, logged: true } }),
    );
    renderCard();

    expect(await screen.findByTestId('ring-steps')).toBeInTheDocument();
    expect(screen.queryByTestId('ring-active')).not.toBeInTheDocument();
    expect(screen.queryByTestId('ring-water')).not.toBeInTheDocument();
  });

  it('taps through to the existing activity detail', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue(steps());
    vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active());
    vi.mocked(api.getHealthSummary).mockResolvedValue(summary());
    const onOpen = vi.fn();
    renderCard(onOpen);
    fireEvent.click(await screen.findByRole('button', { name: 'Open activity rings' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('does not show a silent zero steps ring when active minutes exist but step data does not', async () => {
    vi.mocked(api.getDailySteps).mockResolvedValue({
      user_id: 'alex',
      daily_steps: {},
      today: 0,
      goal: 10000,
      sources: {},
    });
    vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active({ total_minutes: 45, percent: 30 }));
    vi.mocked(api.getHealthSummary).mockResolvedValue(summary());
    renderCard();

    expect(await screen.findByTestId('ring-active')).toHaveTextContent('45');
    expect(screen.queryByTestId('ring-steps')).not.toBeInTheDocument();
    expect(screen.getByTestId('rings-steps-missing')).toHaveTextContent('No step data recorded yet');
  });
});
