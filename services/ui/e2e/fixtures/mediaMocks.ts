import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import type { Page, Route } from '@playwright/test';
import { isServerCall, INTEGRATIONS_STATUS_PATH, integrationsStatus } from './serverCalls';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export type MediaScenario =
  | 'happy'
  | 'abs-down'
  | 'ma-down'
  | 'empty-library'
  | 'slow'
  | 'offline';

const FIXTURES_DIR = path.join(__dirname, 'media');

const ADMIN_PROFILE = {
  id: 1,
  username: 'admin',
  display_name: 'Test Admin',
  full_name: 'Test Admin',
  role: 'admin',
  is_admin: true,
  is_system_default: true,
};

function fixture(name: string): unknown {
  return JSON.parse(fs.readFileSync(path.join(FIXTURES_DIR, `${name}.json`), 'utf-8'));
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isEmptyLibrary(scenario: MediaScenario): boolean {
  return scenario === 'empty-library';
}

function isUpstreamDown(scenario: MediaScenario, upstream: 'ma' | 'abs'): boolean {
  if (scenario === 'offline') return true;
  if (scenario === 'ma-down' && upstream === 'ma') return true;
  if (scenario === 'abs-down' && upstream === 'abs') return true;
  return false;
}

const NO_ERRORS = { ma: null, abs: null };

function emptyVariant(name: string): unknown {
  switch (name) {
    case 'abs-last-played': return { status: 'ok', books: [] };
    case 'media-home': return { recent: [], continue: [], playlists: [], favorites: [], radio: [], errors: NO_ERRORS };
    case 'media-search': return { top: null, tracks: [], artists: [], albums: [], playlists: [], audiobooks: [], podcasts: [], authors: [], errors: NO_ERRORS };
    case 'media-library': return { tab: 'tracks', items: [], libraries: [], offset: 0, limit: 50, errors: NO_ERRORS };
    case 'media-favorites': return { items: [], errors: NO_ERRORS };
    case 'podcast-episodes': return { status: 'SUCCESS', episodes: [] };
    case 'entities': return { entities: [] };
    case 'media-status': return { status: 'SUCCESS', message: 'ok', service: 'media', detail: { active: null, available: [], all_players: [] } };
    default: return fixture(name);
  }
}

/**
 * The unified endpoints answer 200 even when one service is down, with what
 * the other sent and a note in `errors` (Section 4.5): drop the down service's
 * items (Audiobookshelf items are `abs://`) and say why.
 */
function partialVariant(body: unknown, scenario: MediaScenario): unknown {
  const downMa = scenario === 'ma-down';
  const downAbs = scenario === 'abs-down';
  if ((!downMa && !downAbs) || !body || typeof body !== 'object') return body;
  const keep = (item: unknown) => {
    const uri = String((item as { uri?: unknown })?.uri ?? '');
    return downMa ? uri.startsWith('abs://') : !uri.startsWith('abs://');
  };
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(body as Record<string, unknown>)) {
    if (Array.isArray(value)) out[key] = value.filter(keep);
    else if (key === 'top' && value) out[key] = keep(value) ? value : null;
    else out[key] = value;
  }
  out.errors = downMa
    ? { ma: 'Music Assistant is unreachable: ClientConnectorError', abs: null }
    : { ma: null, abs: 'Audiobookshelf is unreachable: ClientConnectorError' };
  return out;
}

const UNIFIED = new Set(['media-home', 'media-search', 'media-library', 'media-favorites', 'media-item', 'media-item-book']);

async function respond(
  route: Route,
  fixtureName: string,
  scenario: MediaScenario,
  upstream?: 'ma' | 'abs',
): Promise<void> {
  if (scenario === 'slow') await delay(2000);
  if (scenario === 'offline') {
    await route.abort();
    return;
  }
  if (upstream && isUpstreamDown(scenario, upstream)) {
    await route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({ error: 'upstream_unavailable' }),
    });
    return;
  }
  const raw = isEmptyLibrary(scenario) ? emptyVariant(fixtureName) : fixture(fixtureName);
  const body = UNIFIED.has(fixtureName) ? partialVariant(raw, scenario) : raw;
  await route.fulfill({ json: body });
}

