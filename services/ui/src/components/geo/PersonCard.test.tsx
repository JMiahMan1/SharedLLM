import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import PersonCard from './PersonCard';
import { api } from '../../services/api';
import { arrivalTime } from '../../lib/routeFormat';
import { localDay } from '../../lib/healthHub';
import type { FamilyMemberStatus } from '../../lib/familyCards';
import type { PersonWatch } from '../../types/api';

vi.mock('../../services/api', async (orig) => {
  const actual = (await orig()) as { api: Record<string, unknown> };
  return {
    api: {
      ...actual.api,
      getHeading: vi.fn(),
      getPersonDay: vi.fn(),
      getPersonWatches: vi.fn(),
      addPersonWatch: vi.fn(),
      removePersonWatch: vi.fn(),
      openTalkConversation: vi.fn(),
    },
  };
});

const PLACES = [
  { id: 'zone.home', name: 'Home', lat: 39.7392, lon: -104.9903, radius: 120, important: true, notify: [] },
  { id: 'zone.school', name: 'Riverside Park', lat: 39.7484, lon: -104.9998, radius: 200, important: true, notify: [] },
];

const member = (over: Partial<FamilyMemberStatus> = {}): FamilyMemberStatus => ({
  id: 'user.jordan',
  name: 'Jordan',
  zone: 'Home',
  isMoving: false,
  speedMph: 0,
  battery: 91,
  source: 'app',
  activity: 'still',
  lastUpdated: new Date(Date.now() - 120_000).toISOString(),
  lat: 39.7392,
  lon: -104.9903,
  ...over,
});

const watch = (over: Partial<PersonWatch>): PersonWatch => ({
  id: 'w1',
  person: 'jordan',
  zone: 'zone.home',
  zone_name: 'Home',
  on: 'arrive',
  by: null,
  created_at: 1,
  ...over,
});

/** Epoch seconds for a household time on a fixed day, like the server keeps. */
const t = (h: number, m = 0) => Math.floor(new Date(2026, 8, 30, h, m).getTime() / 1000);

function RouterLocation() {
  const location = useLocation();
  return <div data-testid="router-location">{`${location.pathname}${location.search}`}</div>;
}

