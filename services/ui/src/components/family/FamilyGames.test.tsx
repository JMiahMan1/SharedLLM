import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import FamilyGames from './FamilyGames';
import { api } from '../../services/api';
import type { ArcadeScreen, FamilyGameCard, FamilyGameNight, FamilyGamesResponse } from '../../types/api';
import type { ChatShortcutGame, ChatShortcutPluginInterface, ChatShortcutRequest } from '../../plugins/chatShortcut';

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getFamilyGames: vi.fn(),
      setFamilyGameState: vi.fn(),
      rateArcadeGame: vi.fn(),
      getArcadeScoreboard: vi.fn(),
      getArcadeHighscores: vi.fn(),
      submitArcadeScore: vi.fn(),
      getArcadeTvs: vi.fn(),
      castArcadeTv: vi.fn(),
      getPartyRooms: vi.fn(),
      endPartyRoom: vi.fn(),
      getFamilyDirectory: vi.fn(),
      getFamilyGameNights: vi.fn(),
      createFamilyGameNight: vi.fn(),
      rsvpFamilyGameNight: vi.fn(),
      cancelFamilyGameNight: vi.fn(),
      scoreFamilyGameNightTeam: vi.fn(),
      getFamilyGameNightLeaderboard: vi.fn(),
    },
  };
});

const m = {
  getFamilyGames: vi.mocked(api.getFamilyGames),
  setState: vi.mocked(api.setFamilyGameState),
  rate: vi.mocked(api.rateArcadeGame),
  scoreboard: vi.mocked(api.getArcadeScoreboard),
  highscores: vi.mocked(api.getArcadeHighscores),
  submit: vi.mocked(api.submitArcadeScore),
  getTvs: vi.mocked(api.getArcadeTvs),
  castTv: vi.mocked(api.castArcadeTv),
  partyRooms: vi.mocked(api.getPartyRooms),
  endRoom: vi.mocked(api.endPartyRoom),
  directory: vi.mocked(api.getFamilyDirectory),
  nights: vi.mocked(api.getFamilyGameNights),
  createNight: vi.mocked(api.createFamilyGameNight),
  rsvpNight: vi.mocked(api.rsvpFamilyGameNight),
  cancelNight: vi.mocked(api.cancelFamilyGameNight),
  scoreTeam: vi.mocked(api.scoreFamilyGameNightTeam),
  leaderboard: vi.mocked(api.getFamilyGameNightLeaderboard),
};

function card(slug: string, overrides: Partial<FamilyGameCard> = {}): FamilyGameCard {
  return {
    slug,
    title: slug.replace('family-', '').replace(/-/g, ' '),
    collection: 'family',
    family_state: 'published',
    source: 'built-in',
    emoji: '☁️',
    tagline: 'Hop to the stars',
    art: { from: '#123456', to: '#654321' },
    rating: { count: 4, average: 4.5 },
    plays: 3,
    on_shelf: true,
    shelf_reason: '',
    ...overrides,
  };
}

const base: FamilyGamesResponse = {
  success: true,
  arcade_available: true,
  play_base: 'https://games.example.com',
  is_admin: false,
  games: [card('family-cloud-hop')],
  review: [],
  unpublished: [],
};

const night: FamilyGameNight = {
  id: 'gn-1',
  organiser: 'alex',
  game_slug: 'family-cloud-hop',
  title: 'Cloud Hop night',
  start_time: '2026-12-04T19:00:00',
  duration_minutes: 60,
  repeat_weekly_on: '',
  invitees: ['kate', 'sam'],
  rsvp: { sam: 'join' },
  status: 'scheduled',
  room_code: 'DOVE',
  next_occurrence: '2026-12-04T19:00:00',
};

const quizNight: FamilyGameNight = {
  ...night,
  game_slug: null,
  title: 'Trivia Friday',
  room_code: null,
  mode: 'quiz',
  teams: {
    Red: { members: ['kate'], points: 2 },
    Blue: { members: [], points: 5 },
  },
};

