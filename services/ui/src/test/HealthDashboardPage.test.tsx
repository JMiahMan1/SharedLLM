import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Health from '../pages/Health';
import { DEFAULT_DASHBOARD } from '../lib/healthDashboard';
import { api } from '../services/api';
import type { HealthProfile, HealthSummary } from '../types/api';

vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({
    user: { username: 'alex', display_name: 'Alex', family_role: 'parent', is_minor: false },
    token: 'test',
  }),
}));

vi.mock('../lib/healthHub', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/healthHub')>()),
  localDay: () => '2026-10-22',
}));

vi.mock('../lib/mealPlanStore', () => ({
  readMealPlan: vi.fn().mockResolvedValue({ plan: {}, exists: false }),
}));

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getHealthProfile: vi.fn(),
      updateHealthProfile: vi.fn(),
      getHealthSummary: vi.fn(),
      getHealthWeekly: vi.fn(),
      getDailySteps: vi.fn(),
      getHealthFamily: vi.fn(),
      getHealthActiveMinutes: vi.fn(),
      getHealthCycle: vi.fn(),
      getHealthChecks: vi.fn(),
      getHealthCheers: vi.fn(),
      getHealthGoals: vi.fn(),
      getHealthStreaks: vi.fn(),
      getHealthFasting: vi.fn(),
      getFastingTraditions: vi.fn(),
      getScreenTimeStatus: vi.fn(),
      getScreenTimeRequests: vi.fn(),
      getUsage: vi.fn(),
      getJarvisUse: vi.fn(),
      getHealthChallenges: vi.fn(),
      getMe: vi.fn(),
      getFamily: vi.fn(),
      getFamilyDirectory: vi.fn(),
      getTalkConversations: vi.fn(),
      getTimers: vi.fn(),
    },
  };
});

const metrics = {
  readiness: true, checkin: true, sleep: true, nutrition: true, water: true, steps: true,
  active_minutes: true, streaks: true, weekly_digest: true, family_challenge: true, cheers: true,
  lessons: true, coach: true, jarvis_use: true, fasting: true,
};

const profile: HealthProfile = {
  user_id: 'alex', exists: true, display_name: 'Alex', birth_year: 1986, height_cm: 178, sex: 'male',
  activity_level: 'moderate', goal: 'maintain', units: 'imperial', kid_mode: false, kid_mode_locked: false,
  sleep_need_minutes: 480, water_goal_ml: 2400, weekly_active_minutes: 150, metrics,
  metric_catalog: Object.keys(metrics).map((key) => ({ key: key as keyof typeof metrics, label: key, default: true })),
  dashboard: DEFAULT_DASHBOARD.map((card) => ({ ...card, hidden: false })),
  dashboard_catalog: [],
  updated_at: '2026-10-22',
};

