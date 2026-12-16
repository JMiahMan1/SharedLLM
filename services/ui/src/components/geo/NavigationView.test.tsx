import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import NavigationView from './NavigationView';
import { api } from '../../services/api';
import { holdScreenOn } from '../../lib/keepAwake';
import type { DirectionsRoute, RouteStep } from '../../types/api';
import type { NavPosition } from '../../lib/navProgress';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, api: { ...(actual.api as Record<string, unknown>), getRoute: vi.fn() } };
});

vi.mock('../../lib/keepAwake', () => ({ holdScreenOn: vi.fn() }));

const getRoute = vi.mocked(api.getRoute);
const screenOn = vi.mocked(holdScreenOn);
const METRES_PER_DEGREE = Math.PI * 6_371_000 / 180;
const lonAt = (metres: number) => metres / METRES_PER_DEGREE;
const latAt = (metres: number) => metres / METRES_PER_DEGREE;

const step = (text: string, distance: number, type = 'turn', modifier = ''): RouteStep => ({
  text,
  distance_m: distance,
  duration_s: distance * 0.6,
  type,
  modifier,
  location: null,
});

const turnLeft = {
  ...step('Turn left onto Mill Avenue', 400, 'turn', 'left'),
  lanes: [
    { indications: ['left'], valid: true },
    { indications: ['left'], valid: true },
    { indications: ['straight'], valid: false },
  ],
};

const route: DirectionsRoute = {
  distance_m: 1000,
  duration_s: 600,
  summary: 'Test route',
  geometry: [[0, 0], [lonAt(1000), 0]],
  steps: [
    step('Head east', 300, 'depart'),
    turnLeft,
    step('Turn right onto Ash Avenue', 250, 'turn', 'right'),
    step('Arrive at Civic Space Park', 50, 'arrive'),
  ],
};

const destination = { name: 'Civic Space Park', lat: 0, lon: lonAt(1000) };
const positionAt = (along: number, north = 0, at = 1000): NavPosition => ({
  lat: latAt(north),
  lon: lonAt(along),
  accuracy: 5,
  speed: 4,
  heading: 90,
  at,
});

const speech = {
  getVoices: vi.fn(),
  speak: vi.fn(),
  cancel: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
};

class TestUtterance {
  text: string;
  constructor(text: string) {
    this.text = text;
  }
}

function renderView(initial: Partial<Parameters<typeof NavigationView>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const handlers = { onRouteChange: vi.fn(), onEnd: vi.fn() };
  const props: Parameters<typeof NavigationView>[0] = {
    route,
    destination,
    mode: 'driving',
    position: null,
    ...handlers,
    ...initial,
  };
  const view = (next: Parameters<typeof NavigationView>[0]) => (
    <QueryClientProvider client={client}>
      <NavigationView {...next} />
    </QueryClientProvider>
  );
  const utils = render(view(props));
  return {
    ...handlers,
    ...utils,
    update(next: Partial<Parameters<typeof NavigationView>[0]>) {
      Object.assign(props, next);
      utils.rerender(view(props));
    },
  };
}

