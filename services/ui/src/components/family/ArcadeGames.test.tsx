import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import toast from 'react-hot-toast';
import ArcadeGames from './ArcadeGames';
import { api } from '../../services/api';
import type { ArcadeGamesResponse, ArcadeHighscoresResponse, ArcadeScoreboardResponse, FamilyGamesResponse } from '../../types/api';
import type { ChatShortcutPluginInterface } from '../../plugins/chatShortcut';

function Where() {
  const location = useLocation();
  return <p data-testid="where">{`${location.pathname}${location.search}`}</p>;
}

vi.mock('react-hot-toast', () => ({ default: vi.fn() }));

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getArcadeGames: vi.fn(),
      rateArcadeGame: vi.fn(),
      getArcadeScoreboard: vi.fn(),
      getArcadeHighscores: vi.fn(),
      submitArcadeScore: vi.fn(),
    },
  };
});

const mockedGetArcadeGames = vi.mocked(api.getArcadeGames);
const mockedRateArcadeGame = vi.mocked(api.rateArcadeGame);
const mockedGetArcadeScoreboard = vi.mocked(api.getArcadeScoreboard);
const mockedGetArcadeHighscores = vi.mocked(api.getArcadeHighscores);
const mockedSubmitArcadeScore = vi.mocked(api.submitArcadeScore);

function renderShelf(url = '/', familyGames?: FamilyGamesResponse) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  if (familyGames) queryClient.setQueryData(['family-games'], familyGames);
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[url]}>
        <ArcadeGames />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

/** A stub Android plugin, so a shortcut button would render if there were one. */
function stubShortcutPlugin() {
  const plugin: ChatShortcutPluginInterface = {
    supported: vi.fn(async () => ({ supported: true })),
    pin: vi.fn(async () => ({ requested: true, updated: false })),
    pinIcon: vi.fn(async () => ({ requested: true, updated: false })),
    disable: vi.fn(async () => undefined),
  };
  window.__jarvisChatShortcutMock = plugin;
}

afterEach(() => {
  delete window.__jarvisChatShortcutMock;
});

const shelf: ArcadeGamesResponse = {
  success: true,
  arcade_available: true,
  play_base: 'https://games.example.com',
  featured_source: 'admin',
  featured: [
    {
      slug: 'space-invaders',
      title: 'Space Invaders',
      category: 'arcade',
      kind: 'playable',
      plays: 12,
      top_score: 900,
      rating: { count: 3, average: 4.67 },
      featured: true,
    },
  ],
  games: [
    {
      slug: 'space-invaders',
      title: 'Space Invaders',
      category: 'arcade',
      kind: 'playable',
      plays: 12,
      top_score: 900,
      rating: { count: 3, average: 4.67 },
      featured: true,
    },
    { slug: 'breakout', title: 'Breakout', category: 'classic', kind: 'code', plays: 0, rating: { count: 0, average: 0 } },
  ],
  count: 2,
};

const emptyFamilyShelf: FamilyGamesResponse = {
  success: true,
  arcade_available: true,
  play_base: 'https://games.example.com',
  is_admin: false,
  games: [],
  review: [],
  unpublished: [],
};

const scoreboard: ArcadeScoreboardResponse = {
  success: true,
  arcade_available: true,
  players: [
    {
      username: 'alex',
      display_name: 'Alex',
      initials: 'ALX',
      player_url: 'https://games.example.com/player/ALX',
      you: true,
      best_score: 62960,
      total_games: 20,
      games_scored: 9,
      submits: 15,
      podiums: 9,
      crowns: 9,
    },
    {
      username: 'sam',
      display_name: 'Sam',
      initials: 'SAM',
      player_url: 'https://games.example.com/player/SAM',
      you: false,
      best_score: 0,
      total_games: 20,
      games_scored: 0,
      submits: 0,
      podiums: 0,
      crowns: 0,
    },
  ],
};