function renderIt(url = '/family?tab=games') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[url]}>
      <QueryClientProvider client={queryClient}>
        <FamilyGames />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function stubShortcutPlugin() {
  const pinned: ChatShortcutRequest[] = [];
  const published: ChatShortcutGame[][] = [];
  const plugin: ChatShortcutPluginInterface = {
    supported: vi.fn(async () => ({ supported: true })),
    pin: vi.fn(async () => ({ requested: true, updated: false })),
    pinIcon: vi.fn(async (request: ChatShortcutRequest) => {
      pinned.push(request);
      return { requested: true, updated: false };
    }),
    publishGames: vi.fn(async ({ games }) => {
      published.push(games);
    }),
    disable: vi.fn(async () => undefined),
  };
  window.__jarvisChatShortcutMock = plugin;
  return { pinned, published };
}

afterEach(() => {
  delete window.__jarvisChatShortcutMock;
});

beforeEach(() => {
  vi.clearAllMocks();
  m.partyRooms.mockResolvedValue({ success: true, rooms: [] });
  m.scoreboard.mockResolvedValue({
    success: true,
    arcade_available: true,
    players: [
      {
        username: 'kate',
        display_name: 'Kate',
        initials: 'KAT',
        player_url: 'https://games.example.com/player/KAT',
        you: true,
        best_score: 0,
        total_games: 1,
        games_scored: 0,
        submits: 0,
        podiums: 0,
        crowns: 0,
      },
    ],
  });
  m.highscores.mockResolvedValue({ success: true, arcade_available: true, players: [], games: [] });
  m.directory.mockResolvedValue([
    { username: 'kate', display_name: 'Kate', nextcloud_user: null, avatar: null },
    { username: 'sam', display_name: 'Sam', nextcloud_user: null, avatar: null },
  ]);
  m.nights.mockResolvedValue({ status: 'SUCCESS', message: 'Loaded 0 game night(s).', detail: { nights: [] } });
});

