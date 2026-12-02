import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import DashboardGrid from './DashboardGrid';
import { api } from '../../services/api';
import { resolveDashboard } from '../../lib/healthDashboard';
import type {
  HealthDashboardItem,
  HealthMetricSwitch,
  HealthProfile,
} from '../../types/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getHealthProfile: vi.fn(),
      updateHealthProfile: vi.fn(),
    },
  };
});

const METRICS: Record<HealthMetricSwitch, boolean> = {
  readiness: true,
  checkin: true,
  sleep: true,
  nutrition: true,
  water: true,
  steps: true,
  active_minutes: true,
  streaks: true,
  weekly_digest: true,
  family_challenge: true,
  cheers: true,
  lessons: true,
  coach: true,
  jarvis_use: true,
  fasting: false,
};

function makeProfile(dashboard: HealthDashboardItem[] = resolveDashboard(null)): HealthProfile {
  return {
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
    metrics: METRICS,
    metric_catalog: [],
    dashboard,
    dashboard_catalog: [],
  };
}

function renderGrid(onSave = vi.fn().mockResolvedValue(undefined)) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <DashboardGrid
        profile={makeProfile()}
        onSave={onSave}
        cards={{
          rings: <div>Rings body</div>,
          steps: <div>Steps body</div>,
        }}
      />
    </QueryClientProvider>,
  );
  return onSave;
}

function cardOrder(): string[] {
  return screen
    .getAllByTestId(/^dashboard-card-/)
    .map((card) => card.getAttribute('data-testid') ?? '');
}

beforeEach(() => vi.clearAllMocks());

describe('DashboardGrid', () => {
  it('renders only available, visible cards in the stored order', () => {
    renderGrid();
    expect(cardOrder()).toEqual(['dashboard-card-rings', 'dashboard-card-steps']);
    expect(screen.getByText('Rings body')).toBeInTheDocument();
    expect(screen.queryByTestId('dashboard-card-sleep')).not.toBeInTheDocument();
  });

  it('reorders with the accessible up button and saves the whole layout on Done', async () => {
    const onSave = renderGrid();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Move Steps up' }));
    expect(cardOrder()).toEqual(['dashboard-card-steps', 'dashboard-card-rings']);
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const saved = onSave.mock.calls[0][0] as HealthDashboardItem[];
    expect(saved.findIndex((card) => card.key === 'steps')).toBeLessThan(saved.findIndex((card) => card.key === 'rings'));
    expect(await screen.findByRole('button', { name: 'Edit' })).toBeInTheDocument();
  });

  it('hides a card and restores it from the hidden list', async () => {
    const onSave = renderGrid();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Hide Rings' }));
    expect(screen.queryByTestId('dashboard-card-rings')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect((onSave.mock.calls[0][0] as HealthDashboardItem[]).find((card) => card.key === 'rings')?.hidden).toBe(true);

    await screen.findByRole('button', { name: 'Edit' });
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Show Rings' }));
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
    expect((onSave.mock.calls[1][0] as HealthDashboardItem[]).find((card) => card.key === 'rings')?.hidden).toBe(false);
  });

  it('saves the chosen size', async () => {
    const onSave = renderGrid();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Rings size large' }));
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect((onSave.mock.calls[0][0] as HealthDashboardItem[]).find((card) => card.key === 'rings')?.size).toBe('large');
  });

  it('saves through the existing profile API when no saver is supplied', async () => {
    vi.mocked(api.updateHealthProfile).mockImplementation(async (patch) => ({
      ...makeProfile(),
      dashboard: patch.dashboard ?? [],
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DashboardGrid
          profile={makeProfile()}
          cards={{ rings: <div>Rings body</div>, steps: <div>Steps body</div> }}
        />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Move Steps up' }));
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));

    await waitFor(() => expect(api.updateHealthProfile).toHaveBeenCalledTimes(1));
    const patch = vi.mocked(api.updateHealthProfile).mock.calls[0][0];
    const layout = patch.dashboard ?? [];
    expect(layout.find((card) => card.key === 'steps')).toMatchObject({ hidden: false, size: 'medium' });
    expect(layout).not.toContainEqual(expect.objectContaining({ label: expect.anything() }));
  });

  it('keeps editing and says so when saving fails', async () => {
    const onSave = vi.fn().mockRejectedValue(new Error('offline'));
    renderGrid(onSave);
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(screen.getByRole('button', { name: 'Move Steps up' }));
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be saved');
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument();
  });
});