function silentWav(frames = 4000): Buffer {
  const dataSize = frames;
  const buffer = Buffer.alloc(44 + dataSize);
  buffer.write('RIFF', 0);
  buffer.writeUInt32LE(36 + dataSize, 4);
  buffer.write('WAVE', 8);
  buffer.write('fmt ', 12);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(8000, 24);
  buffer.writeUInt32LE(8000, 28);
  buffer.writeUInt16LE(1, 32);
  buffer.writeUInt16LE(8, 34);
  buffer.write('data', 36);
  buffer.writeUInt32LE(dataSize, 40);
  buffer.fill(0x80, 44);
  return buffer;
}

const PNG_1X1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64',
);

export interface MediaMocks {
  unmockedCalls: string[];
  assertNoUnmocked: () => void;
}

/** The Sendspin id the app uses for its own player in hermetic specs. */
export const WEB_PLAYER_ID = 'hermetic-web-player';

export async function seedAuth(page: Page): Promise<void> {
  await page.addInitScript((profile) => {
    localStorage.setItem('jarvis_api_key', 'test-key');
    localStorage.setItem('jarvis_user', JSON.stringify(profile));
  }, ADMIN_PROFILE);
  await page.route('**/api/users/me', (route) =>
    route.fulfill({ json: fixture('users-me') }),
  );
}

/**
 * Pin the browser player's Sendspin id so MA events and commands can be
 * addressed to it instead of an id generated on the fly.
 */
export async function seedPlayerId(page: Page, id: string = WEB_PLAYER_ID): Promise<void> {
  await page.addInitScript((value) => {
    localStorage.setItem('sendspin_webplayer_id', value);
  }, id);
}