describe('FamilyGames', () => {
  it('opens a game straight into a room from a link (the home-screen widget)', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    renderIt('/family?tab=games&play=family-cloud-hop&room=dove');
    const frame = await screen.findByTestId('family-player-frame');
    expect(frame.getAttribute('src')).toContain('/play/family-cloud-hop?embed=1');
    expect(frame.getAttribute('src')).toContain('room=DOVE');
  });

  it('keeps a deep link to a game the family shelf does not have for the arcade to open', async () => {
    // An arcade pick lives on the arcade shelf, not the family shelf: the deep
    // link stays in the address until ArcadeGames has its say.
    m.getFamilyGames.mockResolvedValue(base);
    renderIt('/family?tab=games&play=space-invaders');
    await screen.findByTestId('family-game-family-cloud-hop');
    expect(screen.queryByTestId('family-player-frame')).not.toBeInTheDocument();
  });

  it('keeps a deep link while the shelf is offline so a retry opens it', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, arcade_available: false });
    renderIt('/family?tab=games&play=family-cloud-hop');
    expect(await screen.findByTestId('family-games-offline')).toBeInTheDocument();
    expect(screen.queryByTestId('family-player-frame')).not.toBeInTheDocument();
  });

  it('shows players the shelf with no admin controls', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    renderIt();
    expect(await screen.findByTestId('family-game-family-cloud-hop')).toBeInTheDocument();
    expect(screen.queryByTestId('family-admin')).not.toBeInTheDocument();
    expect(screen.getByTestId('family-rating-family-cloud-hop')).toHaveTextContent('4.5 | 4 votes');
    expect(m.scoreboard).toHaveBeenCalledWith('family');
    expect(m.highscores).toHaveBeenCalledWith('family');
  });

  it('adds a game icon to the home screen on Android, with the game page', async () => {
    const { pinned } = stubShortcutPlugin();
    m.getFamilyGames.mockResolvedValue(base);
    renderIt();
    fireEvent.click(await screen.findByTestId('game-shortcut-family-cloud-hop'));
    await waitFor(() => expect(pinned).toHaveLength(1));
    expect(pinned[0]).toMatchObject({
      id: 'game:family-cloud-hop',
      label: 'cloud hop',
      path: '/family?tab=games&play=family-cloud-hop',
      color: '#123456',
      monogram: 'CH',
    });
  });

  it('offers no home-screen button on the web', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    renderIt();
    await screen.findByTestId('family-game-family-cloud-hop');
    expect(screen.queryByTestId('game-shortcut-family-cloud-hop')).not.toBeInTheDocument();
  });

  it('publishes the loaded shelf so the launcher can list recent games', async () => {
    const { published } = stubShortcutPlugin();
    m.getFamilyGames.mockResolvedValue(base);
    renderIt();
    await screen.findByTestId('family-game-family-cloud-hop');
    await waitFor(() => expect(published.length).toBeGreaterThan(0));
    expect(published[0][0]).toMatchObject({
      slug: 'family-cloud-hop',
      name: 'cloud hop',
      emoji: '☁️',
      color: '#123456',
      colorTo: '#654321',
      plays: 3,
    });
  });

  it('offers add all games at the top of the shelf on Android', async () => {
    stubShortcutPlugin();
    m.getFamilyGames.mockResolvedValue({
      ...base,
      games: [card('family-cloud-hop'), card('family-petal-swap')],
    });
    renderIt();
    expect(await screen.findByTestId('game-shortcut-add-all')).toBeInTheDocument();
  });

  it('tells players when nothing has made the shelf yet', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, games: [] });
    renderIt();
    expect(await screen.findByTestId('family-games-empty')).toHaveTextContent('being tested');
  });

  it('renders an honest offline card', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, arcade_available: false, error: 'Arcade unreachable: boom', games: [] });
    renderIt();
    expect(await screen.findByTestId('family-games-offline')).toHaveTextContent('Arcade unreachable: boom');
  });

  it('lets an admin test, see why a game is held back, and publish it', async () => {
    m.getFamilyGames.mockResolvedValue({
      ...base,
      is_admin: true,
      admin_token_configured: true,
      review: [card('family-petal-swap', { family_state: 'testing', on_shelf: false, shelf_reason: 'In testing' })],
      unpublished: [card('family-orbit-guard', { family_state: 'unpublished', on_shelf: false, shelf_reason: 'Unpublished' })],
    });
    m.setState.mockResolvedValue({ success: true, state: 'published' });
    renderIt();

    const row = await screen.findByTestId('family-admin-family-petal-swap');
    expect(within(row).getByTestId('family-reason-family-petal-swap')).toHaveTextContent('In testing');
    expect(within(row).getByRole('button', { name: /Test play/ })).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: /Publish/ }));
    await waitFor(() => expect(m.setState).toHaveBeenCalledWith('family-petal-swap', 'published'));

    const retired = screen.getByTestId('family-admin-family-orbit-guard');
    expect(within(retired).queryByRole('button', { name: /Test play/ })).not.toBeInTheDocument();
    fireEvent.click(within(retired).getByRole('button', { name: /Back to testing/ }));
    await waitFor(() => expect(m.setState).toHaveBeenCalledWith('family-orbit-guard', 'testing'));
  });

  it('warns the admin and disables publishing when the arcade token is missing', async () => {
    m.getFamilyGames.mockResolvedValue({
      ...base,
      is_admin: true,
      admin_token_configured: false,
      review: [card('family-petal-swap', { family_state: 'testing', on_shelf: false, shelf_reason: 'In testing' })],
    });
    renderIt();
    expect(await screen.findByTestId('family-token-missing')).toHaveTextContent('ARCADE_ADMIN_TOKEN');
    const row = screen.getByTestId('family-admin-family-petal-swap');
    expect(within(row).getByRole('button', { name: /Publish/ })).toBeDisabled();
  });

  it('votes with large tap targets', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.rate.mockResolvedValue({ success: true, rating: { count: 5, average: 4.6 } });
    renderIt();
    const vote = await screen.findByTestId('family-vote-family-cloud-hop');
    const five = within(vote).getByRole('button', { name: /5 stars/ });
    expect(five.className).toContain('h-11');
    fireEvent.click(five);
    await waitFor(() => expect(m.rate).toHaveBeenCalledWith('family-cloud-hop', 5));
  });

  it('saves a finished run from the embedded game once, under the signed-in member', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.submit.mockResolvedValue({ success: true, rank: 1 });
    renderIt();
    fireEvent.click(await screen.findByRole('button', { name: 'Play cloud hop' }));
    const frame = (await screen.findByTestId('family-player-frame')) as HTMLIFrameElement;
    const url = new URL(frame.src);
    expect(url.origin + url.pathname).toBe('https://games.example.com/play/family-cloud-hop');
    // The Jarvis member plays as themselves; the game is told the insets.
    expect(url.searchParams.get('embed')).toBe('1');
    expect(url.searchParams.get('player')).toBe('KAT');
    expect(url.searchParams.get('name')).toBe('Kate');
    expect(url.searchParams.get('safe')).toMatch(/^\d+,\d+,\d+,\d+$/);

    const post = (data: unknown, origin = 'https://games.example.com') =>
      window.dispatchEvent(new MessageEvent('message', { data, origin }));
    const run = { source: 'arcade-score', slug: 'family-cloud-hop', score: 420, capture_id: 'family-cloud-hop:r1' };
    post(run, 'https://evil.example');
    post(run);
    post(run);
    await waitFor(() => expect(m.submit).toHaveBeenCalledTimes(1));
    expect(m.submit).toHaveBeenCalledWith('family-cloud-hop', 420, 'family-cloud-hop:r1');
  });

  it('takes the insets the SystemBars plugin injects, where env() reads 0', async () => {
    // Android: Capacitor's SystemBars (insetsHandling: 'css') writes the real
    // values as CSS variables because env(safe-area-inset-*) is unreliable
    // there. jsdom never computes env(), so this is the Android case exactly.
    document.documentElement.style.setProperty('--safe-area-inset-top', '28px');
    document.documentElement.style.setProperty('--safe-area-inset-bottom', '34px');
    try {
      m.getFamilyGames.mockResolvedValue(base);
      renderIt();
      fireEvent.click(await screen.findByRole('button', { name: 'Play cloud hop' }));
      const frame = (await screen.findByTestId('family-player-frame')) as HTMLIFrameElement;
      const safe = new URL(frame.src).searchParams.get('safe')?.split(',').map(Number) ?? [];
      expect(safe).toHaveLength(4);
      expect(safe[0]).toBeGreaterThanOrEqual(28);
      expect(safe[2]).toBeGreaterThanOrEqual(34);
    } finally {
      document.documentElement.style.removeProperty('--safe-area-inset-top');
      document.documentElement.style.removeProperty('--safe-area-inset-bottom');
    }
  });

  it('opens edge to edge and closes from the game\'s own Exit', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    renderIt();
    fireEvent.click(await screen.findByRole('button', { name: 'Play cloud hop' }));
    expect(await screen.findByTestId('family-player')).toBeInTheDocument();
    expect(screen.getByTestId('family-player-splash')).toBeInTheDocument();

    const relay = (data: unknown, origin = 'https://games.example.com') =>
      window.dispatchEvent(new MessageEvent('message', { data, origin }));
    relay({ source: 'arcade-relay', slug: 'family-cloud-hop', type: 'ready' });
    await waitFor(() => expect(screen.getByTestId('family-player-splash')).toHaveAttribute('aria-hidden', 'true'));

    relay({ source: 'arcade-relay', slug: 'family-cloud-hop', type: 'exit' }, 'https://evil.example');
    expect(screen.getByTestId('family-player')).toBeInTheDocument();
    relay({ source: 'arcade-relay', slug: 'family-cloud-hop', type: 'exit' });
    await waitFor(() => expect(screen.queryByTestId('family-player')).not.toBeInTheDocument());
  });

  it('warms up the game host and the shelf games before Play is tapped', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    const { unmount } = renderIt();
    await screen.findByTestId('family-game-family-cloud-hop');
    const hrefs = (rel: string) => [...document.head.querySelectorAll(`link[rel="${rel}"]`)].map((l) => l.getAttribute('href'));
    expect(hrefs('preconnect')).toContain('https://games.example.com');
    expect(hrefs('prefetch')).toContain('https://games.example.com/game/family-cloud-hop/index.html');
    unmount();
    expect(hrefs('prefetch')).not.toContain('https://games.example.com/game/family-cloud-hop/index.html');
  });

  it('shows a TV Stage cast link on multiplayer party games', async () => {
    m.getFamilyGames.mockResolvedValue({
      ...base,
      games: [card('family-good-word', { title: 'Parable Party', party: true, tv_path: '/tv', ages: '7+', players: '1-8' })],
    });
    renderIt();
    const tvLink = await screen.findByTestId('family-tv-family-good-word');
    expect(tvLink).toHaveAttribute('href', 'https://games.example.com/tv');
  });

  it('relays discovered screens and reports the real cast outcome back to the game', async () => {
    m.getFamilyGames.mockResolvedValue({
      ...base,
      games: [card('family-good-word', { title: 'Parable Party', party: true, tv_path: '/tv' })],
    });
    const screenRow = {
      id: 'ha:media_player.living_room_lg',
      name: 'Living Room LG',
      platform: 'webos',
      state: 'on',
      display: 'web' as const,
      methods: ['webos_browser'],
      method_labels: ['LG web browser (live page)'],
    };
    m.getTvs.mockResolvedValue({ success: true, tvs: [screenRow] });
    m.castTv.mockResolvedValue({ success: true, screen: screenRow, method: 'webos_browser', display: 'web', verified: true });
    renderIt();
    fireEvent.click(await screen.findByRole('button', { name: 'Play Parable Party' }));
    await screen.findByTestId('family-player');

    const relay = (data: unknown, origin = 'https://games.example.com') =>
      window.dispatchEvent(new MessageEvent('message', { data, origin }));
    relay({ source: 'arcade-relay', slug: 'family-good-word', type: 'list-tvs' });
    await waitFor(() => expect(m.getTvs).toHaveBeenCalledWith(false));

    relay({
      source: 'arcade-relay',
      slug: 'family-good-word',
      type: 'cast',
      payload: { room_code: 'ZION', screen_id: 'ha:media_player.living_room_lg' },
    });
    await waitFor(() =>
      expect(m.castTv).toHaveBeenCalledWith({
        screen_id: 'ha:media_player.living_room_lg',
        room_code: 'ZION',
        game: 'family-good-word',
        method: undefined,
        stop: false,
      }),
    );
  });
});

