import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import FamilyMeetings from './FamilyMeetings';
import { api } from '../../services/api';
import type { FamilyHouseholdMeeting } from '../../types/api';

let authUser = { username: 'kate' };
vi.mock('../../context/AuthContext', () => ({
  useAuth: () => ({ user: authUser }),
}));

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getFamilyHouseholdMeetings: vi.fn(),
      createFamilyHouseholdMeeting: vi.fn(),
      rsvpFamilyHouseholdMeeting: vi.fn(),
      cancelFamilyHouseholdMeeting: vi.fn(),
      getFamilyDirectory: vi.fn(),
    },
  };
});

const m = {
  meetings: vi.mocked(api.getFamilyHouseholdMeetings),
  createMeeting: vi.mocked(api.createFamilyHouseholdMeeting),
  rsvpMeeting: vi.mocked(api.rsvpFamilyHouseholdMeeting),
  cancelMeeting: vi.mocked(api.cancelFamilyHouseholdMeeting),
  directory: vi.mocked(api.getFamilyDirectory),
};

const meeting: FamilyHouseholdMeeting = {
  id: 'hm-1',
  organiser: 'alex',
  title: 'Family sync',
  agenda: 'Review the week',
  start_time: '2026-12-25T19:00:00-07:00',
  duration_minutes: 60,
  repeat_weekly_on: 'friday',
  invitees: ['kate', 'sam'],
  rsvp: {},
  status: 'scheduled',
  next_occurrence: '2026-12-25T19:00:00-07:00',
};

function renderIt() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={['/family?tab=games']}>
      <QueryClientProvider client={queryClient}>
        <FamilyMeetings />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  authUser = { username: 'kate' };
  vi.clearAllMocks();
  m.directory.mockResolvedValue([
    { username: 'kate', display_name: 'Kate', nextcloud_user: null, avatar: null },
    { username: 'sam', display_name: 'Sam', nextcloud_user: null, avatar: null },
    { username: 'alex', display_name: 'Alex', nextcloud_user: null, avatar: null },
  ]);
  m.meetings.mockResolvedValue({
    status: 'SUCCESS',
    message: 'Loaded 0 household meeting(s).',
    detail: { meetings: [] },
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('FamilyMeetings', () => {
  it('shows an empty state when there are no meetings', async () => {
    renderIt();
    expect(await screen.findByTestId('family-household-meetings')).toBeInTheDocument();
    expect(screen.getByText(/No household meetings yet/)).toBeInTheDocument();
  });

  it('lists upcoming meetings and lets an invited member RSVP', async () => {
    m.meetings.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 household meeting(s).',
      detail: { meetings: [meeting] },
    });
    renderIt();
    await screen.findByTestId('family-household-meeting-hm-1');
    expect(screen.getByText('Family sync')).toBeInTheDocument();
    expect(screen.getByText('Review the week')).toBeInTheDocument();
    // kate is the signed-in member and is invited but hasn't answered yet.
    expect(screen.getByTestId('family-household-meeting-join-hm-1')).toBeInTheDocument();
    expect(screen.getByTestId('family-household-meeting-decline-hm-1')).toBeInTheDocument();

    await fireEvent.click(screen.getByTestId('family-household-meeting-join-hm-1'));
    await waitFor(() => expect(m.rsvpMeeting).toHaveBeenCalledWith('hm-1', 'join'));
  });

  it('lets the organiser cancel a meeting', async () => {
    authUser = { username: 'alex' };
    m.meetings.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 household meeting(s).',
      detail: { meetings: [meeting] },
    });
    renderIt();
    await screen.findByTestId('family-household-meeting-hm-1');
    // alex is the organiser, so a cancel button shows; kate would not see it.
    expect(screen.getByTestId('family-household-meeting-cancel-hm-1')).toBeInTheDocument();

    await fireEvent.click(screen.getByTestId('family-household-meeting-cancel-hm-1'));
    await waitFor(() => expect(m.cancelMeeting).toHaveBeenCalledWith('hm-1'));
  });

  it('schedules a meeting through the sheet', async () => {
    m.createMeeting.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Scheduled Family sync for Fri Dec 25, 7:00 PM.',
      service: 'household_meetings',
    });
    renderIt();
    await fireEvent.click(screen.getByTestId('family-schedule-meeting-button'));

    const sheet = await screen.findByTestId('family-schedule-meeting-sheet');
    await fireEvent.change(within(sheet).getByTestId('family-meeting-title'), {
      target: { value: 'Chore review' },
    });
    await fireEvent.change(within(sheet).getByTestId('family-meeting-agenda'), {
      target: { value: 'Go through the chores list' },
    });
    await fireEvent.click(within(sheet).getByTestId('family-meeting-invite-sam'));

    await fireEvent.click(within(sheet).getByText('Schedule meeting'));
    await waitFor(() => expect(m.createMeeting).toHaveBeenCalled());
    const body = m.createMeeting.mock.calls[0][0];
    expect(body.title).toBe('Chore review');
    expect(body.agenda).toBe('Go through the chores list');
    expect(body.invitees).toContain('sam');
  });
});