const renderCard = (props: { member?: FamilyMemberStatus; onDirections?: () => void; onClose?: () => void; onMeet?: () => void } = {}) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <PersonCard
          member={props.member ?? member()}
          username="jordan"
          places={PLACES}
          onClose={props.onClose ?? vi.fn()}
          onDirections={props.onDirections ?? vi.fn()}
          onMeet={props.onMeet}
        />
        <RouterLocation />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('PersonCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getHeading).mockResolvedValue({ heading_to: null } as never);
    vi.mocked(api.getPersonDay).mockResolvedValue({
      user: 'jordan',
      day: localDay(),
      points: [],
      stops: [],
      timeline: [],
    } as never);
    vi.mocked(api.getPersonWatches).mockResolvedValue({ watches: [] } as never);
    vi.mocked(api.addPersonWatch).mockResolvedValue({ watch: watch({ id: 'w9' }) } as never);
    vi.mocked(api.removePersonWatch).mockResolvedValue({ removed: 'w1' } as never);
    vi.mocked(api.openTalkConversation).mockResolvedValue({
      status: 'SUCCESS',
      message: 'Opened',
      service: 'talk_open',
      detail: { conversation: { token: 'room-jordan' } },
    } as never);
  });

  it('shows the header: name, how fresh, the activity in words and the battery', async () => {
    renderCard();
    expect(await screen.findByTestId('person-card-name')).toHaveTextContent('Jordan');
    const status = screen.getByTestId('person-card-status');
    expect(status).toHaveTextContent('Updated 2 min ago');
    expect(status).toHaveTextContent('Stationary');
    expect(status).toHaveTextContent('91%');
    // A person's coordinates are never printed as text.
    expect(status.textContent).not.toMatch(/\d+\.\d+/);
  });

  it('says not reporting when the member has no fresh fix', async () => {
    renderCard({ member: member({ lastUpdated: undefined, battery: null }) });
    const status = await screen.findByTestId('person-card-status');
    expect(status).toHaveTextContent('Not reporting');
    expect(status.textContent).not.toContain('%');
  });

  it('shows the heading block when they are on the way', async () => {
    vi.mocked(api.getHeading).mockResolvedValue({
      heading_to: { name: 'Home', id: 'zone.home' },
      eta_s: 720,
    } as never);
    const expected = arrivalTime(720, Date.now());
    renderCard();
    expect(await screen.findByText('Heading home')).toBeInTheDocument();
    expect(screen.getByText(`Arrives about ${expected}`)).toBeInTheDocument();
    expect(screen.getByText('12 min left')).toBeInTheDocument();
    expect(api.getHeading).toHaveBeenCalledWith('jordan');
  });

  it('names another place in the heading block', async () => {
    vi.mocked(api.getHeading).mockResolvedValue({
      heading_to: { name: 'Work', id: 'zone.work' },
      eta_s: 600,
    } as never);
    renderCard();
    expect(await screen.findByText('Heading to Work')).toBeInTheDocument();
  });

  it('shows nothing about heading when they are not on the way', async () => {
    renderCard();
    await waitFor(() => expect(api.getHeading).toHaveBeenCalled());
    expect(screen.queryByTestId('person-heading')).toBeNull();
  });

  it("chips reflect this person's waiting watches, not anyone else's", async () => {
    vi.mocked(api.getPersonWatches).mockResolvedValue({
      watches: [
        watch({ id: 'w1', on: 'arrive', zone: 'zone.home', zone_name: 'Home' }),
        watch({ id: 'w2', on: 'leave', zone: 'zone.school', zone_name: 'Riverside Park' }),
        watch({ id: 'w3', on: 'not_there_by', zone: 'zone.school', zone_name: 'Riverside Park', by: '16:30' }),
        watch({ id: 'w4', person: 'robin', on: 'arrive', zone: 'zone.home', zone_name: 'Home' }),
      ],
    } as never);
    renderCard({ member: member({ zone: 'Riverside Park' }) });
    await screen.findByTestId('watch-chip-gets-home');
    await waitFor(() =>
      expect(screen.getByTestId('watch-chip-gets-home')).toHaveAttribute('aria-pressed', 'true'),
    );
    const leaves = screen.getByTestId('watch-chip-leaves');
    expect(leaves).toHaveAttribute('aria-pressed', 'true');
    expect(leaves).toHaveTextContent('Leaves Riverside Park');
    await waitFor(() =>
      expect(screen.getByTestId('watch-chip-not-there')).toHaveTextContent("Isn't at Riverside Park by 4:30 PM"),
    );
    // Only this person's watches count: three chips, one each.
    expect(screen.getAllByRole('button', { name: /Gets home|Leaves|Isn't at/ })).toHaveLength(3);
  });

  it('tapping a waiting chip removes that watch', async () => {
    vi.mocked(api.getPersonWatches).mockResolvedValue({
      watches: [watch({ id: 'w1', on: 'arrive', zone: 'zone.home', zone_name: 'Home' })],
    } as never);
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('watch-chip-gets-home'));
    await waitFor(() => expect(api.removePersonWatch).toHaveBeenCalledWith('w1'));
    expect(api.addPersonWatch).not.toHaveBeenCalled();
  });

  it('tapping a chip without a watch adds one', async () => {
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('watch-chip-gets-home'));
    await waitFor(() =>
      expect(api.addPersonWatch).toHaveBeenCalledWith({ person: 'jordan', zone: 'zone.home', on: 'arrive' }),
    );
    await user.click(screen.getByTestId('watch-chip-leaves'));
    await waitFor(() =>
      expect(api.addPersonWatch).toHaveBeenCalledWith({ person: 'jordan', zone: 'zone.home', on: 'leave' }),
    );
  });

  it('the "isn\'t at ... by ..." form adds a watch with a place and a time', async () => {
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('watch-chip-not-there'));
    const form = screen.getByTestId('watch-form');
    expect(form).toBeInTheDocument();
    await user.selectOptions(screen.getByTestId('watch-form-place'), 'zone.school');
    fireEvent.change(screen.getByTestId('watch-form-time'), { target: { value: '16:30' } });
    await user.click(screen.getByRole('button', { name: 'Set watch' }));
    await waitFor(() =>
      expect(api.addPersonWatch).toHaveBeenCalledWith({
        person: 'jordan',
        zone: 'zone.school',
        on: 'not_there_by',
        by: '16:30',
      }),
    );
    await waitFor(() => expect(screen.queryByTestId('watch-form')).toBeNull());
  });

  it('a failed watch change says so quietly', async () => {
    vi.mocked(api.addPersonWatch).mockRejectedValue(
      Object.assign(new Error('no'), { response: { data: { detail: "That place is not one of the family's places" } } }),
    );
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('watch-chip-gets-home'));
    expect(await screen.findByText("That place is not one of the family's places")).toBeInTheDocument();
  });

  it('lists today as rows, newest first, arrivals and departures, at most six', async () => {
    vi.mocked(api.getPersonDay).mockResolvedValue({
      user: 'jordan',
      day: localDay(),
      points: [],
      stops: [
        { lat: 39.74, lon: -104.99, since: t(6), until: t(6, 30), fixes: 10, place: 'Home' },
        { lat: 39.75, lon: -105.0, since: t(8, 30), until: t(15), fixes: 40, place: 'Riverside Park' },
        { lat: 39.73, lon: -104.98, since: t(15, 10), until: t(15, 40), fixes: 5, place: null },
      ],
      timeline: [],
    } as never);
    renderCard();
    await waitFor(() => expect(screen.getAllByTestId('person-today-row')).toHaveLength(6));
    const rows = screen.getAllByTestId('person-today-row');
    expect(rows).toHaveLength(6);
    expect(rows[0]).toHaveTextContent('Left somewhere');
    expect(rows[0]).toHaveTextContent('3:40 PM');
    expect(rows[1]).toHaveTextContent('Arrived at somewhere');
    expect(rows[2]).toHaveTextContent('Left Riverside Park');
    expect(rows[3]).toHaveTextContent('Arrived at Riverside Park');
    expect(rows[4]).toHaveTextContent('Left Home');
    expect(rows[5]).toHaveTextContent('Arrived at Home');
    expect(api.getPersonDay).toHaveBeenCalledWith('jordan', localDay());
    // The whole day lives on the member page's location section.
    expect(screen.getByTestId('person-today-whole-day')).toHaveAttribute(
      'href',
      '/family/member/jordan?section=location',
    );
  });

  it('does not say they left the place they are still at', async () => {
    // The newest stop ends at their latest fix while they are still there.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(t(15, 45) * 1000));
    try {
      vi.mocked(api.getPersonDay).mockResolvedValue({
        user: 'jordan',
        day: localDay(),
        points: [],
        stops: [
          { lat: 39.74, lon: -104.99, since: t(6), until: t(8), fixes: 10, place: 'Home' },
          { lat: 39.75, lon: -105.0, since: t(8, 30), until: t(15, 40), fixes: 40, place: 'Riverside Park' },
        ],
        timeline: [],
      } as never);
      renderCard();
      await waitFor(() => expect(screen.getAllByTestId('person-today-row')).toHaveLength(3));
      const rows = screen.getAllByTestId('person-today-row');
      expect(rows[0]).toHaveTextContent('Arrived at Riverside Park');
      expect(rows[1]).toHaveTextContent('Left Home');
      expect(screen.queryByText('Left Riverside Park')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('says quietly when there are no stops today', async () => {
    renderCard();
    expect(await screen.findByText('No stops recorded today yet.')).toBeInTheDocument();
  });

  it('shows quiet error lines for failed requests', async () => {
    vi.mocked(api.getHeading).mockRejectedValue(new Error('heading down'));
    vi.mocked(api.getPersonDay).mockRejectedValue(
      Object.assign(new Error('no'), { response: { data: { detail: 'Their day is not shared with you.' } } }),
    );
    vi.mocked(api.getPersonWatches).mockRejectedValue(
      Object.assign(new Error('no'), { response: { data: { detail: 'Redis unavailable' } } }),
    );
    renderCard();
    expect(await screen.findByText(/Could not load where they are headed/)).toBeInTheDocument();
    expect(await screen.findByText(/Could not load their day/)).toBeInTheDocument();
    expect(await screen.findByText(/Could not load your watches/)).toBeInTheDocument();
  });

  it('the close button closes the card', async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    renderCard({ onClose });
    await user.click(await screen.findByTestId('person-card-close'));
    expect(onClose).toHaveBeenCalled();
  });

  it('offers meet when an onMeet handler is given, and hides it otherwise', async () => {
    const onMeet = vi.fn();
    const user = userEvent.setup();
    const { unmount } = renderCard({ onMeet });
    await user.click(await screen.findByTestId('person-card-meet'));
    expect(onMeet).toHaveBeenCalled();
    unmount();
    renderCard();
    expect(screen.queryByTestId('person-card-meet')).not.toBeInTheDocument();
  });

  it('offers directions when the position is known', async () => {
    const onDirections = vi.fn();
    const user = userEvent.setup();
    renderCard({ onDirections });
    await user.click(await screen.findByTestId('person-card-directions'));
    expect(onDirections).toHaveBeenCalled();
  });

  it('opens a direct chat with the person', async () => {
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('person-card-message'));
    await waitFor(() => expect(api.openTalkConversation).toHaveBeenCalledWith({ target_user: 'jordan' }));
    expect(await screen.findByTestId('router-location')).toHaveTextContent('/family?chat=room-jordan');
  });

  it('says quietly when a direct chat cannot be opened', async () => {
    vi.mocked(api.openTalkConversation).mockRejectedValue(new Error('Talk is unavailable'));
    const user = userEvent.setup();
    renderCard();
    await user.click(await screen.findByTestId('person-card-message'));
    expect(await screen.findByText('Talk is unavailable')).toBeInTheDocument();
    expect(screen.getByTestId('router-location')).toHaveTextContent(/^\/$/);
  });
});