describe('FamilyGames party rooms (admin)', () => {
  it('lists live party rooms and ends one after a second tap', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, is_admin: true, admin_token_configured: true });
    m.partyRooms.mockResolvedValue({
      success: true,
      rooms: [{ code: 'ZION', host_name: 'Alex', phase: 'voting', round: 2, total_rounds: 7, player_count: 3, players: [], stage_connected: true }],
    });
    m.endRoom.mockResolvedValue({ success: true, ended: 'ZION' });
    renderIt();
    const row = await screen.findByTestId('party-room-ZION');
    expect(row).toHaveTextContent('Alex + 2');
    expect(row).toHaveTextContent('Voting | Round 2/7 | On a TV');
    fireEvent.click(within(row).getByRole('button', { name: /End game/ }));
    expect(m.endRoom).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole('button', { name: /Tap to confirm/ }));
    await waitFor(() => expect(m.endRoom).toHaveBeenCalledWith('ZION'));
  });

  it('does not ask non-admins for party rooms', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, is_admin: false });
    renderIt();
    await screen.findByTestId('family-shelf').catch(() => null);
    expect(m.partyRooms).not.toHaveBeenCalled();
  });
});

describe('FamilyGames game nights', () => {
  it('opens the schedule sheet and creates a night for the family', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.nights.mockResolvedValue({ status: 'SUCCESS', message: 'Scheduled Cloud hop night.', service: 'game_nights', detail: { nights: [] } });
    m.createNight.mockResolvedValue({ status: 'SUCCESS', message: 'Scheduled Cloud hop night.', service: 'game_nights', detail: {} });
    renderIt();

    fireEvent.click(await screen.findByTestId('family-schedule-game-night'));

    const start = screen.getByTestId('family-night-start') as HTMLInputElement;
    fireEvent.change(start, { target: { value: '2026-12-04T19:00' } });
    fireEvent.change(screen.getByTestId('family-night-game'), { target: { value: 'family-cloud-hop' } });
    fireEvent.submit(screen.getByTestId('family-schedule-form'));

    await waitFor(() => expect(m.createNight).toHaveBeenCalledTimes(1));
    expect(m.createNight).toHaveBeenCalledWith(
      expect.objectContaining({
        game_slug: 'family-cloud-hop',
        start_time: expect.any(String),
        duration_minutes: 60,
      }),
    );
  });

  it("lists the household's upcoming game nights with RSVP actions", async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.nights.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 game night(s).',
      service: 'game_nights',
      detail: { nights: [night] },
    });
    renderIt();

    const card = await screen.findByTestId('family-game-night-gn-1');
    expect(card).toHaveTextContent('Cloud Hop night');
    expect(screen.getByTestId('family-game-night-when-gn-1')).toHaveTextContent(/Dec/);
    expect(screen.getByTestId('family-game-night-rsvp-sam')).toHaveTextContent('in');
    expect(screen.getByTestId('family-game-night-join-gn-1')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('family-game-night-join-gn-1'));
    await waitFor(() => expect(m.rsvpNight).toHaveBeenCalledWith('gn-1', 'join'));
  });

  it('lets the organiser cancel a game night', async () => {
    m.getFamilyGames.mockResolvedValue({ ...base, is_admin: true });
    m.nights.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 game night(s).',
      service: 'game_nights',
      detail: { nights: [{ ...night, organiser: 'kate', invitees: ['kate'] }] },
    });
    renderIt();

    const card = await screen.findByTestId('family-game-night-gn-1');
    expect(within(card).getByRole('button', { name: /Cancel game night/ })).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: /Cancel game night/ }));
    await waitFor(() => expect(m.cancelNight).toHaveBeenCalledWith('gn-1'));
  });

  it('schedules a quiz night when the plan names teams', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.createNight.mockResolvedValue({ status: 'SUCCESS', message: 'Scheduled Family quiz night.', service: 'game_nights', detail: {} });
    renderIt();

    fireEvent.click(await screen.findByTestId('family-schedule-game-night'));
    fireEvent.change(screen.getByTestId('family-night-start'), { target: { value: '2026-12-04T19:00' } });
    fireEvent.change(screen.getByTestId('family-night-teams'), { target: { value: ' Red , Blue, ' } });
    fireEvent.submit(screen.getByTestId('family-schedule-form'));

    await waitFor(() => expect(m.createNight).toHaveBeenCalledTimes(1));
    // Naming teams is the whole decision: the quiz mode rides along.
    expect(m.createNight).toHaveBeenCalledWith(
      expect.objectContaining({
        mode: 'quiz',
        teams: ['Red', 'Blue'],
      }),
    );
  });

  it('schedules a plain night when no teams were named', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.createNight.mockResolvedValue({ status: 'SUCCESS', message: 'Scheduled.', service: 'game_nights', detail: {} });
    renderIt();

    fireEvent.click(await screen.findByTestId('family-schedule-game-night'));
    fireEvent.change(screen.getByTestId('family-night-start'), { target: { value: '2026-12-04T19:00' } });
    fireEvent.submit(screen.getByTestId('family-schedule-form'));

    await waitFor(() => expect(m.createNight).toHaveBeenCalledTimes(1));
    const body = vi.mocked(m.createNight).mock.calls[0][0];
    expect(body.mode).toBeUndefined();
    expect(body.teams).toBeUndefined();
  });

  it('shows a quiz night its team standings and lets a player score', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.nights.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 game night(s).',
      service: 'game_nights',
      detail: { nights: [quizNight] },
    });
    m.scoreTeam.mockResolvedValue({ status: 'SUCCESS', message: 'Red now on 3 points.', service: 'game_nights', detail: {} });
    renderIt();

    // Best team first; the roster rides next to its team.
    const standings = await screen.findByTestId('family-game-night-teams-gn-1');
    const rows = within(standings).getAllByTestId(/^family-game-night-team-gn-1-/);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Blue');
    expect(rows[0]).toHaveTextContent('5 pts');
    expect(rows[1]).toHaveTextContent('Red (kate)');
    expect(rows[1]).toHaveTextContent('2 pts');

    fireEvent.click(within(rows[1]).getByTestId('family-game-night-score-gn-1-Red'));
    await waitFor(() => expect(m.scoreTeam).toHaveBeenCalledWith('gn-1', 'Red', 1));
  });

  it('offers no score button on a quiz night the viewer is not part of', async () => {
    m.getFamilyGames.mockResolvedValue(base);
    m.nights.mockResolvedValue({
      status: 'SUCCESS',
      message: 'Loaded 1 game night(s).',
      service: 'game_nights',
      detail: { nights: [{ ...quizNight, invitees: ['luna'] }] },
    });
    renderIt();

    expect(await screen.findByTestId('family-game-night-teams-gn-1')).toBeInTheDocument();
    expect(screen.queryByTestId('family-game-night-score-gn-1-Red')).not.toBeInTheDocument();
  });
});