describe('NavigationView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    screenOn.mockResolvedValue(null);
    getRoute.mockResolvedValue({ mode: 'driving', routes: [route] });
    speech.getVoices.mockReturnValue([{ name: 'Test voice' }]);
    Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: speech });
    vi.stubGlobal('SpeechSynthesisUtterance', TestUtterance);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('finds a location and shows the full trip before the first fix', async () => {
    const { onEnd } = renderView();
    expect(screen.getByText('Finding your location...')).toBeInTheDocument();
    expect(screen.getByTestId('nav-trip-summary')).toHaveTextContent('10 min, 0.6 mi, usual speeds without live traffic');
    expect(screen.getByTestId('nav-arrival')).toHaveTextContent(/\d{1,2}:\d{2}.* arrival/);
    expect(screenOn).toHaveBeenCalledOnce();
    await userEvent.click(screen.getByRole('button', { name: 'End' }));
    expect(onEnd).toHaveBeenCalledOnce();
  });

  it('renders the turn, Then lanes, remaining steps, and End', async () => {
    const { onEnd } = renderView({ position: positionAt(200) });
    // Progress is worked out a tick after the first draw, which shows the destination until then.
    await waitFor(() => expect(screen.getByTestId('nav-instruction')).toHaveTextContent('Turn left onto Mill Avenue'));
    expect(screen.getByTestId('nav-turn-distance')).toHaveTextContent('350 ft');
    expect(screen.getByTestId('nav-turn-arrow')).toHaveAttribute('data-direction', 'left');
    const then = screen.getByTestId('nav-then');
    expect(then).toHaveTextContent(/Then\s*Turn right onto Ash Avenue/);
    expect(within(then).getByRole('img', { name: 'Use the 2 left lanes' }).querySelectorAll('svg')).toHaveLength(3);
    expect(screen.getByTestId('nav-trip-summary')).toHaveTextContent('8 min, 0.5 mi');

    await userEvent.click(screen.getByRole('button', { name: 'All steps' }));
    const steps = screen.getByTestId('nav-all-steps');
    expect(within(steps).getByText('Turn left onto Mill Avenue')).toBeInTheDocument();
    expect(within(steps).getByText('Turn right onto Ash Avenue')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Close steps' }));
    expect(screen.queryByTestId('nav-all-steps')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'End' }));
    expect(onEnd).toHaveBeenCalledOnce();
  });

  it('re-routes after two off-route fixes using the current position and mode', async () => {
    let finish: ((answer: { mode: 'driving'; routes: DirectionsRoute[] }) => void) | undefined;
    getRoute.mockImplementation(() => new Promise((resolve) => {
      finish = resolve;
    }));
    const replacement = { ...route, summary: 'Replacement route' };
    const { onRouteChange, update } = renderView({ position: positionAt(400, 100, 1000) });
    await waitFor(() => expect(screen.getByTestId('nav-instruction')).toHaveTextContent('Turn right onto Ash Avenue'));
    expect(getRoute).not.toHaveBeenCalled();

    update({ position: positionAt(410, 100, 2000) });
    expect(await screen.findByText('Re-routing...')).toBeInTheDocument();
    expect(getRoute).toHaveBeenCalledOnce();
    expect(getRoute).toHaveBeenCalledWith(
      { name: 'You', lat: latAt(100), lon: lonAt(410) },
      destination,
      'driving',
      expect.anything(),
    );

    await act(async () => finish?.({ mode: 'driving', routes: [replacement] }));
    await waitFor(() => expect(onRouteChange).toHaveBeenCalledWith(replacement));
    await waitFor(() => expect(screen.queryByText('Re-routing...')).not.toBeInTheDocument());

    update({ position: positionAt(420, 100, 3000) });
    update({ position: positionAt(430, 100, 4000) });
    await act(async () => {});
    expect(getRoute).toHaveBeenCalledOnce();
  });

  it('re-routes after one fix has remained off route for eight seconds', async () => {
    vi.useFakeTimers();
    getRoute.mockImplementation(() => new Promise(() => {}));
    renderView({ position: positionAt(400, 100, 1000) });
    await act(async () => vi.advanceTimersByTime(0));
    expect(getRoute).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(7999));
    expect(getRoute).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(1));
    expect(getRoute).toHaveBeenCalledOnce();
    expect(screen.getByText('Re-routing...')).toBeInTheDocument();
  });

  it('shows arrival once, says it once, and automatically ends', async () => {
    vi.useFakeTimers();
    const { onEnd, update } = renderView({ position: positionAt(1000, 0, 1000) });
    await act(async () => vi.runOnlyPendingTimers());
    expect(screen.getByText('You have arrived')).toBeInTheDocument();
    expect(screen.getByText('Civic Space Park')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument();
    expect(speech.speak).toHaveBeenCalledOnce();
    expect(speech.speak.mock.calls[0][0].text).toBe('You have arrived at Civic Space Park');

    update({ position: positionAt(1000, 0, 2000) });
    await act(async () => vi.runOnlyPendingTimers());
    expect(speech.speak).toHaveBeenCalledOnce();
    await act(async () => vi.advanceTimersByTime(5000));
    expect(onEnd).toHaveBeenCalledOnce();
  });

  it('announces driving instructions at the far and near thresholds only once', async () => {
    const { update } = renderView({ position: positionAt(0, 0, 1000) });
    await waitFor(() => expect(speech.speak).toHaveBeenCalledOnce());
    expect(speech.speak.mock.calls[0][0].text).toBe('In 0.2 miles, Turn left onto Mill Avenue');

    update({ position: positionAt(0, 0, 2000) });
    await act(async () => {});
    expect(speech.speak).toHaveBeenCalledOnce();
    update({ position: positionAt(250, 0, 3000) });
    await waitFor(() => expect(speech.speak).toHaveBeenCalledTimes(2));
    expect(speech.speak.mock.calls[1][0].text).toBe('Turn left onto Mill Avenue');
    update({ position: positionAt(260, 0, 4000) });
    await act(async () => {});
    expect(speech.speak).toHaveBeenCalledTimes(2);
  });

  it('uses the walking thresholds', async () => {
    const { update } = renderView({ mode: 'walking', position: positionAt(250, 0, 1000) });
    await waitFor(() => expect(speech.speak).toHaveBeenCalledOnce());
    expect(speech.speak.mock.calls[0][0].text).toBe('In 150 feet, Turn left onto Mill Avenue');
    update({ position: positionAt(285, 0, 2000) });
    await waitFor(() => expect(speech.speak).toHaveBeenCalledTimes(2));
    expect(speech.speak.mock.calls[1][0].text).toBe('Turn left onto Mill Avenue');
  });

  it('is silent when muted and remembers the setting', async () => {
    window.localStorage.setItem('wander.nav.muted', 'true');
    renderView({ position: positionAt(0) });
    expect(await screen.findByTestId('nav-instruction')).toBeInTheDocument();
    expect(speech.speak).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Unmute voice' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('hides voice controls when no voice is available', () => {
    speech.getVoices.mockReturnValue([]);
    renderView();
    expect(screen.queryByRole('button', { name: 'Mute voice' })).not.toBeInTheDocument();
  });

  it('releases the screen hold on unmount', async () => {
    const release = vi.fn().mockResolvedValue(undefined);
    screenOn.mockResolvedValue({ how: 'wake-lock', release });
    const { unmount } = renderView();
    await waitFor(() => expect(screenOn).toHaveBeenCalledOnce());
    unmount();
    await waitFor(() => expect(release).toHaveBeenCalledOnce());
  });
});