const summary: HealthSummary = {
  user_id: 'alex',
  day: '2026-10-22',
  profile,
  defaults_used: [],
  sleep: {
    last_night: {
      id: 1, user_id: 'alex', night: '2026-10-21', bedtime: '2026-10-21T22:40:00', wake_time: '2026-10-22T06:30:00',
      duration_minutes: 470, efficiency: 0.9, quality: 4, stages: {}, source: 'manual', external_id: null, note: '',
    },
    score: { score: 84, label: 'good', detail: 'Close to your need.', confidence: 'high', missing: [], components: {} },
    need_minutes: 480,
    history: [],
  },
  readiness: { score: 78, label: 'ready', detail: 'A normal day fits.', confidence: 'high', missing: [], components: {} },
  checkin: { id: 1, user_id: 'alex', day: '2026-10-22', energy: 4, mood: 4, soreness: 2, stress: 2, note: '', updated_at: '2026-10-22T07:00:00Z' },
  nutrition: {
    user_id: 'alex', day: '2026-10-22', entries_count: 2, logged: true,
    totals: { calories: 900, protein_g: 40, carbs_g: 100, fat_g: 30, fiber_g: 8 },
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

const dailySteps = {
  user_id: 'alex', daily_steps: { '2026-10-22': 7400 }, today: 7400, goal: 10000, sources: { phone: 7400 },
};

const active = {
  week_start: '2026-10-19', week_end: '2026-10-25', target_minutes: 150, total_minutes: 95, percent: 63,
  days: Array.from({ length: 7 }, (_, index) => ({ day: `2026-10-${19 + index}`, minutes: index < 4 ? 20 + index * 5 : null, sources: ['steps'] })),
  sources: ['steps'], estimate: true, notes: [], unavailable: [],
};

const challengeWeek = {
  week_start: '2026-10-19', week_end: '2026-10-25', can_create: true,
  kinds: [{ kind: 'water_days', title: 'Water goal days', unit: 'days', detail: 'Days you reach your goal', taken: false }],
  challenges: [{
    id: 1, kind: 'sleep_nights', title: 'Good sleep nights', unit: 'nights', detail: 'Nights at your need',
    week_start: '2026-10-19', week_end: '2026-10-25', target_days: 5, created_by: 'alex', joined: true,
    leaderboard: [
      { user_id: 'alex', count: 3, days: [], reached: false, guideline_goal: false },
      { user_id: 'sam', count: 4, days: [], reached: false, guideline_goal: false },
    ],
  }],
};

const cycle = {
  applicable: true, enabled: true, is_minor: false, average_cycle_length: 28, average_period_length: 5,
  guardian_username: null, periods: [], logs: [],
  summary: {
    phase: 'follicular', phase_label: 'Follicular', cycle_day: 9, cycle_length_used: 28, period_length_used: 5,
    last_period_start: '2026-10-14', next_period_start: '2026-11-11', days_until_next_period: 20,
    estimated_ovulation_day: 14, irregular: false, variation_days: 1, confidence: 'medium',
    detail: 'An estimate from your logged periods.', disclaimer: 'Not medical advice.',
  },
};

const fasting = {
  allowed: true,
  presets: [16],
  active: {
    id: 3, started_at: new Date(Date.now() - 3 * 3_600_000).toISOString(), ended_at: null, target_hours: 16,
    elapsed_minutes: 180, target_minutes: 960, percent: 19, remaining_minutes: 780, reached: false,
    elapsed_seconds: 10_800, remaining_seconds: 46_800, kind: 'time', kind_name: 'Time-restricted',
    ends_at: new Date(Date.now() + 13 * 3_600_000).toISOString(), days: null, day: null,
    intention: 'A friend in hospital', notify_shared: false, prayer_reminders: false,
  },
  recent: [],
};

const screenStatus = {
  username: 'alex', day: '2026-10-22', rules: { daily_limit_min: 120 }, can_manage: false, protected: true,
  limit_min: 120, used_min: 75, bonus_min: 0, remaining_min: 45, bedtime_active: false, school_active: false,
  paused: false, locked: false, reason: null, until: null, resets_at: '2026-10-23T00:00:00Z',
};

const streaks = {
  day: '2026-10-22', rule: 'One rest day a week keeps a streak.',
  habits: [
    { key: 'logging', title: 'Logging food', detail: 'A meal logged', current: 6, best: 21, rest_days: 1, today_done: true },
    { key: 'checkin', title: 'Check-in', detail: 'How you feel', current: 3, best: 9, rest_days: 0, today_done: true },
    { key: 'water_goal', title: 'Water goal', detail: 'Your goal reached', current: 0, best: 4, rest_days: 1, today_done: false },
    { key: 'sleep_logged', title: 'Sleep logged', detail: 'A night recorded', current: 14, best: 30, rest_days: 0, today_done: true },
  ],
};

const goals = {
  week_start: '2026-10-19', week_end: '2026-10-25', max_goals: 3,
  kinds: [{ kind: 'water_days', title: 'Water goal days', unit: 'days', detail: 'Days you reach your goal', taken: true }],
  goals: [{ id: 1, kind: 'water_days', title: 'Water goal days', unit: 'days', detail: 'Days you reach your goal', target_days: 5, count: 2, days: [], reached: false, guideline_goal: false }],
  suggestion: null,
};

const weekly = {
  start: '2026-10-16', end: '2026-10-22', metrics: ['sleep_minutes', 'water_ml'],
  days_logged: 6, averages: { sleep_minutes: 450, water_ml: 1900 }, last_week: { sleep_minutes: 430, water_ml: 1700 },
  best_sleep: { day: '2026-10-20', minutes: 490, score: 88 },
  changes: [], days: [],
};

function renderHealth() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/fitness']}>
        <Health />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function MetricRouteStub() {
  const { metric } = useParams();
  return <div data-testid="metric-route-stub">{metric}</div>;
}

function renderHealthWithRoutes() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/fitness']}>
        <Routes>
          <Route path="/fitness" element={<Health />} />
          <Route path="/fitness/:metric" element={<MetricRouteStub />} />
          <Route path="/cycle" element={<div data-testid="metric-route-stub">cycle</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getHealthProfile).mockResolvedValue(profile);
  vi.mocked(api.getHealthSummary).mockResolvedValue(summary);
  vi.mocked(api.getDailySteps).mockResolvedValue(dailySteps as never);
  vi.mocked(api.getHealthFamily).mockResolvedValue({
    viewer: 'alex', day: '2026-10-22',
    people: [{ user_id: 'sam', scopes: ['sleep'], sleep: { duration_minutes: 460, score: 80, label: 'Good', logged: true } }],
  } as never);
  vi.mocked(api.getHealthActiveMinutes).mockResolvedValue(active as never);
  vi.mocked(api.getHealthCycle).mockResolvedValue(cycle as never);
  vi.mocked(api.getHealthChallenges).mockResolvedValue(challengeWeek as never);
  vi.mocked(api.getHealthCheers).mockResolvedValue({
    day: '2026-10-22', kinds: [], can_cheer: ['sam'], received: [], sent: [],
  } as never);
  vi.mocked(api.getHealthGoals).mockResolvedValue(goals as never);
  vi.mocked(api.getHealthStreaks).mockResolvedValue(streaks as never);
  vi.mocked(api.getHealthWeekly).mockResolvedValue(weekly as never);
  vi.mocked(api.getHealthFasting).mockResolvedValue(fasting as never);
  vi.mocked(api.getFastingTraditions).mockRejectedValue(new Error('not needed'));
  vi.mocked(api.getScreenTimeStatus).mockResolvedValue(screenStatus as never);
  vi.mocked(api.getScreenTimeRequests).mockResolvedValue({ requests: [] });
  vi.mocked(api.getUsage).mockResolvedValue({
    status: 'SUCCESS',
    days: [{ day: '2026-10-22', millis: 3_600_000, first_use: null, last_use: null, sessions: 12, apps: [] }],
  } as never);
  vi.mocked(api.getJarvisUse).mockResolvedValue({
    status: 'SUCCESS', use: { days: 7, window_start: '2026-10-16', has_data: true, total: 4, top: [{ label: 'Weather', count: 4 }] },
  } as never);
  vi.mocked(api.getMe).mockResolvedValue({ username: 'alex', is_admin: false } as never);
  vi.mocked(api.getFamily).mockResolvedValue([{ username: 'kid', display_name: 'Kid', is_minor: true }] as never);
  vi.mocked(api.getFamilyDirectory).mockResolvedValue([] as never);
  vi.mocked(api.getTalkConversations).mockResolvedValue({ status: 'SUCCESS', detail: { conversations: [] } } as never);
  vi.mocked(api.getTimers).mockResolvedValue([] as never);
});

