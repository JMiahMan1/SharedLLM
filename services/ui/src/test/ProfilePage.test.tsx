import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { useState } from 'react';
import { http, HttpResponse } from 'msw';
import { AxiosError } from 'axios';
import { server } from './setup';
import { renderWithProviders } from './render';
import Profile from '../pages/Profile';
import { api } from '../services/api';
import PageErrorBoundary from '../components/layout/PageErrorBoundary';
import { errorReference } from '../lib/errorRef';

/**
 * The profile page and the shell around it. The page answers the gateway, so
 * every test says what the gateway says: a full profile, an answer that is not
 * a profile at all (the catch-all mock an empty array came from), an account
 * that is not there, and a refusal.
 */

const DIRECTORY = [
  { username: 'default', display_name: 'Shared/Default User', nextcloud_user: null, avatar: null, family_role: 'other' },
  { username: 'pat', display_name: 'Pat Example', nextcloud_user: null, avatar: null, family_role: 'adult_child' },
  { username: 'robin', display_name: 'Robin Longname-Example', nextcloud_user: null, avatar: null, family_role: 'teen' },
];

export const OWN_PROFILE = {
  username: 'default',
  own: true,
  person: { username: 'default', display_name: 'Shared/Default User' },
  cards: [
    {
      area: 'bible', state: 'ok',
      data: {
        streak_current: 4, streak_longest: 9, days_read: 12, chapters_read: 48, books_read: 1,
        reference: 'Psalm 23', achievements: ['Reader'], points: 120, quiz_today: { correct: 7, total: 10 },
        window: [{ day: '2026-05-09', count: 2 }, { day: '2026-05-10', count: 1 }],
      },
    },
    { area: 'activity', state: 'ok', data: { steps_today: 8000, steps_average: 7500, workout_count: 2, points: 30 } },
    {
      area: 'health', state: 'ok',
      data: { habits: [{ key: 'water', title: 'Drink water', current: 3, best: 7, today_done: true }], week: { days_logged: 5, averages: { sleep_minutes: 420 }, changes: [] } },
    },
    { area: 'garden', state: 'ok', data: { streak_current: 5, streak_longest: 5, care_logs: 9, achievements: [], points: 25 } },
    {
      area: 'recipes', state: 'ok',
      data: { times_cooked: 6, recipes_cooked: 3, ratings_given: 4, most_made: [{ id: 'r1', title: 'Tacos', made_by_me: 3, mine: 5, rating: 5 }], favourites: [] },
    },
    {
      area: 'games', state: 'ok',
      data: {
        best_score: 890, crowns: 2, podiums: 5, total_games: 10, bible_quiz_today: null,
        games: [{ slug: 'family-checkers', title: 'Family Checkers', collection: 'family', best: 1500, rank: 1, plays: 4 }],
      },
    },
    { area: 'jarvis_use', state: 'ok', data: { days: 30, total: 12, top: [{ label: 'Notes', count: 5 }, { label: 'Bible', count: 3 }] } },
  ],
  sharing: {
    areas: ['garden', 'recipes'],
    available: ['garden', 'recipes', 'jarvis_use'],
    activity_sharing: { enabled: true, audience: 'circle', share: ['totals'] },
    health_shares: [],
  },
};

/** The gateway answers: family directory plus whatever profile payload a test wants. */
function answerGateway(profile: unknown, options: { status?: number } = {}) {
  server.use(
    http.get('/api/users/family-directory', () => HttpResponse.json(DIRECTORY)),
    http.get('/api/profile/stats/me', () => (options.status
      ? new HttpResponse(null, { status: options.status })
      : HttpResponse.json(profile as Record<string, unknown>))),
  );
}

