import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import MeetupPanel from './MeetupPanel';
import { api } from '../../services/api';
import type { MeetupResponse } from '../../types/api';

vi.mock('../../services/api', async (orig) => {
  const actual = (await orig()) as { api: Record<string, unknown> };
  return {
    api: {
      ...actual.api,
      getMeetup: vi.fn(),
    },
  };
});

const MEMBERS = [
  { username: 'jordan', name: 'Jordan Rivers' },
  { username: 'robin', name: 'Robin Rivers' },
];

const PLACES: MeetupResponse = {
  mode: 'driving',
  people: ['jordan', 'parent'],
  skipped: [],
  places: [
    { name: 'Home', lat: 39.7392, lon: -104.9903, max_s: 840, per_person: { jordan: 840, parent: 540 } },
    { name: 'School', lat: 39.7484, lon: -104.9998, max_s: 1200, per_person: { jordan: 1200, parent: 300 } },
  ],
};

const renderPanel = (props: Partial<Parameters<typeof MeetupPanel>[0]> = {}) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MeetupPanel
        currentUsername="parent"
        members={MEMBERS}
        onClose={vi.fn()}
        onDirections={vi.fn()}
        selected={props.selected ?? null}
        onSelect={props.onSelect ?? vi.fn()}
        {...props}
      />
    </QueryClientProvider>,
  );

describe('MeetupPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMeetup).mockResolvedValue(PLACES as never);
  });

  it('holds the request until at least 2 people are chosen', async () => {
    renderPanel();
    expect(screen.getByText('Pick at least 2 people')).toBeInTheDocument();
    expect(api.getMeetup).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId('meetup-chip-jordan'));
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalled());
  });

  it('sends the chosen people and mode to getMeetup', async () => {
    renderPanel({ focusUsername: 'jordan' });
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalledWith('jordan,parent', 'driving'));
    await userEvent.click(screen.getByRole('radio', { name: /walk/i }));
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalledWith('jordan,parent', 'walking'));
  });

  it('shows each place with per-person times and a Fairest tag on the first', async () => {
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('Home')).toBeInTheDocument();
    expect(screen.getByText('Everyone there in about 14 min')).toBeInTheDocument();
    expect(screen.getByText('You 9 min, Jordan 14 min')).toBeInTheDocument();
    expect(screen.getByText('Fairest')).toBeInTheDocument();
    expect(screen.getByText('School')).toBeInTheDocument();
  });

  it('shows one quiet line per skipped person', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({
      ...PLACES,
      people: ['parent', 'jordan'],
      skipped: [
        { user_id: 'robin', reason: 'stale' },
        { user_id: 'taylor', reason: 'not_shared' },
      ],
    } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText("Robin's location is too old to use")).toBeInTheDocument();
    expect(screen.getByText('taylor is not sharing location with you')).toBeInTheDocument();
  });

  it('shows the empty state when no saved place works', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({ ...PLACES, places: [] } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('None of your saved places work for everyone. Save a place on the map to use it here.')).toBeInTheDocument();
  });

  it('shows the not-enough-people message on a 400', async () => {
    vi.mocked(api.getMeetup).mockRejectedValue({ response: { status: 400 } } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('Not enough people have a recent location')).toBeInTheDocument();
  });

  it('shows a generic error with a Retry button otherwise', async () => {
    vi.mocked(api.getMeetup).mockRejectedValue(new Error('boom') as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('Could not work out meeting places right now')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalledTimes(2));
  });

  it('selects a row and hands the place to directions', async () => {
    const onSelect = vi.fn();
    const onDirections = vi.fn();
    const selected = { value: null as number | null };
    const { rerender } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MeetupPanel
          currentUsername="parent"
          members={MEMBERS}
          focusUsername="jordan"
          onClose={vi.fn()}
          onDirections={onDirections}
          selected={null}
          onSelect={(i) => {
            onSelect(i);
            selected.value = i;
          }}
        />
      </QueryClientProvider>,
    );
    const row = await screen.findByTestId('meetup-place-1');
    await userEvent.click(row);
    expect(onSelect).toHaveBeenCalledWith(1);
    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MeetupPanel
          currentUsername="parent"
          members={MEMBERS}
          focusUsername="jordan"
          onClose={vi.fn()}
          onDirections={onDirections}
          selected={1}
          onSelect={onSelect}
        />
      </QueryClientProvider>,
    );
    await userEvent.click(screen.getByTestId('meetup-directions'));
    expect(onDirections).toHaveBeenCalledWith({ name: 'School', lat: 39.7484, lon: -104.9998 });
  });
});
