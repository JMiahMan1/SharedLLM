import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import HealthMetricDetail from '../components/health/HealthMetricDetail';
import { api } from '../services/api';

vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({
    user: { username: 'alex', display_name: 'Alex', family_role: 'parent', is_minor: false },
    token: 'test',
  }),
}));

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getDailySteps: vi.fn(),
      getStepRanges: vi.fn(),
      getHealthSummary: vi.fn(),
      getHealthWeekly: vi.fn(),
      getSleep: vi.fn(),
      getFoodEntries: vi.fn(),
      getNutritionHistory: vi.fn(),
      getHealthMetrics: vi.fn(),
      getHealthActiveMinutes: vi.fn(),
      getHealthFasting: vi.fn(),
      getHealthCycle: vi.fn(),
      getScreenTimeStatus: vi.fn(),
      getHealthChallenges: vi.fn(),
      getTimeline: vi.fn(),
    },
  };
});

const stepRanges = (range: string) => ({
  user_id: 'alex',
  range,
  label: range,
  buckets: Array.from({ length: 7 }, (_, index) => ({
    label: `D${index + 1}`,
    start: '2026-10-16',
    end: '2026-10-16',
    steps: 7000 + index * 100,
    days_missing: 0,
    days_recorded: 1,
    complete: true,
  })),
  total: 52000,
  daily_average: 7400,
  days_recorded: 7,
  goal: 10000,
  baseline: 7000,
  baseline_min_days: 7,
  thin: false,
  has_gaps: false,
  best: { label: 'D7', steps: 10200 },
  ...(range === 'D'
    ? { hourly: [{ hour: 8, label: '08:00', steps: 1200 }], peak: { hour: 8, label: '08:00', steps: 1200 } }
    : {}),
});

const summary = {
  day: '2026-10-22',
  sleep: {
    last_night: {
      id: 1, user_id: 'alex', night: '2026-10-21', bedtime: '2026-10-21T22:40:00',
      wake_time: '2026-10-22T06:30:00', duration_minutes: 470, efficiency: 0.9,
      quality: 4, stages: {}, source: 'manual', external_id: null, note: '',
    },
    score: { score: 84, label: 'good', detail: 'Close to your need.', confidence: 'high', missing: [], components: {} },
    need_minutes: 480,
    history: [],
  },
  readiness: { score: 78, label: 'ready', detail: 'A normal day fits.', confidence: 'high', missing: [], components: {} },
  checkin: null,
  nutrition: {
    user_id: 'alex', day: '2026-10-22', entries_count: 0, logged: false,
    totals: { calories: 0, protein_g: 0, carbs_g: 0, fat_g: 0, fiber_g: 0 },
    meals: {},
    target: {
      kind: 'adult_range', min: 2200, max: 2600, bmr: 1750, tdee: 2450, goal: 'maintain', note: '',
      missing: [], deficit_allowed: false, protein_g: 120, carbs_g: 280, fat_g: 80,
    },
  },
  water: { ml: 1200, goal_ml: 2400, percent: 50, logged: true },
  metrics: {},
  resting_hr_baseline: null,
  activity: null,
  cycle: null,
  alerts: [],
};

const active = {
  week_start: '2026-10-19', week_end: '2026-10-25', target_minutes: 150,
  total_minutes: 95, percent: 63,
  days: Array.from({ length: 7 }, (_, index) => ({
    day: `2026-10-${19 + index}`,
    minutes: index < 4 ? 20 + index * 5 : null,
    sources: ['steps'],
  })),
  sources: ['steps'], estimate: true, notes: [], unavailable: [],
};

const cycle = {
  applicable: true, enabled: true, is_minor: false,
  average_cycle_length: 28, average_period_length: 5, guardian_username: null,
  periods: [
    {
      id: 2, start_day: '2026-10-14', end_day: '2026-10-18', flow: 'medium',
      note: '', source: 'manual', external_id: null, created_at: '2026-10-14T08:00:00Z',
    },
    {
      id: 1, start_day: '2026-09-16', end_day: '2026-09-20', flow: 'medium',
      note: '', source: 'manual', external_id: null, created_at: '2026-09-16T08:00:00Z',
    },
  ],
  logs: [{
    id: 1, day: '2026-10-15', symptoms: [], mood: null, energy: null,
    bbt_c: null, ovulation_test: null, note: '', updated_at: '2026-10-15T08:00:00Z',
  }],
  summary: {
    has_data: true, phase: 'follicular', phase_label: 'Follicular', cycle_day: 9,
    cycle_length_used: 28, cycle_length_source: 'user_average', period_length_used: 5,
    last_period_start: '2026-10-14', next_period_start: '2026-11-11',
    days_until_next_period: 20, estimated_ovulation_day: 14, irregular: false,
    variation_days: 1, confidence: 'medium', detail: 'An estimate from your logged periods.',
    disclaimer: 'Not medical advice.',
  },
};

const screenStatus = {
  username: 'alex', day: '2026-10-22', rules: { daily_limit_min: 120 },
  can_manage: false, protected: true, limit_min: 120, used_min: 75, bonus_min: 0,
  remaining_min: 45, bedtime_active: false, school_active: false, paused: false,
  locked: false, reason: null, until: null, resets_at: '2026-10-23T00:00:00Z',
  week: {
    days_reported: 7, total_min: 525, daily_avg_min: 75,
    days: Array.from({ length: 7 }, (_, index) => ({
      day: `2026-10-${16 + index}`,
      minutes: 60 + index * 5,
    })),
    top_apps: [{ package: 'com.example.video', minutes: 210 }],
  },
  blocked_apps: [],
};