export async function mockMediaApi(page: Page, scenario: MediaScenario = 'happy'): Promise<MediaMocks> {
  const unmockedCalls: string[] = [];

  const catchAll = (route: Route): Promise<void> => {
    const url = route.request().url();
    // Only the profile itself is answered by seedAuth; anything under it
    // (/api/users/me/theme...) must not fall through to the network, where the
    // dev server's proxy would send it to a real gateway.
    if (new URL(url).pathname === '/api/users/me') return route.fallback();
    if (new URL(url).pathname === INTEGRATIONS_STATUS_PATH) return route.fulfill({ json: integrationsStatus() });
    unmockedCalls.push(`${route.request().method()} ${url}`);
    return route.abort();
  };
  await page.route(isServerCall, catchAll);

  const json = (fixtureName: string, upstream?: 'ma' | 'abs') =>
    async (route: Route): Promise<void> => respond(route, fixtureName, scenario, upstream);

  await page.route('**/execute/media/status', json('media-status'));
  await page.route('**/execute/media/play', json('play'));
  await page.route('**/execute/media/transport', json('transport'));
  await page.route('**/execute/media/state/sync', json('state-sync'));
  await page.route('**/execute/audiobookshelf', json('abs-execute', 'abs'));

  await page.route('**/api/media/audiobookshelf/last-played', json('abs-last-played', 'abs'));
  await page.route('**/api/media/detail**', json('media-detail'));
  await page.route('**/api/media/favorite', json('favorite'));
  await page.route('**/api/groups/media', json('groups-media'));
  await page.route('**/api/groups/media/**', json('groups-media'));
  await page.route('**/api/entities', json('entities'));
  // The shell header polls this for its notification bell on every page; without
  // a mock the catch-all aborts it and the spec fails on an unmocked call.
  await page.route('**/api/admin/logs**', (route) => route.fulfill({ json: [] }));
  // The site theme preference loads on every page; none is saved for the test user.
  await page.route('**/api/users/me/theme', (route) => route.fulfill({ status: 404, json: { detail: 'No saved theme' } }));
  await page.route('**/api/telemetry/notifications**', (route) => route.fulfill({ json: { notifications: [] } }));

  // The shell's activity beacon and the active-calls banner run on every page too.
  await page.route('**/api/activity', (route) => route.fulfill({ json: { status: 'ok' } }));
  // The call list is also asked for with ?device_key= (CallContext); a glob without a query misses that.
  await page.route((url: URL) => url.pathname === '/api/communication/calls', (route) => route.fulfill({ json: { calls: [] } }));

  // The deploy banner asks every page whether a deploy is running; no file means none (as homeMocks answers).
  await page.route((url: URL) => url.pathname === '/api/deploy-status', (route) => route.fulfill({ status: 404, body: '' }));
  await page.route((url: URL) => url.pathname === '/api/status/local-ai', (route) => route.fulfill({ json: { local_ai: { state: 'up', offline: false, since: null, message: null, still_working: [] }, backends: {}, any_offline: false } }));

  await page.route('**/api/raven/missions', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/admin/services/updates', (route) =>
    route.fulfill({ json: { checked: 0, updates_available: 0, services: [] } }),
  );

  await page.route('**/api/media/home', json('media-home'));
  await page.route('**/api/media/search**', json('media-search'));
  await page.route('**/api/media/item**', (route) => {
    const uri = new URL(route.request().url()).searchParams.get('uri') ?? '';
    return respond(route, uri.startsWith('abs://') ? 'media-item-book' : 'media-item', scenario, uri.startsWith('abs://') ? 'abs' : undefined);
  });
  await page.route('**/api/media/library/**', json('media-library'));
  await page.route('**/api/media/favorites**', json('media-favorites'));
  await page.route('**/api/media/abs/progress', json('abs-progress'));
  await page.route('**/api/media/token', json('media-token'));
  await page.route('**/api/media/podcast-episodes**', json('podcast-episodes', 'ma'));
  // Audiobookshelf ids become Music Assistant URIs before MA can play them.
  await page.route('**/api/media/ma-library-uri', async (route) => {
    const body = route.request().postDataJSON() as { abs_item_id?: string; title?: string };
    await route.fulfill({ json: { status: 'SUCCESS', abs_item_id: body.abs_item_id, ma_uri: `library://audiobook/${body.abs_item_id}`, title: body.title } });
  });
  // The media event stream: a snapshot and a heartbeat, then the body ends
  // and EventSource reconnects (a fulfilled route cannot stay open).
  await page.route('**/api/media/events**', (route) => (scenario === 'offline' ? route.abort() : fulfillEvents(route)));
  // Remote (non-web-player) MA commands are REST, not the player's JSON-RPC
  // socket. Default to an empty answer; output.spec overrides players/all.
  await page.route('**/api/media/ma-command', (route) =>
    route.fulfill({ json: { status: 'SUCCESS', result: [] } }),
  );

  await page.route('**/api/media/stream/music-assistant**', async (route) => {
    if (scenario === 'slow') await delay(2000);
    if (scenario === 'offline') {
      await route.abort();
      return;
    }
    if (isUpstreamDown(scenario, 'ma')) {
      await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: 'upstream_unavailable' }) });
      return;
    }
    await route.fulfill({ contentType: 'audio/wav', body: silentWav() });
  });
  // ABS audio is served from the session HLS route (BUG-33); this mock only
  // shapes the network (latency/offline/upstream-down), not the HLS bytes.
  await page.route('**/api/media/stream/abs-session/**', async (route) => {
    if (scenario === 'slow') await delay(2000);
    if (scenario === 'offline') {
      await route.abort();
      return;
    }
    if (isUpstreamDown(scenario, 'abs')) {
      await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: 'upstream_unavailable' }) });
      return;
    }
    await route.fulfill({ contentType: 'audio/wav', body: silentWav() });
  });
  await page.route('**/api/media/imageproxy**', async (route) => {
    if (scenario === 'slow') await delay(2000);
    if (scenario === 'offline') {
      await route.abort();
      return;
    }
    await route.fulfill({ contentType: 'image/png', body: PNG_1X1 });
  });

  return {
    unmockedCalls,
    assertNoUnmocked: () => {
      if (unmockedCalls.length > 0) {
        throw new Error(
          `Unmocked API calls hit the catch-all (nothing may reach a real server):\n  ${unmockedCalls.join('\n  ')}`,
        );
      }
    },
  };
}