describe('the Health dashboard keeps the whole inventory reachable', () => {
  it('shows every metric card on Today', async () => {
    renderHealth();
    const today = await screen.findByTestId('dashboard-grid');
    for (const id of [
      'readiness-card', 'rings-card', 'steps-card', 'active-minutes-card', 'sleep-card',
      'nutrition-card', 'water-card', 'fasting-card', 'cycle-card', 'screen-time-card',
      'family-challenge', 'health-family-today', 'digital-wellbeing-card', 'streaks-card',
      'cheers-card', 'coach-card', 'micro-lesson', 'weekly-digest', 'jarvis-use-card',
    ]) {
      expect(await screen.findByTestId(id), `${id} is on Today`).toBeInTheDocument();
    }
    expect(today).toBeInTheDocument();
  });

  it('keeps the dashboard usable when family sharing has no people payload', async () => {
    vi.mocked(api.getHealthFamily).mockResolvedValue({ viewer: 'alex', day: '2026-10-22' } as never);
    renderHealth();
    expect(await screen.findByTestId('dashboard-grid')).toBeInTheDocument();
    expect(screen.queryByTestId('health-family-today')).not.toBeInTheDocument();
  });

  it('keeps the day actions, meal logging, sharing and the guardian link', async () => {
    renderHealth();
    expect(await screen.findByTestId('share-my-day')).toBeInTheDocument();
    expect(await screen.findByTestId('checkin-card')).toBeInTheDocument();
    expect(await screen.findByTestId('save-checkin')).toBeInTheDocument();
    expect(await screen.findByTestId('add-water-250')).toBeInTheDocument();
    expect(await screen.findByTestId('plan-workout')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /Open nutrition and meal logging/i })).toBeInTheDocument();
    expect(await screen.findByTestId('guardian-link')).toHaveAttribute('href', '/guardian');
  });

  it('keeps the Fitness, Sleep, Nutrition and Health tabs, and the cards behind them', async () => {
    renderHealth();
    for (const tab of ['fitness', 'sleep', 'nutrition', 'health'] as const) {
      expect(await screen.findByTestId(`health-tab-${tab}`)).toBeInTheDocument();
    }
    fireEvent.click(screen.getByTestId('health-tab-sleep'));
    expect(await screen.findByText('Log a night')).toBeInTheDocument();
  });

  it('taps every metric card through to its detail route', async () => {
    const routes: Array<[RegExp, string]> = [
      [/Open activity rings/i, 'rings'],
      [/Open step history/i, 'steps'],
      [/Open activity and workouts/i, 'active_minutes'],
      [/Open sleep/i, 'sleep'],
      [/Open nutrition and meal logging/i, 'nutrition'],
      [/Open food and water/i, 'water'],
      [/Open fasting/i, 'fasting'],
      [/Open cycle calendar/i, 'cycle'],
      [/Open screen time/i, 'screen_time'],
      [/Open family challenge/i, 'family_challenge'],
    ];
    for (const [label, route] of routes) {
      renderHealthWithRoutes();
      const button = await screen.findByRole('button', { name: label });
      fireEvent.click(button);
      expect(await screen.findByTestId('metric-route-stub'), `${route} opens from its card`).toHaveTextContent(route);
      cleanup();
    }
  });

  it('walks the design inventory and finds a home for every row', async () => {
    renderHealth();
    await screen.findByTestId('dashboard-grid');
    // Section 4 of docs/design/HEALTH_REDESIGN.md, grouped where several rows
    // share one card or one kept tab. Every row has somewhere to go: a card on
    // Today, a tab that keeps its old content, or the guardian link for the
    // parent controls that moved out of the old Today tab.
    const inventory: Array<[string, string]> = [
      ['readiness', 'readiness-card'],
      ['activity rings', 'rings-card'],
      ['steps', 'steps-card'],
      ['active minutes and heart points', 'active-minutes-card'],
      ['sleep', 'sleep-card'],
      ['food and macros', 'nutrition-card'],
      ['water', 'water-card'],
      ['fasting', 'fasting-card'],
      ['cycle', 'cycle-card'],
      ['screen time', 'screen-time-card'],
      ['family challenge', 'family-challenge'],
      ['shared with you', 'health-family-today'],
      ['digital wellbeing', 'digital-wellbeing-card'],
      ['streaks', 'streaks-card'],
      ['cheers', 'cheers-card'],
      ['coach', 'coach-card'],
      ['micro lessons', 'micro-lesson'],
      ['weekly digest', 'weekly-digest'],
      ['Jarvis use', 'jarvis-use-card'],
      ['share my day', 'share-my-day'],
      ['morning check-in', 'checkin-card'],
      ['meal logging and dinner tonight', 'health-tab-nutrition'],
      ['step charts, workouts, trends, achievements and the event timeline', 'health-tab-fitness'],
      ['logging and editing a night', 'health-tab-sleep'],
      ['profile, Health Connect and cycle settings', 'health-tab-health'],
      ['phone protection, earn time and family guardian', 'guardian-link'],
    ];
    for (const [feature, testId] of inventory) {
      expect(await screen.findByTestId(testId), `${feature} is reachable from Health`).toBeInTheDocument();
    }
  });

  it('renders the dashboard at phone, tablet and desktop widths in light and dark', async () => {
    const widths = [375, 412, 768, 1024, 1440];
    const themes = ['light', 'dark'] as const;
    for (const width of widths) {
      for (const theme of themes) {
        Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width });
        document.documentElement.setAttribute('data-theme-scheme', theme);
        renderHealth();
        const grid = await screen.findByTestId('dashboard-cards');
        // One column on phone and tablet portrait, two on tablet landscape, four on desktop.
        // The e2e sweep checks the real geometry and the absence of sideways scroll.
        expect(grid.className).toContain('grid-cols-1');
        expect(grid.className).toContain('lg:grid-cols-2');
        expect(grid.className).toContain('xl:grid-cols-4');
        expect(await screen.findByTestId('dashboard-card-readiness')).toBeInTheDocument();
        expect(document.documentElement.getAttribute('data-theme-scheme')).toBe(theme);
        cleanup();
      }
    }
    document.documentElement.removeAttribute('data-theme-scheme');
    Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 1024 });
  });
});