const highscores: ArcadeHighscoresResponse = {
  success: true,
  arcade_available: true,
  players: [
    {
      player_id: 'alex',
      initials: 'ALX',
      best_score: 62960,
      total_games: 20,
      games_scored: 9,
      submits: 15,
      podiums: 9,
      crowns: 9,
      you: true,
    },
  ],
  games: [
    {
      slug: 'space-invaders',
      title: 'Space Invaders',
      scores: [
        { initials: 'ALX', score: 62960, at: '2026-10-20T12:00:00Z', player_id: 'alex' },
        { initials: 'SAM', score: 1200, at: '2026-10-20T12:05:00Z', player_id: 'sam' },
      ],
    },
  ],
};

describe('ArcadeGames', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedRateArcadeGame.mockResolvedValue({ success: true, rating: { count: 4, average: 4.5 } });
    mockedGetArcadeScoreboard.mockResolvedValue(scoreboard);
    mockedGetArcadeHighscores.mockResolvedValue(highscores);
    mockedSubmitArcadeScore.mockResolvedValue({ success: true, score: 1234, rank: 1 });
  });

  it('opens an arcade game named by a ?play deep link', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf('/family?tab=games&play=space-invaders');

    const frame = await screen.findByTestId('arcade-player-frame');
    expect(frame.getAttribute('src')).toBe('https://games.example.com/play/space-invaders?embed=1&player=ALX');
  });

  it('clears ?play from the address once the deep link has launched', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf('/family?tab=games&play=space-invaders');

    await screen.findByTestId('arcade-player-frame');
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/family?tab=games'));
  });

  it('clears an unavailable game deep link after both shelves have loaded', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf('/family?tab=games&play=missing-game&room=DOVE', emptyFamilyShelf);

    await screen.findByTestId('arcade-shelf');
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/family?tab=games'));
    expect(toast).toHaveBeenCalledWith('That game is not available right now.');
    expect(screen.queryByTestId('arcade-player-frame')).not.toBeInTheDocument();
  });

  it('keeps an unmatched deep link while the family shelf has not loaded', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf('/family?tab=games&play=missing-game&room=DOVE');

    await screen.findByTestId('arcade-shelf');
    expect(screen.getByTestId('where').textContent).toBe('/family?tab=games&play=missing-game&room=DOVE');
    expect(toast).not.toHaveBeenCalled();
  });

  it('clears an unmatched deep link once a late family shelf response arrives', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    const { queryClient } = renderShelf('/family?tab=games&play=missing-game&room=DOVE');

    await screen.findByTestId('arcade-shelf');
    expect(screen.getByTestId('where').textContent).toBe('/family?tab=games&play=missing-game&room=DOVE');

    act(() => queryClient.setQueryData(['family-games'], emptyFamilyShelf));
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/family?tab=games'));
    expect(toast).toHaveBeenCalledWith('That game is not available right now.');
  });

  it('offers no home-screen shortcut button (that is the Family shelf)', async () => {
    stubShortcutPlugin();
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    expect(screen.queryByTestId('game-shortcut-space-invaders')).not.toBeInTheDocument();
    expect(screen.queryByTestId('game-shortcut-breakout')).not.toBeInTheDocument();
  });

  it('renders featured picks, ratings and play links', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    expect(screen.getByText(/Picks from the family admins/)).toBeTruthy();
    expect(screen.getAllByTestId('arcade-rating-space-invaders')[0].textContent).toContain('4.7 (3)');
    expect(screen.getByTestId('arcade-rating-breakout').textContent).toContain('No votes');
    expect(screen.getByText(/No plays yet/)).toBeTruthy();
    expect(screen.getByText('Desktop')).toBeTruthy();

    const links = screen.getAllByRole('link', { name: /play/i });
    expect(links.length).toBeGreaterThan(0);
    expect(links[0].getAttribute('href')).toBe('https://games.example.com/play/space-invaders');
  });

  it('plays a game inside the family hub', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    fireEvent.click(screen.getAllByRole('link', { name: /play/i })[0]);

    const frame = await screen.findByTestId('arcade-player-frame');
    expect(frame.getAttribute('src')).toBe('https://games.example.com/play/space-invaders?embed=1&player=ALX');

    fireEvent.click(screen.getByLabelText('Close dialog'));
    await waitFor(() => expect(screen.queryByTestId('arcade-player-frame')).toBeNull());
  });

  it('shows the family scoreboard and saves an auto-captured score as the signed-in member', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-scoreboard')).toBeTruthy());
    expect(screen.getByText('Family high scores')).toBeTruthy();
    expect(within(screen.getByTestId('arcade-scoreboard')).getByText('62,960')).toBeTruthy();
    expect(screen.getByText('You')).toBeTruthy();

    fireEvent.click(screen.getAllByRole('link', { name: /play/i })[0]);
    await screen.findByTestId('arcade-player-frame');
    window.dispatchEvent(
      new MessageEvent('message', {
        origin: 'https://games.example.com',
        data: {
          source: 'arcade-score',
          slug: 'space-invaders',
          score: 4321,
          capture_id: 'capture-1',
        },
      }),
    );

    await waitFor(() =>
      expect(mockedSubmitArcadeScore).toHaveBeenCalledWith('space-invaders', 4321, 'capture-1'),
    );
    await waitFor(() => expect(screen.getByText(/Saved to the family board/)).toBeTruthy());
  });

  it('shows the per-game high score table and lets the player sort the shelf', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-highscores')).toBeTruthy());
    expect(screen.getByText('High scores by game')).toBeTruthy();
    expect(screen.getByTestId('arcade-highscore-space-invaders').textContent).toContain('62,960');

    fireEvent.click(screen.getByRole('button', { name: 'Most played' }));
    await waitFor(() => expect(mockedGetArcadeGames).toHaveBeenCalledWith('plays'));
  });

  it('does not accept a score that was not captured by the game', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();
    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    fireEvent.click(screen.getAllByRole('link', { name: /play/i })[0]);
    await screen.findByTestId('arcade-player-frame');

    window.dispatchEvent(
      new MessageEvent('message', {
        origin: 'https://games.example.com',
        data: { source: 'arcade-score', slug: 'space-invaders', score: 4321 },
      }),
    );

    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(mockedSubmitArcadeScore).not.toHaveBeenCalled();
  });

  it('relabels the shelf when admins have not curated picks', async () => {
    mockedGetArcadeGames.mockResolvedValue({
      ...shelf,
      featured_source: 'rating',
      featured: [{ ...shelf.games[1], featured: true }],
    });
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    expect(screen.getByText(/Top rated by family votes/)).toBeTruthy();
  });

  it('shows an honest offline state when the arcade is unreachable', async () => {
    mockedGetArcadeGames.mockResolvedValue({
      success: false,
      arcade_available: false,
      error: 'Arcade unreachable: timeout',
      play_base: '',
      featured_source: 'none',
      featured: [],
      games: [],
      count: 0,
    });
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-offline')).toBeTruthy());
    expect(screen.getByText(/Arcade unreachable: timeout/)).toBeTruthy();
  });

  it('invites a first publish when no games exist', async () => {
    mockedGetArcadeGames.mockResolvedValue({
      success: true,
      arcade_available: true,
      play_base: 'http://arcade.local:5001',
      featured_source: 'none',
      featured: [],
      games: [],
      count: 0,
    });
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-empty')).toBeTruthy());
  });

  it('rates a game as the signed-in family member', async () => {
    mockedGetArcadeGames.mockResolvedValue(shelf);
    renderShelf();

    await waitFor(() => expect(screen.getByTestId('arcade-shelf')).toBeTruthy());
    const stars = screen.getAllByRole('button', { name: 'Rate Space Invaders 4 stars' });
    fireEvent.click(stars[0]);

    await waitFor(() => expect(mockedRateArcadeGame).toHaveBeenCalledWith('space-invaders', 4));
    await waitFor(() => expect(screen.getAllByText('Thanks!').length).toBeGreaterThan(0));
  });
});