const MA_ALLOWLIST = new Set([
  'players/all', 'players/get', 'players/cmd/play', 'players/cmd/pause',
  'players/cmd/set_members', 'players/cmd/group_volume',
  'players/cmd/play_pause', 'players/cmd/stop', 'players/cmd/seek',
  'players/cmd/volume_set', 'players/cmd/volume_mute', 'players/cmd/group',
  'players/cmd/group_many', 'players/cmd/ungroup', 'player_queues/all',
  'player_queues/get', 'player_queues/items', 'player_queues/play_media',
  'player_queues/next', 'player_queues/previous', 'player_queues/play_index',
  'player_queues/move_item', 'player_queues/delete_item', 'player_queues/clear',
  'player_queues/shuffle', 'player_queues/repeat', 'player_queues/transfer',
  'player_queues/seek', 'player_queues/skip', 'music/search', 'music/item_by_uri',
  'music/recently_played_items', 'music/in_progress_items', 'music/recommendations',
  'music/favorites/add_item', 'music/favorites/remove_item',
  'music/albums/library_items', 'music/albums/album_tracks',
  'music/artists/library_items', 'music/artists/artist_albums',
  'music/artists/artist_tracks', 'music/playlists/library_items',
  'music/playlists/playlist_tracks', 'music/playlists/add_playlist_tracks',
  'music/playlists/remove_playlist_tracks', 'music/tracks/library_items',
  'music/radios/library_items', 'music/podcasts/library_items',
  'music/podcasts/podcast_episodes',
]);

export interface MaJsonRpcMock {
  sentCommands: Array<{ command: string; args?: Record<string, unknown> }>;
  pushEvent: (event: string, data: Record<string, unknown>) => void;
}

export interface MaJsonRpcOptions {
  /** Result for `players/all`, used by the output picker. */
  players?: unknown[];
  /** Result for `player_queues/get`. */
  queue?: Record<string, unknown>;
  /** Result for `player_queues/items`. */
  items?: unknown[];
}

export interface MaCommandMock {
  sentCommands: Array<{ command: string; args?: Record<string, unknown> }>;
}

/**
 * Mock the gateway route used for remote MA control (`sendMaRemoteCommand`).
 *
 * The output picker queries `players/all` this way even while the browser
 * player has its own JSON-RPC socket, so a spec that only mocks the socket
 * would see an empty speaker list.
 */
export async function mockMaCommandApi(
  page: Page,
  options: { players?: unknown[] } = {},
): Promise<MaCommandMock> {
  const sentCommands: MaCommandMock['sentCommands'] = [];
  await page.route('**/api/media/ma-command', async (route) => {
    let body: { command?: string; args?: Record<string, unknown> } = {};
    try {
      body = route.request().postDataJSON() as typeof body;
    } catch {
      /* leave empty */
    }
    if (body.command) sentCommands.push({ command: body.command, args: body.args });
    const result = body.command === 'players/all' ? (options.players ?? []) : {};
    await route.fulfill({ json: { status: 'SUCCESS', result } });
  });
  return { sentCommands };
}