const challenges = {
  week_start: '2026-10-19', week_end: '2026-10-25', can_create: true,
  kinds: [{ kind: 'water_days', title: 'Water goal days', unit: 'days', detail: 'Days you reach your goal', taken: false }],
  challenges: [{
    id: 1, kind: 'sleep_nights', title: 'Good sleep nights', unit: 'nights',
    detail: 'Nights at your need', week_start: '2026-10-19', week_end: '2026-10-25',
    target_days: 5, created_by: 'alex', joined: true,
    leaderboard: [
      { user_id: 'alex', count: 3, days: [], reached: false, guideline_goal: false },
      { user_id: 'sam', count: 4, days: [], reached: false, guideline_goal: false },
    ],
  }],
};

function renderDetail(metric: string, entries = [`/fitness/${metric}`]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
        <Routes>
          <Route path="/fitness" element={<div data-testid="dashboard-stub" />} />
          <Route path="/fitness/:metric" element={<HealthMetricDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getDailySteps).mockResolvedValue({
    user_id: 'alex', daily_steps: { '2026-10-22': 7400 }, today: 7400,
    goal: 10000, sources: { phone: 7400 },
  } as never);
  vi.mocked(api.getStepRanges).mockImplementation((async (_user: string, range: string) => stepRanges(range)) as never);
  vi.mocked(api.getHealthSummary).mockResolvedValue(summary as never);
  vi.mocked(api.getHealthWeekly).mockResolvedValue({ averages: {}, days_logged: 0, changes: [], days: [] } as never);
  vi.mocked(api.getSleep).mockResolvedValue({ user_id: 'alex', sessions: [] } as never);
  vi.mocked(api.getFoodEntries).mockResolvedValue({ user_id: 'alex', entries: [] } as never);
  vi.mocked(api.getNutritionHistory).mockResolvedValue({
    user_id: 'alex', start: '2025-10-22', end: '2026-10-22', days: [],
  } as never);
  vi.mocked(api.getHealthMetrics).mockResolvedValue({
    user_id: 'alex', metric: 'active_minutes', unit: 'min', days: 365, samples: [], latest: null,
  } as never);
  vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active as never);
  vi.mocked(api.getHealthFasting).mockResolvedValue({
    allowed: true, presets: [16], active: null, recent: [],
  } as never);
  vi.mocked(api.getHealthCycle).mockResolvedValue(cycle as never);
  vi.mocked(api.getScreenTimeStatus).mockResolvedValue(screenStatus as never);
  vi.mocked(api.getHealthChallenges).mockResolvedValue(challenges as never);
  vi.mocked(api.getTimeline).mockResolvedValue({
    user_id: 'alex', window_days: 30, day_count: 0, groups: [], total_events: 0, empty: true,
  } as never);
});

describe('every dashboard metric has a detail page', () => {
  const pages: Array<[string, string, string]> = [
    ['steps', 'steps-detail', 'steps-detail-total'],
    ['sleep', 'sleep-detail', 'sleep-detail-value'],
    ['rings', 'rings-detail', 'rings-detail-rings'],
    ['active_minutes', 'active-minutes-detail', 'active-minutes-detail-days'],
    ['nutrition', 'nutrition-detail', 'nutrition-detail-macros'],
    ['water', 'water-detail', 'water-detail-add'],
    ['fasting', 'fasting-detail', 'fasting-presets'],
    ['cycle', 'cycle-detail', 'cycle-detail-periods'],
    ['screen_time', 'screen-time-detail', 'screen-time-detail-controls'],
    ['family_challenge', 'family-challenge-detail', 'family-challenge-detail-list'],
  ];

  it.each(pages)('%s opens its own page with a header and a back button', async (metric, testId, partId) => {
    renderDetail(metric);
    expect(await screen.findByTestId(testId)).toBeInTheDocument();
    expect(screen.getByTestId('detail-header')).toBeInTheDocument();
    expect(screen.getByTestId('detail-back')).toBeInTheDocument();
    expect(await screen.findByTestId(partId)).toBeInTheDocument();
    expect(await screen.findByTestId('event-timeline')).toBeInTheDocument();
  });

  it('returns to the dashboard when Back is tapped', async () => {
    renderDetail('steps', ['/fitness', '/fitness/steps']);
    fireEvent.click(await screen.findByTestId('detail-back'));
    expect(await screen.findByTestId('dashboard-stub')).toBeInTheDocument();
  });

  it('switches the steps history range and asks the API for the new window', async () => {
    renderDetail('steps');
    expect(await screen.findByTestId('steps-detail-total')).toBeInTheDocument();
    expect(api.getStepRanges).toHaveBeenCalledWith('alex', 'W');

    fireEvent.click(screen.getByTestId('range-M'));

    await waitFor(() => expect(api.getStepRanges).toHaveBeenCalledWith('alex', 'M'));
    expect(await screen.findByTestId('steps-detail-history')).toBeInTheDocument();
  });

  it('shows an unknown metric as not found rather than a blank page', async () => {
    renderDetail('not_a_metric');
    expect(await screen.findByText(/does not exist/i)).toBeInTheDocument();
  });
});