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
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalledWith('jordan,parent', 'driving', undefined, expect.anything(), undefined));
    await userEvent.click(screen.getByRole('radio', { name: /walk/i }));
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalledWith('jordan,parent', 'walking', undefined, expect.anything(), undefined));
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

  it('shows Saved places pressed and the four kinds unpressed', () => {
    renderPanel();
    expect(screen.getByTestId('meetup-kind-saved')).toHaveAttribute('aria-pressed', 'true');
    for (const kind of ['food', 'park', 'fuel', 'shop']) {
      expect(screen.getByTestId(`meetup-kind-${kind}`)).toHaveAttribute('aria-pressed', 'false');
    }
  });

  it('toggles kinds and passes them as the 5th getMeetup argument', async () => {
    renderPanel({ focusUsername: 'jordan' });
    await waitFor(() => expect(api.getMeetup).toHaveBeenCalled());
    await userEvent.click(screen.getByTestId('meetup-kind-food'));
    await waitFor(() => expect(api.getMeetup).toHaveBeenLastCalledWith('jordan,parent', 'driving', undefined, expect.anything(), ['food']));
    await userEvent.click(screen.getByTestId('meetup-kind-fuel'));
    await waitFor(() => expect(api.getMeetup).toHaveBeenLastCalledWith('jordan,parent', 'driving', undefined, expect.anything(), ['food', 'fuel']));
    expect(screen.getByTestId('meetup-kind-saved')).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(screen.getByTestId('meetup-kind-saved'));
    expect(screen.getByTestId('meetup-kind-saved')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('meetup-kind-food')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('meetup-kind-fuel')).toHaveAttribute('aria-pressed', 'false');
    // Saved places means no kinds filter (undefined); the initial call already used it.
    expect(api.getMeetup).toHaveBeenCalledWith('jordan,parent', 'driving', undefined, expect.anything(), undefined);
  });

  it('shows kind, brand, and address for a nearby place row', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({
      ...PLACES,
      places: [
        { name: 'Diner', lat: 1, lon: 2, max_s: 300, per_person: { jordan: 300, parent: 200 }, kind: 'food', brand: 'Chain', address: '1 Main St' },
      ],
    } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('Food - Chain - 1 Main St')).toBeInTheDocument();
  });

  it('shows fuel prices with diesel when provided', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({
      ...PLACES,
      fuel_prices: { source: 'EIA', regular: 3.259, diesel: 3.899 },
    } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByTestId('meetup-fuel-prices')).toHaveTextContent('Regular about $3.26, diesel about $3.90 (EIA)');
  });

  it('shows the unavailable text when nearby search is unavailable', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({
      ...PLACES,
      places: [],
      nearby_available: false,
    } as never);
    renderPanel({ focusUsername: 'jordan' });
    expect(await screen.findByText('Place search is unavailable right now. Try Saved places.')).toBeInTheDocument();
  });

  it('shows a kind-specific empty message when a kind was asked', async () => {
    vi.mocked(api.getMeetup).mockResolvedValue({ ...PLACES, places: [] } as never);
    renderPanel({ focusUsername: 'jordan' });
    await screen.findByText('None of your saved places work for everyone. Save a place on the map to use it here.');
    await userEvent.click(screen.getByTestId('meetup-kind-food'));
    expect(await screen.findByText('No food found between everyone.')).toBeInTheDocument();
  });
});