export async function mockMaJsonRpc(
  page: Page,
  options: MaJsonRpcOptions = {},
): Promise<MaJsonRpcMock> {
  const sentCommands: Array<{ command: string; args?: Record<string, unknown> }> = [];
  let pushEvent: (event: string, data: Record<string, unknown>) => void = () => {};

  await page.routeWebSocket('**/api/ma-jsonrpc**', (ws) => {
    pushEvent = (event, data) => ws.send(JSON.stringify({ event, data }));
    ws.onMessage((message) => {
      let req: { message_id?: string | number; command?: string; args?: Record<string, unknown> };
      try {
        req = JSON.parse(String(message));
      } catch {
        return;
      }
      if (req.command) sentCommands.push({ command: req.command, args: req.args });
      if (req.message_id === undefined) return;
      if (req.command && !MA_ALLOWLIST.has(req.command)) {
        ws.send(JSON.stringify({
          message_id: req.message_id,
          error_code: 'forbidden',
          details: `Command not allowlisted: ${req.command}`,
        }));
        return;
      }
      let result: unknown = {};
      if (req.command === 'players/all' && options.players) result = options.players;
      else if (req.command === 'player_queues/get' && options.queue) result = options.queue;
      else if (req.command === 'player_queues/items' && options.items) result = options.items;
      // The web player waits for MA to list itself as available after connecting.
      else if (req.command === 'players/get') result = { player_id: req.args?.player_id, available: true };
      ws.send(JSON.stringify({ message_id: req.message_id, result }));
    });
  });

  // The route handler runs when the page opens the socket, after this
  // function returns. Return a forwarding function rather than the initial
  // no-op closure so events go to the live socket.
  return { sentCommands, pushEvent: (event, data) => pushEvent(event, data) };
}

export interface NowPlayingTrack {
  title: string;
  artist: string;
  uri: string;
  duration: number;
  position?: number;
  /** 0..100, matching the app's UI scale. */
  volume?: number;
  muted?: boolean;
}

/**
 * Push the MA events that make the web player show a live track.
 *
 * `queue_updated` owns the playing state; `player_updated` owns the
 * authoritative title/artist/duration. A real MA instance sends both.
 */
export function pushNowPlaying(
  ma: MaJsonRpcMock,
  playerId: string,
  track: NowPlayingTrack,
): void {
  ma.pushEvent('queue_updated', {
    queue_id: playerId,
    state: 'playing',
    current_item: {
      name: track.title,
      artist: track.artist,
      uri: track.uri,
      duration: track.duration,
    },
  });
  ma.pushEvent('player_updated', {
    player_id: playerId,
    volume_level: (track.volume ?? 70) / 100,
    is_volume_muted: track.muted ?? false,
    current_media: {
      title: track.title,
      artist: track.artist,
      uri: track.uri,
      duration: track.duration,
      elapsed_time: track.position ?? 0,
    },
  });
}

export interface SendspinMock {
  connections: number;
  closes: number;
}

export async function mockSendspin(page: Page): Promise<SendspinMock> {
  const state: SendspinMock = { connections: 0, closes: 0 };
  await page.routeWebSocket('**/api/sendspin**', (ws) => {
    state.connections += 1;
    ws.onMessage(() => {});
    ws.onClose(() => {
      state.closes += 1;
    });
  });
  return state;
}

async function fulfillEvents(route: Route, players: unknown[] = []): Promise<void> {
  const body = [
    'retry: 3000',
    '',
    'event: snapshot',
    `data: ${JSON.stringify({ type: 'snapshot', players })}`,
    '',
    'event: heartbeat',
    'data: {"type":"heartbeat"}',
    '',
  ].join('\n');
  await route.fulfill({ contentType: 'text/event-stream', body });
}

/** Serve the media event stream with `players` in its snapshot. */
export async function mockEvents(page: Page, players: unknown[] = []): Promise<void> {
  await page.route('**/api/media/events**', (route) => fulfillEvents(route, players));
}