describe('FamilyGames TV labels', () => {
  const webosAppTv: ArcadeScreen = {
    id: 'ha:media_player.living_room_lg',
    name: 'Living Room LG',
    platform: 'webos',
    state: 'on',
    display: 'web',
    methods: ['webos_app', 'webos_direct', 'webos_browser'],
    method_labels: ['LG webOS App (live page)', 'LG webOS direct', 'LG web browser (live page)'],
    games_app: true,
  };

  const webosBrowserTv: ArcadeScreen = {
    id: 'ha:media_player.bedroom_tv',
    name: 'Bedroom TV',
    platform: 'webos',
    state: 'on',
    display: 'web',
    methods: ['webos_app', 'webos_direct', 'webos_browser'],
    method_labels: ['LG webOS App (live page)', 'LG webOS direct', 'LG web browser (live page)'],
    games_app: false,
  };

  beforeEach(() => {
    m.getFamilyGames.mockResolvedValue(base);
  });

  it('shows "Games app" for a webOS TV that has the games app installed', async () => {
    m.getTvs.mockResolvedValue({ success: true, tvs: [webosAppTv] });
    renderIt();
    await screen.findByTestId('family-tvs');
    expect(screen.getByText('Living Room LG')).toBeInTheDocument();
    expect(screen.getByText('Games app')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Get the app' })).not.toBeInTheDocument();
  });

  it('shows "Web browser" for a webOS TV without the games app', async () => {
    m.getTvs.mockResolvedValue({ success: true, tvs: [webosBrowserTv] });
    renderIt();
    await screen.findByTestId('family-tvs');
    expect(screen.getByText('Bedroom TV')).toBeInTheDocument();
    expect(screen.getByText('Web browser')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Get the app' })).toHaveAttribute('href', '/docs?doc=TV_GAMES_APP.md');
  });

  it('shows no TV section when there are no TVs', async () => {
    m.getTvs.mockResolvedValue({ success: true, tvs: [] });
    renderIt();
    expect(screen.queryByTestId('family-tvs')).not.toBeInTheDocument();
  });
});
