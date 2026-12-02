import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import HealthDashboardHarness from './HealthDashboardHarness';
import { api } from '../../services/api';
import { resolveDashboard } from '../../lib/healthDashboard';
import type { HealthActiveMinutes, HealthProfile, HealthSummary, StepsResponse } from '../../types/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getDailySteps: vi.fn(),
      getHealthActiveMinutes: vi.fn(),
      getHealthSummary: vi.fn(),
      getHealthProfile: vi.fn(),
    },
  };
});

vi.mock('../../lib/healthHub', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/healthHub')>()),
  localDay: () => '2026-10-22',
}));

const PROFILE = {
  user_id: 'alex',
  exists: true,
  display_name: 'Alex',
  birth_year: 1990,
  height_cm: 175,
  sex: 'unspecified',
  activity_level: 'moderate',
  goal: 'maintain',
  units: 'imperial',
  kid_mode: false,
  sleep_need_minutes: null,
  water_goal_ml: null,
  weekly_active_minutes: null,
  metrics: {},
  metric_catalog: [],
  dashboard: resolveDashboard(null),
  dashboard_catalog: [],
} as unknown as HealthProfile;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getDailySteps).mockResolvedValue({
    user_id: 'alex',
    daily_steps: { '2026-10-22': 5000 },
    today: 5000,
    goal: 10000,
  } as StepsResponse);
  vi.mocked(api.getHealthActiveMinutes).mockResolvedValue({
    target_minutes: 150,
    total_minutes: 60,
    days: [],
    sources: [],
    unavailable: [],
  } as unknown as HealthActiveMinutes);
  vi.mocked(api.getHealthSummary).mockResolvedValue({
    water: { ml: 1000, goal_ml: 2000, percent: 50, logged: true },
  } as unknown as HealthSummary);
  vi.mocked(api.getHealthProfile).mockResolvedValue(PROFILE);
});

describe('HealthDashboardHarness', () => {
  it('renders the Rings and Steps cards together in the new grid', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <HealthDashboardHarness profile={PROFILE} />
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('ring-steps')).toBeInTheDocument();
    await screen.findByTestId('steps-tiles');
    expect(within(screen.getByTestId('steps-card')).getAllByText('5,000').length).toBeGreaterThan(0);
    expect(screen.getByTestId('dashboard-card-rings')).toBeInTheDocument();
    expect(screen.getByTestId('dashboard-card-steps')).toBeInTheDocument();
  });

  it('gives a card the detail callback the page will wire up', async () => {
    const onOpenCard = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <HealthDashboardHarness profile={PROFILE} onOpenCard={onOpenCard} />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Open step history' }));
    expect(onOpenCard).toHaveBeenCalledWith('steps');
  });
});