describe('Profile page', () => {
  beforeEach(() => {
    answerGateway(OWN_PROFILE);
  });

  it('shows one person across Jarvis: identity, every area, and what they share', async () => {
    renderWithProviders(<Profile />, { route: '/profile' });

    expect(await screen.findByRole('heading', { name: 'My profile' })).toBeTruthy();
    for (const area of ['bible', 'activity', 'health', 'garden', 'recipes', 'games', 'jarvis_use']) {
      expect(await screen.findByTestId(`profile-card-${area}`)).toBeTruthy();
    }
    // The identity leads: a way back to the sharing switches, and the strip of people.
    expect(screen.getByTestId('profile-edit-sharing')).toBeTruthy();
    expect(screen.getByTestId('profile-person-pat')).toBeTruthy();
    expect(screen.getByTestId('profile-person-robin')).toBeTruthy();
    // Numbers a person can act on, each one a link into the page that does it.
    expect(screen.getByTestId('profile-bible-streak')).toHaveProperty('tagName', 'A');
    expect(screen.getByTestId('profile-bible-streak').getAttribute('href')).toBe('/bible?tab=read&ref=Psalm%2023');
    expect(screen.getByTestId('profile-sharing')).toBeTruthy();
  });

  it('answers a payload that is not a profile with the recoverable state, not a crash', async () => {
    // The catch-all mock answered every /api call with []: without the guard
    // below that is TypeError -> ErrorBoundary -> the whole app gone.
    answerGateway([]);
    renderWithProviders(<Profile />, { route: '/profile' });

    const panel = await screen.findByTestId('profile-error');
    expect(panel.textContent).toContain('This profile could not load');
    expect(panel.textContent).toContain('Jarvis hit a problem showing this profile');
    // The shell is still there: the page header (and the app around it) survived.
    expect(screen.getByRole('heading', { name: 'My profile' })).toBeTruthy();
    // A way on, and something to quote in a report.
    expect(screen.getByTestId('profile-retry')).toBeTruthy();
    expect(screen.getByTestId('error-reference')).toBeTruthy();
  });

  it('says so plainly when the account is not there, or is not theirs to see', async () => {
    answerGateway({ detail: 'not found' }, { status: 404 });
    renderWithProviders(<Profile />, { route: '/profile' });
    expect(await screen.findByTestId('profile-not-found')).toHaveTextContent('No one in the family has that name.');

    answerGateway({ detail: 'forbidden' }, { status: 403 });
    renderWithProviders(<Profile />, { route: '/profile' });
    expect(await screen.findByTestId('profile-error')).toHaveTextContent('This profile is not yours to see');
  });

  it('treats a card the server half-sent as its empty state, not a crash', async () => {
    answerGateway({
      ...OWN_PROFILE,
      cards: [{ area: 'bible', state: 'ok', data: { streak_current: 4 } }],
    });
    renderWithProviders(<Profile />, { route: '/profile' });

    expect(await screen.findByTestId('profile-card-bible-empty')).toHaveTextContent('No reading recorded yet.');
    expect(screen.getByRole('heading', { name: 'My profile' })).toBeTruthy();
  });

  it('keeps the copy on screen when a refresh fails, and says it is old', async () => {
    renderWithProviders(<Profile />, { route: '/profile' });
    expect(await screen.findByTestId('profile-card-bible')).toBeTruthy();
    expect(screen.queryByTestId('profile-stale')).toBeNull();

    // The refresh this time fails, so the gateway answer is a 500 and React
    // Query keeps the copy it already read; the refresh succeeds.
    server.use(http.get('/api/profile/stats/me', () => new HttpResponse(null, { status: 500 })));
    fireEvent.click(screen.getByTestId('profile-refresh'));

    await waitFor(() => expect(screen.queryByTestId('profile-stale')).toBeTruthy());
    expect(screen.getByTestId('profile-stale')).toHaveTextContent('the copy it read before');
    expect(screen.getByTestId('profile-card-bible')).toBeTruthy();
  });

  it('names an offline connection as offline, so retry is the obvious move', async () => {
    // A request that never leaves the browser: no status, no response.
    vi.spyOn(api, 'getProfileStats').mockRejectedValue(new AxiosError('Network Error', 'ERR_NETWORK'));
    const online = navigator.onLine;
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true });
    try {
      renderWithProviders(<Profile />, { route: '/profile' });
      const panel = await screen.findByTestId('profile-error');
      expect(panel).toHaveTextContent('You are offline');
      expect(panel).toHaveTextContent('as soon as the connection does');
    } finally {
      Object.defineProperty(navigator, 'onLine', { value: online, configurable: true });
      vi.restoreAllMocks();
    }
  });
});

describe('PageErrorBoundary', () => {
  /** A screen that breaks when it is asked to, the way a page can mid-render. */
  function Screen() {
    const [broken, setBroken] = useState(false);
    if (broken) throw new Error('this screen just broke');
    return <button type="button" onClick={() => setBroken(true)}>break the screen</button>;
  }

  it('keeps the shell when a screen throws while drawing, and tries again', async () => {
    renderWithProviders(
      <div>
        <nav>the shell</nav>
        <PageErrorBoundary><Screen /></PageErrorBoundary>
      </div>,
      { route: '/profile' },
    );

    fireEvent.click(screen.getByText('break the screen'));
    expect(await screen.findByText('This screen could not be shown')).toBeTruthy();
    // The navigation around the broken screen is untouched.
    expect(screen.getByText('the shell')).toBeTruthy();
    // Something to quote in a report, and a way home.
    expect(screen.getByTestId('error-reference')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Go home' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('break the screen')).toBeTruthy();
    expect(screen.queryByText('This screen could not be shown')).toBeNull();
  });
});

describe('errorReference', () => {
  it('gives the same failure the same reference, and different failures different ones', () => {
    const first = errorReference(new Error('the profile never arrived'));
    const second = errorReference(new Error('the profile never arrived'));
    const other = errorReference(new Error('a different thing broke'));
    expect(first).toBe(second);
    expect(first).not.toBe(other);
    expect(first).toMatch(/^ref-[0-9a-z]{6}$/);
  });
});