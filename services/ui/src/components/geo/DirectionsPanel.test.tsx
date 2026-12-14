import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import DirectionsPanel from './DirectionsPanel';
import { api } from '../../services/api';
import type { DirectionsRoute } from '../../types/api';
import { formatRouteDistance, formatRouteDuration } from '../../lib/routeFormat';
import { routeBounds, routeFeatures, routeMidpoint } from '../../lib/routeLayer';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, api: { ...(actual.api as Record<string, unknown>), getRoute: vi.fn() } };
});

const getRoute = vi.mocked(api.getRoute);
const fast: DirectionsRoute = {
  duration_s: 17 * 60,
  distance_m: 16_400,
  summary: 'Red Mountain Freeway, North 7th Street',
  geometry: [[-111.94, 33.4255], [-112.0, 33.44], [-112.0741, 33.4484]],
  turns: 6,
  highway_m: 12_000,
  label: 'fastest',
  steps: [
    { text: 'Head east on East 5th Street', distance_m: 3, duration_s: 1, type: 'depart', modifier: '', location: [-111.94, 33.4255] },
    { text: 'Turn left onto South Mill Avenue', distance_m: 1408, duration_s: 120, type: 'turn', modifier: 'left', location: [-111.94, 33.4256] },
    {
      text: 'Merge left onto Red Mountain Freeway',
      distance_m: 4977,
      duration_s: 200,
      type: 'merge',
      modifier: 'slight left',
      location: [-111.97, 33.45],
      lanes: [
        { indications: ['left'], valid: true },
        { indications: ['left'], valid: true },
        { indications: ['straight'], valid: false },
      ],
    },
    { text: 'Arrive at your destination', distance_m: 0, duration_s: 0, type: 'arrive', modifier: '', location: [-112.0741, 33.4484] },
  ],
};
const other: DirectionsRoute = {
  ...fast,
  duration_s: 18 * 60,
  summary: 'West University Drive, Maricopa Freeway',
  turns: 3,
  highway_m: 0,
  label: null,
};
const you = { name: 'You', lat: 33.4255, lon: -111.94 };
const park = { name: 'Civic Space Park', lat: 33.4484, lon: -112.0741 };

const renderPanel = (props: Partial<Parameters<typeof DirectionsPanel>[0]> = {}) => {
  const handlers = { onModeChange: vi.fn(), onSelect: vi.fn(), onClose: vi.fn() };
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DirectionsPanel from={you} to={park} mode="driving" selected={0} {...handlers} {...props} />
    </QueryClientProvider>,
  );
  return handlers;
};

describe('DirectionsPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    getRoute.mockResolvedValue({ mode: 'driving', routes: [fast, other] });
  });

  it('leads with the arrival, and says what each route trades', async () => {
    const { onSelect } = renderPanel();
    expect(await screen.findByTestId('directions-summary')).toHaveTextContent('17 min');
    expect(screen.getByTestId('directions-summary')).toHaveTextContent('10 mi');
    expect(screen.getByTestId('directions-arrive')).toHaveTextContent(/^Arrive \d{1,2}:\d{2}/);
    expect(screen.getByText('Usual speeds, without live traffic')).toBeInTheDocument();
    // The fastest card says what it is; the alternative says what it trades.
    expect(screen.getByText('Highway most of the way')).toBeInTheDocument();
    expect(screen.getByText('+1 min, 3 fewer turns, no highway')).toBeInTheDocument();
    expect(getRoute).toHaveBeenCalledWith(you, park, 'driving', expect.anything());
    await userEvent.click(screen.getByRole('radio', { name: /18 min/ }));
    expect(onSelect).toHaveBeenCalledWith(1);
  });

  it('hides the turns behind a Steps button, with lane arrows where they are', async () => {
    renderPanel();
    expect(await screen.findByTestId('directions-summary')).toBeInTheDocument();
    expect(screen.queryByText('Turn left onto South Mill Avenue')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Steps' }));
    expect(screen.getByText('Turn left onto South Mill Avenue')).toBeInTheDocument();
    const lanes = screen.getByRole('img', { name: 'Use the 2 left lanes' });
    expect(lanes.querySelectorAll('svg')).toHaveLength(3);
  });

  it('says when the place is outside the map rather than drawing a wrong route', async () => {
    getRoute.mockResolvedValue({ mode: 'driving', routes: [], problem: 'outside_map' });
    renderPanel();
    expect(await screen.findByText(/outside the area our map covers/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open in another maps app/ })).toHaveAttribute('href', expect.stringContaining('travelmode=driving'));
  });

  it('asks nothing until your position is known', () => {
    renderPanel({ from: null });
    expect(screen.getByTestId('directions-status')).toHaveTextContent('Your position is not known');
    expect(getRoute).not.toHaveBeenCalled();
  });

  it('switches to walking', async () => {
    const { onModeChange } = renderPanel();
    await userEvent.click(screen.getByRole('radio', { name: 'Walk' }));
    expect(onModeChange).toHaveBeenCalledWith('walking');
  });

  it('starts the selected route only when the phone supplies a handler', async () => {
    const onStart = vi.fn();
    renderPanel({ onStart });
    const start = await screen.findByRole('button', { name: 'Start' });
    await userEvent.click(start);
    expect(onStart).toHaveBeenCalledWith(fast);
  });

  it('keeps the external hand-off without a Start button by default', async () => {
    renderPanel();
    await screen.findByTestId('directions-summary');
    expect(screen.queryByRole('button', { name: 'Start' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open in another maps app/ })).toBeInTheDocument();
  });
});

describe('route helpers', () => {
  it('reads distances in feet and miles, and times in minutes and hours', () => {
    expect(formatRouteDistance(30)).toBe('100 ft');
    expect(formatRouteDistance(1408)).toBe('0.9 mi');
    expect(formatRouteDistance(40_000)).toBe('25 mi');
    expect(formatRouteDuration(20)).toBe('1 min');
    expect(formatRouteDuration(3900)).toBe('1 h 5 min');
    expect(formatRouteDuration(7200)).toBe('2 h');
  });

  it('draws the chosen route last, with a dot where it ends', () => {
    const features = routeFeatures([fast, other], 0).features;
    expect(features.map((f) => f.properties.selected)).toEqual([0, 1, 1, 1]);
    expect(features[2].geometry).toEqual({ type: 'Point', coordinates: [-111.94, 33.4255] });
    expect(features[3]).toMatchObject({ properties: { end: 1 }, geometry: { type: 'Point', coordinates: [-112.0741, 33.4484] } });
    expect(routeBounds(fast)).toEqual([[-112.0741, 33.4255], [-111.94, 33.4484]]);
  });

  it('finds the middle of a route line for its duration label', () => {
    const middle = (points: [number, number][]) => routeMidpoint({ ...fast, geometry: points });
    expect(middle([[0, 0], [2, 0]])).toEqual([1, 0]);
    expect(middle([[0, 0], [1, 0], [2, 0]])).toEqual([1, 0]);
    // Halfway along the longer leg, not halfway through the points.
    expect(middle([[0, 0], [1, 0], [3, 0]])).toEqual([1.5, 0]);
    expect(middle([])).toBeNull();
  });
});
