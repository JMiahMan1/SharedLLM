import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import CycleDetail from '../components/health/CycleDetail';
import { api } from '../services/api';

vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({ user: { username: 'alex' } }),
}));

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getHealthCycle: vi.fn(),
      getHealthSummary: vi.fn(),
      getHealthWeekly: vi.fn(),
      getFamilyDirectory: vi.fn(),
      getHealthShares: vi.fn(),
      getBelovedCycleSupportStatus: vi.fn(),
      getBelovedCycleSupport: vi.fn(),
      setBelovedCycleSupportStatus: vi.fn(),
      addCalendarEvent: vi.fn(),
      updateHealthCycleSettings: vi.fn(),
      addHealthCyclePeriod: vi.fn(),
      deleteHealthCyclePeriod: vi.fn(),
      saveHealthCycleLog: vi.fn(),
      deleteHealthCycleLog: vi.fn(),
      updateHealthShare: vi.fn(),
      getTimeline: vi.fn(),
    },
  };
});

const getHealthCycle = vi.mocked(api.getHealthCycle);
const getFamilyDirectory = vi.mocked(api.getFamilyDirectory);
const getHealthShares = vi.mocked(api.getHealthShares);
const getBelovedCycleSupportStatus = vi.mocked(api.getBelovedCycleSupportStatus);

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/fitness/cycle']}>
        <Routes>
          <Route path="/fitness/:metric" element={<CycleDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const baseState = {
  applicable: true,
  enabled: true,
  is_minor: false,
  age_band: 'adult',
  age_known: true,
  average_cycle_length: 28,
  average_period_length: 5,
  guardian_username: null,
  show_fertile_window: false,
  summary: {
    has_data: true,
    phase: 'luteal',
    phase_label: 'Luteal',
    cycle_day: 22,
    cycle_length_used: 28,
    cycle_length_source: 'observed',
    period_length_used: 5,
    last_period_start: '2026-10-01',
    next_period_start: '2026-10-29',
    days_until_next_period: 7,
    estimated_ovulation_day: null,
    irregular: false,
    variation_days: 1,
    confidence: 'medium',
    detail: 'Cycle day 22 of an estimated 28-day cycle.',
    disclaimer: 'Estimates only, based on logged dates.',
  },
  guidance: {
    phase: 'luteal',
    title: 'Luteal',
    teen: false,
    age_band: 'adult',
    disclaimer: 'This is general health information, not a diagnosis. See a clinician for medical concerns.',
    sections: [
      { key: 'energy_exercise', label: 'Energy and exercise', items: [{ text: 'Take it easy.', confidence: 'may_help' }] },
      { key: 'sleep_hydration', label: 'Sleep and hydration', items: [{ text: 'Sleep matters.', confidence: 'well_supported' }] },
      { key: 'food_suggestions', label: 'Food suggestions', items: [{ text: 'Magnesium foods.', confidence: 'may_help', links: [{ label: 'Nutrition logging', href: '/fitness/nutrition' }, { label: 'Recipes', href: '/recipes?q=magnesium' }] }] },
      { key: 'symptoms_comfort', label: 'Common symptoms and comfort', items: [{ text: 'Warmth can help.', confidence: 'may_help' }] },
      { key: 'clinician', label: 'When to see a clinician', items: [{ text: 'See a clinician if severe.', confidence: 'well_supported' }] },
    ],
  },
  periods: [
    { id: 2, start_day: '2026-10-01', end_day: '2026-10-05', flow: 'medium', note: '', source: 'manual', external_id: null, created_at: '2026-10-01T00:00:00Z' },
    { id: 1, start_day: '2026-09-03', end_day: '2026-09-07', flow: 'medium', note: '', source: 'manual', external_id: null, created_at: '2026-09-03T00:00:00Z' },
  ],
  logs: [],
};

describe('CycleTracker UI', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getFamilyDirectory.mockResolvedValue([]);
    getHealthShares.mockResolvedValue({ owner: 'alex', shares: [] });
    getBelovedCycleSupportStatus.mockResolvedValue({ available: false });
    vi.mocked(api.getHealthSummary).mockResolvedValue({} as never);
    vi.mocked(api.getHealthWeekly).mockResolvedValue({ averages: {}, days_logged: 0, changes: [], days: [] } as never);
  });

  it('hides cycle data when not applicable', async () => {
    getHealthCycle.mockResolvedValue({ ...baseState, applicable: false, enabled: false, summary: null, periods: [], logs: [], reason: 'Add your birth year in your profile to use cycle tracking.' } as never);
    renderPage();
    expect(await screen.findByTestId('cycle-detail-not-applicable')).toBeInTheDocument();
    expect(screen.queryByText('Luteal')).not.toBeInTheDocument();
  });

  it('renders cycle sub-page with guidance, calendar, and predictions', async () => {
    getHealthCycle.mockResolvedValue(baseState as never);
    renderPage();
    expect(await screen.findByTestId('cycle-today-summary')).toBeInTheDocument();
    expect(screen.getByTestId('cycle-guidance')).toBeInTheDocument();
    expect(screen.getByText('Health advice - Luteal')).toBeInTheDocument();
    expect(screen.getByText('Nutrition logging')).toBeInTheDocument();
    expect(screen.getByTestId('cycle-calendar')).toBeInTheDocument();
    expect(screen.getByTestId('cycle-predictions')).toBeInTheDocument();
  });

  it('shows teen guidance wording and hides fertile window for teen age band', async () => {
    getHealthCycle.mockResolvedValue({
      ...baseState,
      is_minor: true,
      age_band: 'teen_11_15',
      show_fertile_window: false,
      guidance: { ...baseState.guidance, teen: true, age_band: 'teen_11_15', title: 'Luteal' },
    } as never);
    renderPage();
    expect(await screen.findByText(/Teen-friendly/i)).toBeInTheDocument();
    expect(screen.queryByText(/Show fertile window estimate/i)).not.toBeInTheDocument();
  });

  it('adds the next period to the calendar', async () => {
    getHealthCycle.mockResolvedValue(baseState as never);
    vi.mocked(api.addCalendarEvent).mockResolvedValue({ status: 'SUCCESS', message: 'Added', service: 'calendar' } as never);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Add next period to calendar/i }));
    await waitFor(() => expect(api.addCalendarEvent).toHaveBeenCalledWith({
      summary: 'Period expected',
      start_time: '2026-10-29 9:00',
    }));
  });

  it('shows Beloved husband opt-in for wife in beloved couple', async () => {
    getBelovedCycleSupportStatus.mockResolvedValue({ available: true, role: 'mother', token: 't', opted_in: false });
    getHealthCycle.mockResolvedValue(baseState as never);
    renderPage();
    expect(await screen.findByTestId('cycle-beloved-support-optin')).toBeInTheDocument();
  });
});
