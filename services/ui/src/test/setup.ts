import '@testing-library/jest-dom';
import { afterAll, afterEach, beforeAll, beforeEach, vi } from 'vitest';
import { cleanup, configure } from '@testing-library/react';
import { setupServer } from 'msw/node';
import { http, HttpResponse } from 'msw';
import { mediaHandlers } from './msw/handlers/media';
import { curatorWorkspaceHandlers } from './msw/handlers/curatorWorkspace';
import { resetMediaStore } from '../features/media/store/mediaStore';
import { resetBlobUrlCache } from '../lib/blobUrlCache';

// happy-dom rejects an Animation's finished promise when cancel() runs. Node
// reports that as an unhandled rejection even though components commonly
// cancel animations during unmount, so mark it handled first.
if (typeof window !== 'undefined' && window.Animation?.prototype) {
  const animationPrototype = window.Animation.prototype;
  const cancelAnimation = animationPrototype.cancel;
  if (typeof cancelAnimation === 'function') {
    animationPrototype.cancel = function cancel(this: Animation) {
      const finished = this.finished;
      if (finished && typeof finished.catch === 'function') finished.catch(() => {});
      return cancelAnimation.call(this);
    };
  }
}

// MapLibre needs WebGL; every map test gets the DOM-shaped stand-in instead.
vi.mock('maplibre-gl', async () => await import('./__mocks__/maplibre-gl'));

const defaultUser = {
  id: 1,
  username: 'default',
  display_name: 'Shared/Default User',
  full_name: 'Shared/Default User',
  role: 'admin',
  is_admin: true,
  is_system_default: true,
  nextcloud_url: 'https://cloud.example.com',
  nextcloud_user: 'default',
  ha_url: 'https://ha.example.com',
  voice_fingerprint: null,
};

let users: Array<Record<string, unknown>> = [];
let discoveredUsers: Array<Record<string, unknown>> = [];
let devices: Array<Record<string, unknown>> = [];
let settings: Array<Record<string, unknown>> = [];
let timers: Array<Record<string, unknown>> = [];
let alarmSettings: Record<string, unknown> = {};
let apiKeys: Array<Record<string, unknown>> = [];
let logs: Array<Record<string, unknown>> = [];
let talkConversations: Array<Record<string, unknown>> = [];
let talkMessages: Record<string, Array<Record<string, unknown>>> = {};

/** Add or take back this user's reaction on a stored message, answering as execution does. */
function mockReaction(body: { token?: string; message_id?: number; reaction?: string }, adding: boolean) {
  const emoji = body.reaction || '👍';
  const list = talkMessages[String(body.token)] || [];
  const message = list.find((m) => m.id === body.message_id) ?? {};
  const counts = { ...((message.reactions as Record<string, number> | undefined) ?? {}) };
  const mine = new Set((message.reactions_self as string[] | undefined) ?? []);
  if (adding && !mine.has(emoji)) {
    mine.add(emoji);
    counts[emoji] = (counts[emoji] || 0) + 1;
  } else if (!adding && mine.has(emoji)) {
    mine.delete(emoji);
    counts[emoji] = (counts[emoji] || 1) - 1;
    if (counts[emoji] <= 0) delete counts[emoji];
  }
  message.reactions = counts;
  message.reactions_self = [...mine];
  return { reactions: counts, reactions_self: [...mine], reactors: {} };
}
let talkPolls: Array<Record<string, unknown>> = [];
let widgetSettings: Array<Record<string, unknown>> = [];
let credentialShares: Record<string, Record<string, unknown>> = {};
let quickAssistantEnabled = false;

const resetMockState = () => {
  users = [structuredClone(defaultUser)];
  credentialShares = {};
  discoveredUsers = [
    { username: 'alex', source: 'Home Assistant', display_name: 'Alex' },
    { username: 'sam', source: 'Home Assistant', display_name: 'Sam' },
  ];
  devices = [
    { id: 1, device_id: 'media_player.study_speaker', user_id: 1, username: 'default' },
    { id: 2, device_id: 'media_player.living_room_tv', user_id: 1, username: 'default' },
  ];
  settings = [
    { key: 'system_name', value: 'Jarvis OS', description: 'Displayed system name' },
    { key: 'system_log_level', value: 'INFO', description: 'Global log level' },
  ];
  timers = [
    { id: 'timer-1', type: 'timer', title: 'Kitchen Timer', expires_at: '2026-05-06T18:00:00', active: true },
  ];
  // Settings > Alarms for the signed-in person (Identity's own defaults).
  alarmSettings = { default_snooze_minutes: 9, music: {} };
  apiKeys = [
    { id: 1, label: 'OpenWebUI', prefix: 'sk-jarvis', created_at: '2026-05-06T01:00:00' },
  ];
  logs = [
    { id: 1, timestamp: '2026-05-06T09:00:00Z', service: 'gateway', level: 'INFO', message: 'Gateway ready', context: null },
    { id: 2, timestamp: '2026-05-06T09:01:00Z', service: 'identity', level: 'INFO', message: 'Identity ready', context: null },
  ];
  talkConversations = [
    {
      id: 1,
      token: 'room-alpha',
      display_name: 'Family',
      name: 'Family',
      description: 'Family coordination',
      unread_messages: 1,
      last_activity: 1715000000,
      last_message: 'Dinner at 6.',
    },
    {
      id: 2,
      token: 'room-work',
      display_name: 'Ops',
      name: 'Ops',
      description: 'Operations',
      unread_messages: 0,
      last_activity: 1715001000,
      last_message: 'Deploy complete.',
    },
  ];
  talkPolls = [
    {
      id: 7,
      question: 'Dinner tonight?',
      status: 0,
      options: [
        { id: 1, label: 'Tacos', numVotes: 1 },
        { id: 2, label: 'Pizza', numVotes: 0 },
      ],
    },
  ];
  talkMessages = {
    'room-alpha': [
      {
        id: 101,
        token: 'room-alpha',
        actor_type: 'users',
        actor_id: 'sam',
        actor_display_name: 'Sam',
        timestamp: 1715000000,
        message_type: 'comment',
        system_message: '',
        message: 'Dinner at 6.',
        is_replyable: true,
      },
    ],
    'room-work': [
      {
        id: 201,
        token: 'room-work',
        actor_type: 'users',
        actor_id: 'default',
        actor_display_name: 'Shared/Default User',
        timestamp: 1715001000,
        message_type: 'comment',
        system_message: '',
        message: 'Deploy complete.',
        is_replyable: true,
      },
    ],
  };
  widgetSettings = [
    {
      widget_key: 'energy_insights',
      visibility: 'visible',
      order_index: 0,
      size: 'medium',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'ambient_timer',
      visibility: 'visible',
      order_index: 1,
      size: 'small',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'quick_notes',
      visibility: 'visible',
      order_index: 2,
      size: 'medium',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'active_media',
      visibility: 'visible',
      order_index: 3,
      size: 'wide',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'chores_progress',
      visibility: 'visible',
      order_index: 4,
      size: 'tall',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'upcoming_events',
      visibility: 'visible',
      order_index: 5,
      size: 'wide',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'device_control',
      visibility: 'visible',
      order_index: 6,
      size: 'tall',
      is_pinned: false,
      sort_mode: 'most_used',
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    },
    {
      widget_key: 'health_activity',
      visibility: 'visible',
      order_index: 7,
      size: 'medium',
      is_pinned: false,
      sort_mode: null,
      pinned_devices: [],
      config: {},
      updated_at: Date.now(),
    }
  ];
  quickAssistantEnabled = false;
};

/** Notes fixtures shared by the notes page tests. */
export const notesFixtures = [
  { title: 'Shared Checklist', path: 'Notes/Shared Checklist.md', size: 64, modified: '2026-05-10T12:00:00.000Z' },
  { title: 'Trip ideas', path: 'Notes/Trip ideas.md', size: 48, modified: '2026-05-09T12:00:00.000Z' },
];
export const notesWriteCalls: Array<{ title?: string; content?: string }> = [];
export const notesReadCalls: Array<{ title?: string }> = [];
/** What the fake Nextcloud stores for each fixture note, header included. */
function noteFixtureText(title?: string): string {
  if (title === 'Trip ideas') return '# Trip ideas\nCategory: Notes\n\nSedona in the fall, then the coast.';
  if (title === 'Weekend plans') return '# Weekend plans\nCategory: Notes\n\nHike #outdoors with the family #outdoors';
  return '# Shared Checklist\nCategory: Notes\n\n- [ ] Pick up groceries\n- [x] Take out recycling';
}
export const notesCheckOffCalls: Array<{ item?: string }> = [];
export const notesDeleteCalls: Array<{ path?: string; title?: string }> = [];
export const notesMoveCalls: Array<{ path?: string; destination?: string }> = [];
export const notesDuplicateCalls: Array<{ path?: string; title?: string }> = [];
export const notesMetaWrites: Array<{ meta?: unknown }> = [];
export const notesEmptyTrashCalls: number[] = [];
/**
 * Each note's version in the fake Nextcloud (the ETag is `"v<n>"`, 1 when
 * unset). A test bumps one to model an edit made on another device; a write
 * whose `if_match` names an older version is refused as a conflict.
 */
export const notesVersions: Record<string, number> = {};
const noteEtag = (path?: string) => `"v${notesVersions[path ?? ''] ?? 1}"`;
/** The hidden Notes/.jarvis-notes.json the fake Nextcloud holds. */
let notesIndexFixture: { version: number; notes: Record<string, unknown> } = { version: 1, notes: {} };
/** What the fake Nextcloud's index says now (moves update it, as the real server does). */
export const notesIndexNow = () => notesIndexFixture;
const NOTES_FIXTURE_BASE = notesFixtures.map((note) => ({ ...note }));

const userThemePref = {  theme_id: 'aurora',
  packs: [] as unknown[],
};

export const userActivitySharing = {
  enabled: false,
  audience: 'circle' as 'circle' | 'users',
  user_ids: [] as string[],
  share: ['totals'],
};

let telemetrySchedules: Array<{
  id: string;
  user: string;
  type: 'health' | 'power';
  period: 'daily' | 'weekly' | 'monthly' | 'yearly';
  run_at: string;
  timezone: string;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  attempts: number;
}> = [];

const telemetryReports: Array<{
  id: string;
  user: string;
  type: 'health' | 'power';
  period: 'daily' | 'weekly' | 'monthly' | 'yearly';
  status: string;
  analysis: string | null;
  stats: Record<string, unknown>;
  generated_at: string;
}> = [
  {
    id: 'report-1',
    user: 'default',
    type: 'health',
    period: 'daily',
    status: 'ready',
    analysis: 'You hit your step goal three days in a row.',
    stats: {},
    generated_at: '2026-05-10T20:00:00+00:00',
  },
];

const telemetryNotifications: Array<{
  id: string;
  kind: string;
  title: string;
  report_type?: string;
  period?: string;
  created_at: string;
  read: boolean;
}> = [
  {
    id: 'note-1',
    kind: 'report_ready',
    title: 'Your daily health report is ready',
    report_type: 'health',
    period: 'daily',
    created_at: '2026-05-10T20:00:00+00:00',
    read: false,
  },
];

export const server = setupServer(
  ...mediaHandlers,
  ...curatorWorkspaceHandlers,
  // No deploy under way: Caddy answers 404 when there is no status file.
  http.get('/api/changelog', () => HttpResponse.json({ deploys: [], more: false })),
  http.get('/api/celebrations/cards', () => HttpResponse.json({ cards: [] })),
  http.get('/api/health/clinician-export/consent', () =>
    HttpResponse.json({ consented: false, consented_at: null, include_cycle: false, cycle_allowed: false })),
  http.get('/api/deploy-status', () => new HttpResponse(null, { status: 404 })),
  // The local AI is up: no offline banner (tests that need it down answer this themselves).
  http.get('/api/status/local-ai', () => HttpResponse.json({ local_ai: { state: 'up', offline: false, since: null, message: null, still_working: [] }, backends: {}, any_offline: false })),
  http.post('/api/auth/login', async () => HttpResponse.json({ api_key: 'test-token', username: 'default', is_admin: true })),
  http.get('/api/users/me', () => HttpResponse.json(users[0])),
  // The Music Assistant accounts card reads the Home Assistant link status
  // (docs/UNIFIED_LOGIN.md); not linked by default, a test that needs a link
  // answers it itself. Never carries a token.
  http.get('/api/media/music-assistant/hub-link/status', () => HttpResponse.json({
    status: 'SUCCESS', connected: false, hub_url: 'http://homehub.example.test:8123', sso_available: false,
  })),
  // Both home integrations on, as in a full install; a test that needs one off answers it itself.
  http.get('/api/integrations/status', () => HttpResponse.json({ homehub: { enabled: true }, home_assistant: { enabled: true } })),
  // Signed media token for cover art (lib/mediaToken.ts).
  http.post('/api/media/token', () => HttpResponse.json({ token: 'mt-1', user: 'alice', expires_at: Math.floor(Date.now() / 1000) + 3600 })),
  // Notice categories: nothing saved yet, so every kind is on.
  http.get('/api/users/me/notification-preferences', () => HttpResponse.json({})),
  http.put('/api/users/me/notification-preferences', async ({ request }) => HttpResponse.json((await request.json()) as Record<string, boolean>)),
  http.get('/api/push/up', () => HttpResponse.json([])),
  http.get('/api/users/service-defaults', () => HttpResponse.json({ ha_url: 'https://ha.example.com', nextcloud_url: 'https://cloud.example.com' })),
  http.get('/api/users/me/theme', () => HttpResponse.json({
    status: 'SUCCESS',
    ...userThemePref,
  })),
  http.put('/api/users/me/theme', async ({ request }) => {
    const body = await request.json() as { theme_id?: string; packs?: unknown[] };
    if (body.theme_id !== undefined) userThemePref.theme_id = body.theme_id;
    if (body.packs !== undefined) userThemePref.packs = body.packs;
    return HttpResponse.json({
      status: 'SUCCESS',
      ...userThemePref,
    });
  }),
  http.get('/api/users/me/activity-sharing', () => HttpResponse.json({
    status: 'SUCCESS',
    ...userActivitySharing,
  })),
  // Narrow, non-admin-reachable recipient list. The caller (`default`) is
  // excluded server-side, so only the other household accounts appear.
  http.get('/api/users/sharing-recipients', () => HttpResponse.json([
    { username: 'alex', display_name: 'Alex' },
    { username: 'sam', display_name: 'Sam' },
  ])),
  http.put('/api/users/me/activity-sharing', async ({ request }) => {
    const body = await request.json() as Partial<typeof userActivitySharing>;
    if (body.enabled !== undefined) userActivitySharing.enabled = body.enabled;
    if (body.audience !== undefined) userActivitySharing.audience = body.audience;
    if (body.user_ids !== undefined) userActivitySharing.user_ids = body.user_ids;
    if (body.share !== undefined) userActivitySharing.share = body.share;
    return HttpResponse.json({
      status: 'SUCCESS',
      ...userActivitySharing,
    });
  }),
  http.get('/api/telemetry/schedules', () => HttpResponse.json({ status: 'SUCCESS', jobs: telemetrySchedules })),
  http.put('/api/telemetry/schedules', async ({ request }) => {
    const body = await request.json() as {
      type: 'health' | 'power';
      period: 'daily' | 'weekly' | 'monthly' | 'yearly';
      run_at: string;
      timezone: string;
      enabled: boolean;
    };
    const existing = telemetrySchedules.find(
      (j) => j.type === body.type && j.period === body.period
    );
    const job = {
      id: existing?.id ?? `job-${body.type}-${body.period}`,
      user: 'default',
      type: body.type,
      period: body.period,
      run_at: body.run_at,
      timezone: body.timezone,
      enabled: body.enabled,
      next_run_at: '2026-05-10T21:00:00+00:00',
      last_run_at: null,
      last_status: null,
      last_error: null,
      attempts: 0,
    };
    if (existing) Object.assign(existing, job);
    else telemetrySchedules.push(job);
    return HttpResponse.json({ status: 'SUCCESS', job });
  }),
  http.delete('/api/telemetry/schedules/:jobId', ({ params }) => {
    const index = telemetrySchedules.findIndex((j) => j.id === params.jobId);
    if (index >= 0) telemetrySchedules.splice(index, 1);
    return HttpResponse.json({ status: 'SUCCESS', deleted: params.jobId });
  }),
  http.post('/api/telemetry/reports/request', () =>
    HttpResponse.json({ status: 'QUEUED', job_id: 'job-manual' })
  ),
  http.get('/api/telemetry/reports', () =>
    HttpResponse.json({ status: 'SUCCESS', reports: telemetryReports })
  ),
  http.get('/api/telemetry/reports/latest', () =>
    HttpResponse.json({ status: 'SUCCESS', report: telemetryReports[0] ?? null })
  ),
  http.get('/api/telemetry/notifications', () =>
    HttpResponse.json({ status: 'SUCCESS', notifications: telemetryNotifications })
  ),
  // Family hub dashboard widgets.
  http.get('/api/geo/stars', () =>
    HttpResponse.json({ user_id: 'default', stars: 4, grants: [] })
  ),
  http.get('/api/geo/awards', () =>
    HttpResponse.json({ user_id: 'default', stars: 4, awards: [] })
  ),
  http.get('/api/frames', () => HttpResponse.json({ frames: [] })),
  http.get('/api/memories/albums', () => HttpResponse.json({ albums: [] })),
  http.get('/api/memories/stories', () => HttpResponse.json({ sources: {}, stories: [], hidden: [] })),
  http.get('/api/memories/photos', () =>
    HttpResponse.json({ sources: {}, total: 0, months: [], offset: 0, next_offset: null, photos: [], on_this_day: [] })
  ),
  http.get('/api/geo/allowances', () =>
    HttpResponse.json({ rules: [], today: '2026-05-06' })
  ),
  http.get('/api/integrations/skylight/chores', () =>
    HttpResponse.json({ status: 'SUCCESS', chores: [] })
  ),
  http.get('/api/bible/daily', () =>
    HttpResponse.json({
      day: '2026-05-06',
      verse_of_day: { reference: 'Psalm 23:1', text: 'The LORD is my shepherd; I shall not want.' },
      devotional: { entry: null },
      sources: [],
    })
  ),
  http.get('/api/geo/achievements', () =>
    HttpResponse.json({
      user_id: 'default',
      earned: [
        { id: 'first_steps', name: 'First Steps', description: 'Record your first steps', points: 1, earned_on: '2026-09-20' },
        { id: 'goal_1', name: 'Goal Day', description: 'Hit your daily step goal', points: 3, earned_on: '2026-09-22' },
      ],
      next_up: [
        { id: 'goal_streak_7', name: 'Week of Wins', description: 'Seven days running', points: 20, current: 3, target: 7, remaining: 4, percent: 43 },
      ],
      points: 4,
      goals: { daily_steps: 10000, weekly_steps: 70000, workouts_per_week: 4, weekly_distance_miles: 15 },
    })
  ),
  http.get('/api/geo/goals', () =>
    HttpResponse.json({
      user_id: 'default',
      goals: { daily_steps: 10000, weekly_steps: 70000, workouts_per_week: 4, weekly_distance_miles: 15 },
    })
  ),
  http.put('/api/geo/goals', async ({ request }) => {
    const body = await request.json() as { goals?: Record<string, number> };
    return HttpResponse.json({
      user_id: 'default',
      goals: { daily_steps: 10000, weekly_steps: 70000, workouts_per_week: 4, weekly_distance_miles: 15, ...(body.goals ?? {}) },
    });
  }),
  http.get('/api/telemetry/push/key', () =>
    HttpResponse.json({ status: 'SUCCESS', public_key: 'test-vapid-public-key' })
  ),  http.post('/api/telemetry/push/subscribe', () => HttpResponse.json({ status: 'SUCCESS' })),
  http.post('/api/telemetry/push/unsubscribe', () =>
    HttpResponse.json({ status: 'SUCCESS', removed: true })
  ),
  http.get('/api/users', () => HttpResponse.json(users)),
  // No sign-in reset has happened in the default household (Admin > Security reads it).
  http.get('/api/users/security/sign-in-reset/last', () => HttpResponse.json(null)),
  http.post('/api/users', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    const created = {
      id: users.length + 1,
      display_name: body.display_name || body.full_name || body.username,
      is_system_default: false,
      ...body,
    };
    users.push(created);
    discoveredUsers = discoveredUsers.filter((user) => user.username !== body.username);
    return HttpResponse.json(created);
  }),
  http.patch('/api/users/:username', async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    const username = String(params.username);
    users = users.map((user) => user.username === username ? { ...user, ...body } : user);
    return HttpResponse.json(users.find((user) => user.username === username));
  }),
  http.delete('/api/users/:username', ({ params }) => {
    const username = String(params.username);
    users = users.filter((user) => user.username !== username);
    delete credentialShares[username];
    return HttpResponse.json({ status: 'SUCCESS' });
  }),
  http.get('/api/users/:username/credential-shares', ({ params }) => {
    const username = String(params.username);
    return HttpResponse.json(
      credentialShares[username] ?? { username, services: [], shared_owner: 'default' },
    );
  }),
  http.put('/api/users/:username/credential-shares', async ({ params, request }) => {
    const username = String(params.username);
    const body = await request.json() as { services?: string[]; note?: string };
    const services = body.services ?? [];
    if (services.length === 0) {
      delete credentialShares[username];
    } else {
      credentialShares[username] = {
        username,
        services,
        granted_by: 'default',
        granted_at: '2026-09-28T12:00:00Z',
        note: body.note ?? null,
        shared_owner: 'default',
      };
    }
    return HttpResponse.json(
      credentialShares[username] ?? { username, services: [], shared_owner: 'default' },
    );
  }),
  // Admin > Users & Devices mounts the shared-device and voice recognition panels.
  http.get('/api/admin/hub-devices', () => HttpResponse.json({ devices: [] })),
  http.get('/api/admin/voice', () => HttpResponse.json({
    calibration: {
      status: 'default', threshold: 0.8, margin: 0.04, people: 0,
      same_speaker: null, other_speaker: null, per_person: [],
    },
    min_samples: 3,
    people: [],
    candidates: [],
  })),
  http.get('/api/auth/discover', () => {
    console.log('[MSW] /api/auth/discover called, discoveredUsers:', JSON.stringify(discoveredUsers));
    return HttpResponse.json({
      users: discoveredUsers,
      warnings: [],
      errors: [],
    });
  }),
  http.get('/api/users/devices', () => HttpResponse.json(devices)),
  http.post('/api/users/devices', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    // One row per (device, user), like Identity: sharing adds, never moves.
    const existing = devices.find((device) => device.device_id === body.device_id && device.username === body.username);
    if (existing) return HttpResponse.json(existing);
    const user = users.find((entry) => entry.username === body.username);
    const saved = {
      id: devices.length + 1,
      device_id: body.device_id,
      user_id: user?.id || 1,
      username: body.username,
    };
    devices = [...devices, saved];
    return HttpResponse.json(saved);
  }),
  http.delete('/api/devices/:deviceId', ({ params, request }) => {
    const deviceId = decodeURIComponent(String(params.deviceId));
    const username = new URL(request.url).searchParams.get('username');
    devices = devices.filter((device) => device.device_id !== deviceId || (username !== null && device.username !== username));
    return HttpResponse.json({ status: 'SUCCESS' });
  }),
  http.get('/api/users/roles', () => HttpResponse.json({
    permissions: [
      { key: 'devices.use_all', description: 'Control every device that is not locked' },
      { key: 'devices.assign', description: 'Choose who can use each device' },
    ],
    roles: [{ id: 1, name: 'Home manager', description: 'Runs the house.', permissions: ['devices.use_all', 'devices.assign'], builtin: true, members: [] }],
  })),
  http.post('/api/discovery/sync', () => HttpResponse.json({ status: 'SUCCESS', entities_count: devices.length })),
  http.get('/api/settings', () => HttpResponse.json(settings)),
  // No household zone set and no TZ: the server names all three sources instead of guessing.
  http.get('/api/household-timezone', () => HttpResponse.json({
    zone: null, source: null, setting: '', from_location: false, env_tz: '', location_set: false,
    error: 'No time zone: set the household time zone, TZ in .env, or derive it from the home location.',
    order: ['household setting', 'TZ in .env', 'home location'],
  })),
  http.patch('/api/settings/:key', async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    const key = String(params.key);
    const existing = settings.find((setting) => setting.key === key);
    const saved = { key, value: body.value, description: existing?.description || null };
    settings = existing
      ? settings.map((setting) => setting.key === key ? saved : setting)
      : [...settings, saved];
    return HttpResponse.json(saved);
  }),
  http.post('/api/settings', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    for (const [key, value] of Object.entries(body)) {
      const existing = settings.find((setting) => setting.key === key);
      const saved = { key, value: String(value ?? ''), description: existing?.description || null };
      settings = existing
        ? settings.map((setting) => setting.key === key ? saved : setting)
        : [...settings, saved];
    }
    return HttpResponse.json({ status: 'SUCCESS' });
  }),
  http.get('/info', () => HttpResponse.json({ service: 'gateway', version: '0.0.0', git_sha: 'abc1234', git_branch: 'unknown', build_date: '' })),
  http.get('/health/ready', () => HttpResponse.json({
    status: 'READY',
    services: {
      gateway: 'OK',
      identity: 'OK',
      execution: 'OK',
      workspace_runtime: 'OK',
    },
  })),
  http.get('/api/workspaces', () => HttpResponse.json({
    status: 'SUCCESS',
    workspaces: [
      { id: 'ws1', display_name: 'SharedLLM', local_path: 'SharedLLM', resolved_path: '/workspace/SharedLLM', available: true, scope: 'system', capabilities: [], sync_mode: 'local_git_authoritative', auto_pull_enabled: false },
    ],
  })),
  http.get('/api/admin/logs', () => HttpResponse.json(logs)),
  http.post('/api/admin/tests/smoke', () => HttpResponse.json({
    status: 'SUCCESS',
    passed: true,
    results: 'PASS: health\nPASS: discovery\nPASS: smoke',
  })),
  http.get('/api/users/me/keys', () => HttpResponse.json(apiKeys)),
  http.post('/api/users/me/keys', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    const key = {
      id: apiKeys.length + 1,
      label: body.label || 'New Key',
      prefix: 'sk-test',
      key: 'sk-test-generated-key',
      created_at: '2026-05-06T02:00:00',
    };
    apiKeys.push(key);
    return HttpResponse.json(key);
  }),
  http.delete('/api/users/me/keys/:keyId', ({ params }) => {
    apiKeys = apiKeys.filter((key) => String(key.id) !== String(params.keyId));
    return HttpResponse.json({ success: true });
  }),
  http.get('/api/user-panel/devices', () => HttpResponse.json([])),
  http.patch('/api/user-panel/devices/:deviceKey', async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    return HttpResponse.json({
      device_key: params.deviceKey,
      kind: body.kind || 'assistant',
      label: body.label || '',
      owner_username: body.owner_username || null,
      registered_by: 'admin',
    });
  }),
  http.get('/api/communication/timers', () => HttpResponse.json(timers)),
  // Settings > Alarms: the person's default snooze length and wake music.
  http.get('/api/users/:username/alarm-settings', ({ params }) => HttpResponse.json({
    username: params.username === 'me' ? 'default' : params.username,
    settings: alarmSettings,
    can_change: true,
    managed_by_parent: false,
  })),
  http.put('/api/users/:username/alarm-settings', async ({ request }) => {
    const body = await request.json() as { settings?: Record<string, unknown> } & Record<string, unknown>;
    const changes = (body.settings && typeof body.settings === 'object' ? body.settings : body) as Record<string, unknown>;
    if (typeof changes.default_snooze_minutes === 'number') {
      alarmSettings = { ...alarmSettings, default_snooze_minutes: changes.default_snooze_minutes };
    }
    if (changes.music && typeof changes.music === 'object') {
      alarmSettings = { ...alarmSettings, music: changes.music as Record<string, string> };
    }
    return HttpResponse.json({ username: 'default', settings: alarmSettings, can_change: true, managed_by_parent: false });
  }),
  http.get('/api/communication/timers/devices', () => HttpResponse.json({
    devices: [
      { id: 'phone', name: 'Mobile App (Phone Alarm)', kind: 'mobile', has_speaker: true, has_screen: true },
      { id: 'esphome:kitchen_display', name: 'Kitchen Display (ESPHome)', kind: 'esphome', has_speaker: false, has_screen: true, esphome_script: 'flash_screen' },
      { id: 'media_player.kitchen_speaker', name: 'Kitchen Speaker', kind: 'ha_media_player', has_speaker: true, has_screen: false },
    ],
  })),
  http.post('/api/communication/timers', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    if (body.action && body.action !== 'add') {
      if (body.action === 'pause') {
        timers = timers.map((t) => (t.id === body.id || t.title === body.title ? { ...t, active: false, paused_at: '2026-05-06T18:55:00' } : t));
      } else if (body.action === 'resume' || body.action === 'reset') {
        timers = timers.map((t) => (t.id === body.id || t.title === body.title ? { ...t, active: true, paused_at: undefined } : t));
      }
      return HttpResponse.json({ status: 'SUCCESS', message: `Timer action ${String(body.action)} completed.`, service: `timer_${String(body.action)}` });
    }
    const timer = {
      id: `timer-${timers.length + 1}`,
      type: (body.type as string) || 'timer',
      title: (body.title as string) || 'Untitled',
      expires_at: '2026-05-06T19:00:00',
      active: true,
      scope: body.scope as string | undefined,
      emoji: body.emoji as string | undefined,
      sound: body.sound as string | undefined,
      target_device: body.target_device as string | undefined,
      target_devices: body.target_devices as string[] | undefined,
      flash_screen: body.flash_screen as boolean | undefined,
      esphome_script: body.esphome_script as string | undefined,
      recurrence: body.recurrence as string | undefined,
      // Whose device an alarm is for (a parent setting one on a child's phone)
      // and who set it; mirrors services/execution/handlers/timer.py.
      target_user: (body.target_user as string | undefined) ?? undefined,
      created_by: body.target_user ? 'default' : undefined,
      // Execution stores the rich alarm experience and the alarm's own snooze
      // length and lists both back to the panel.
      alarm_content: body.alarm_content as Array<Record<string, unknown>> | undefined,
      snooze_minutes: body.snooze_minutes as number | undefined,
    };
    timers = [...timers, timer];
    return HttpResponse.json({
      status: 'SUCCESS',
      message: `Set timer '${timer.title}'.`,
      service: 'timer_add',
      detail: { timer_id: timer.id, expires_at: timer.expires_at },
    });
  }),
  http.delete('/api/communication/timers', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    timers = timers.filter((timer) => (body.id ? timer.id !== body.id && timer.title !== body.title : timer.title !== body.title));
    return HttpResponse.json({ status: 'SUCCESS', message: 'Deleted timer.', service: 'timer_delete' });
  }),
  http.get('/api/communication/calendar/calendars', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Available Calendars:\n- Family\n- Work',
    service: 'calendar_list',
  })),
  http.get('/api/communication/calendar/events', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Upcoming Events:\n- [2026-05-06 06:00 PM] Family Sync (Family)',
    service: 'calendar_read',
  })),
  http.post('/api/communication/calendar/events', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Added event.',
    service: 'calendar_add',
  })),
  http.post('/api/communication/notes/create', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Note created.',
    service: 'note_create',
  })),
  http.post('/api/communication/notes/read', async ({ request }) => {
    const body = await request.json() as { title?: string; path?: string };
    notesReadCalls.push(body);
    return HttpResponse.json({
      status: 'SUCCESS',
      message: noteFixtureText(body?.title),
      service: 'note_read',
      detail: { etag: noteEtag(body?.path) },
    });
  }),
  http.post('/api/communication/notes/list', async ({ request }) => {
    const body = await request.json() as { previews?: boolean };
    const notes = body?.previews
      ? notesFixtures.map((n) => ({ ...n, content: noteFixtureText(n.title) }))
      : notesFixtures;
    return HttpResponse.json({ status: 'SUCCESS', message: 'Notes listed', detail: { notes, directories: ['Notes'] } });
  }),
  http.post('/api/communication/notes/write', async ({ request }) => {
    const body = await request.json() as { title?: string; content?: string; path?: string; category?: string; if_match?: string };
    notesWriteCalls.push(body);
    if (body.path && body.if_match && body.if_match !== noteEtag(body.path)) {
      return HttpResponse.json({
        status: 'FAILURE',
        message: 'This note changed somewhere else since it was opened, so it was not overwritten.',
        service: 'note_write',
        detail: { conflict: true, path: body.path },
      });
    }
    const path = body.path ?? `${body.category ?? 'Notes'}/${body.title ?? 'untitled'}.md`;
    notesVersions[path] = (notesVersions[path] ?? 1) + 1;
    return HttpResponse.json({ status: 'SUCCESS', message: 'Note saved.', service: 'note_write', detail: { path, etag: noteEtag(path) } });
  }),
  http.post('/api/communication/notes/check_off', async ({ request }) => {
    const body = await request.json() as { item?: string };
    notesCheckOffCalls.push(body);
    return HttpResponse.json({ status: 'SUCCESS', message: 'Toggled.', service: 'note_check_off' });
  }),
  http.post('/api/communication/notes/append', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Note appended.',
    service: 'note_append',
  })),
  http.post('/api/communication/notes/delete', async ({ request }) => {
    const body = await request.json() as { path?: string; title?: string };
    notesDeleteCalls.push(body);
    if (body.path) {
      const index = notesFixtures.findIndex((note) => note.path === body.path);
      if (index >= 0) notesFixtures.splice(index, 1);
    }
    return HttpResponse.json({ status: 'SUCCESS', message: 'Note deleted.', service: 'note_delete' });
  }),
  http.post('/api/communication/notes/meta', async ({ request }) => {
    const body = await request.json() as { write?: boolean; meta?: { version?: number; notes?: Record<string, unknown> } };
    if (body.write) {
      notesMetaWrites.push({ meta: body.meta });
      notesIndexFixture = {
        version: body.meta?.version ?? 1,
        notes: body.meta?.notes ?? {},
      };
    }
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Notes index ready.',
      service: 'note_meta_read',
      detail: { meta: notesIndexFixture, path: 'Notes/.jarvis-notes.json' },
    });
  }),
  http.post('/api/communication/notes/move', async ({ request }) => {
    const body = await request.json() as { path?: string; destination?: string };
    notesMoveCalls.push(body);
    const note = notesFixtures.find((item) => item.path === body.path);
    if (note && body.destination) note.path = body.destination;
    // As the real server does: the note's index entry follows it, recording
    // where it came from when it goes into the Archive or the Trash.
    if (body.path && body.destination) {
      const shelved = (p: string) => p.startsWith('Notes/Archive/') || p.startsWith('Notes/Trash/');
      const notes = { ...notesIndexFixture.notes };
      const entry = { ...((notes[body.path] as Record<string, unknown> | undefined) ?? {}) };
      delete notes[body.path];
      if (shelved(body.destination)) {
        if (!(shelved(body.path) && entry.previousPath)) entry.previousPath = body.path;
        notes[body.destination] = entry;
      } else {
        delete entry.previousPath;
        if (Object.keys(entry).length) notes[body.destination] = entry;
      }
      notesIndexFixture = { ...notesIndexFixture, notes };
    }
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Note moved.',
      service: 'note_move',
      detail: { path: body.destination, from: body.path },
    });
  }),
  http.post('/api/communication/notes/duplicate', async ({ request }) => {
    const body = await request.json() as { path?: string; title?: string };
    notesDuplicateCalls.push(body);
    const source = notesFixtures.find((item) => item.path === body.path);
    const title = body.title || `${source?.title ?? 'Note'} (copy)`;
    const folder = source?.path.split('/').slice(0, -1).join('/') || 'Notes';
    notesFixtures.push({ title, path: `${folder}/${title}.md`, size: source?.size ?? 0, modified: new Date().toISOString() });
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Note duplicated.',
      service: 'note_duplicate',
      detail: { path: `${folder}/${title}.md`, title },
    });
  }),
  http.post('/api/communication/notes/empty_trash', () => {
    notesEmptyTrashCalls.push(Date.now());
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Trash emptied.',
      service: 'note_empty_trash',
      detail: { deleted: [] },
    });
  }),
  http.post('/api/communication/announcements', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Announcement sent.',
    service: 'announce',
  })),
  http.get('/api/communication/talk/conversations', () => HttpResponse.json({
    status: 'SUCCESS',
    message: `Loaded ${talkConversations.length} conversation(s).`,
    service: 'talk_list',
    detail: { conversations: talkConversations },
  })),
  http.get('/api/communication/talk/people', ({ request }) => {
    const q = (new URL(request.url).searchParams.get('search') || '').toLowerCase();
    const people = [
      { id: 'alex', label: 'Alex' },
      { id: 'sam', label: 'Sam' },
    ].filter((p) => p.label.toLowerCase().includes(q));
    return HttpResponse.json({ status: 'SUCCESS', message: `${people.length} match(es).`, service: 'talk_people', detail: { people } });
  }),
  http.post('/api/communication/talk/conversations/open', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    let conversation = talkConversations.find((item) => item.token === body.token);
    if (!conversation && body.target_user) {
      conversation = {
        id: talkConversations.length + 1,
        token: `dm-${String(body.target_user)}`,
        display_name: `DM ${String(body.target_user)}`,
        name: '',
        description: '',
        unread_messages: 0,
        last_activity: 1715002000,
        last_message: '',
      };
      talkConversations = [conversation, ...talkConversations];
      talkMessages[String(conversation.token)] = [];
    }
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Opened conversation.',
      service: 'talk_open',
      detail: { conversation },
    });
  }),
  http.get('/api/communication/talk/messages', ({ request }) => {
    const url = new URL(request.url);
    const token = url.searchParams.get('token') || '';
    return HttpResponse.json({
      status: 'SUCCESS',
      message: `Loaded ${(talkMessages[token] || []).length} message(s).`,
      service: 'talk_messages',
      detail: { messages: talkMessages[token] || [] },
    });
  }),
  http.post('/api/communication/talk/messages', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    const token = String(body.token);
    const entry = {
      id: Date.now(),
      token,
      actor_type: 'users',
      actor_id: 'default',
      actor_display_name: 'Shared/Default User',
      timestamp: 1715003000,
      message_type: 'comment',
      system_message: '',
      message: String(body.message || ''),
      is_replyable: true,
    };
    talkMessages[token] = [...(talkMessages[token] || []), entry];
    talkConversations = talkConversations.map((conversation) =>
      conversation.token === token
        ? { ...conversation, last_message: entry.message, last_activity: entry.timestamp }
        : conversation,
    );
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Chat message sent.',
      service: 'talk_send',
      detail: { message_record: entry },
    });
  }),
  http.get('/api/communication/talk/polls', () =>
    HttpResponse.json({ status: 'SUCCESS', service: 'talk_polls', detail: { polls: talkPolls } })
  ),
  http.post('/api/communication/talk/polls/create', async ({ request }) => {
    const body = await request.json() as { question?: string; options?: string[] };
    const poll = {
      id: 100 + talkPolls.length,
      question: body.question,
      status: 0,
      options: (body.options || []).map((label, index) => ({ id: index + 1, label, numVotes: 0 })),
    };
    talkPolls = [poll, ...talkPolls];
    return HttpResponse.json({ status: 'SUCCESS', service: 'talk_create_poll', detail: { poll } });
  }),
  http.post('/api/communication/talk/polls/vote', async ({ request }) => {
    const body = await request.json() as { poll_id?: number; option_id?: number };
    talkPolls = talkPolls.map((poll) => {
      if (poll.id !== body.poll_id) return poll;
      const options = (poll.options as Array<Record<string, unknown>>).map((option) =>
        option.id === body.option_id ? { ...option, numVotes: Number(option.numVotes || 0) + 1 } : option
      );
      return { ...poll, options };
    });
    return HttpResponse.json({ status: 'SUCCESS', service: 'talk_vote_poll', detail: { poll: talkPolls.find((p) => p.id === body.poll_id) } });
  }),
  http.get('/api/communication/talk/reactions', () =>
    HttpResponse.json({
      status: 'SUCCESS',
      service: 'talk_reactions',
      detail: {
        reactions: { '\u2764\ufe0f': 1 },
        reactions_self: [],
        reactors: { '\u2764\ufe0f': [{ actor_type: 'users', actor_id: 'sam', display_name: 'Sam' }] },
      },
    })
  ),
  // As execution answers: counts per emoji, my own, and who (Talk's {emoji: [actors]} reshaped).
  // Stored on the message, like Talk, so the refetch after a reaction still carries it.
  http.post('/api/communication/talk/react', async ({ request }) => {
    const body = await request.json() as { token?: string; message_id?: number; reaction?: string };
    return HttpResponse.json({ status: 'SUCCESS', service: 'talk_react', detail: mockReaction(body, true) });
  }),
  http.post('/api/communication/talk/unreact', async ({ request }) => {
    const body = await request.json() as { token?: string; message_id?: number; reaction?: string };
    return HttpResponse.json({ status: 'SUCCESS', service: 'talk_unreact', detail: mockReaction(body, false) });
  }),
  http.post('/api/communication/talk/voice', async ({ request }) => {
    const body = await request.json() as Record<string, unknown>;
    const token = String(body.token);
    const caption = String(body.caption || 'Voice message');
    const entry = {
      id: Date.now() + 1,
      token,
      actor_type: 'users',
      actor_id: 'default',
      actor_display_name: 'Shared/Default User',
      timestamp: 1715004000,
      message_type: 'voice-message',
      system_message: '',
      message: caption,
      is_replyable: true,
    };
    talkMessages[token] = [...(talkMessages[token] || []), entry];
    talkConversations = talkConversations.map((conversation) =>
      conversation.token === token
        ? { ...conversation, last_message: caption, last_activity: entry.timestamp }
        : conversation,
    );
    return HttpResponse.json({
      status: 'SUCCESS',
      message: 'Voice message sent to Nextcloud Talk.',
      service: 'talk_send_voice',
      detail: { path: '/Talk Uploads/voice-message.webm' },
    });
  }),
  http.get('/api/docs/:docName', () => HttpResponse.json({ content: '# Docs\n\nUseful documentation.' })),
  http.post('/api/auth/test-connection', () => HttpResponse.json({ status: 'SUCCESS', message: 'Connected' })),
  // Which Music Assistant the signed-in person uses (identity; never a token). Made-up values.
  http.get('/api/auth/music-assistant/status', () => HttpResponse.json({
    server: 'household', login: 'own', url: 'http://music.example.test:8095', own_url: null,
    household_url: 'http://music.example.test:8095', household_error: null, can_use_household: false,
    note: 'Music Assistant keeps play history, resume points and playback speed for each person; favourites, the library and playlists are shared by everyone on the same server.',
    ma_username: 'testuser', state: 'ok', message: 'Connected as testuser.',
  })),
  http.post('/api/users/me/enroll', () => HttpResponse.json({ status: 'SUCCESS', message: 'Enrolled' })),
  http.post('/api/auth/import/nextcloud', () => HttpResponse.json({ status: 'SUCCESS', message: 'Users imported from Nextcloud' })),
  http.post('/api/storage/list', () => HttpResponse.json({
    status: 'SUCCESS',
    entries: [
      { path: '/Notes', name: 'Notes', is_dir: true, size: null, indexed: false },
      { path: '/test.txt', name: 'test.txt', is_dir: false, size: 1024, indexed: true },
    ]
  })),
  http.post('/api/storage/index', () => HttpResponse.json({
    status: 'ACCEPTED',
    message: 'Indexing started'
  })),
  http.get('/api/storage/stats', () => HttpResponse.json({
    total_chunks: 1234,
    total_documents: 42,
    last_indexed: '2026-05-06T10:00:00Z',
    providers: ['nextcloud'],
    breakdown: { home_assistant: { chunks: 500, documents: 200 }, notes: { chunks: 200, documents: 50 } }
  })),
  http.get('/api/storage/collection/:name', () => HttpResponse.json({ items: [] })),
  // Wake word calibration (the Echo's device page): no calibration data by default, so the section stays
  // quiet; a test that needs it answers the endpoint itself.
  http.get('/api/homehub/wake-calibration/:entryId', () => HttpResponse.json({ status: 'SUCCESS', calibration: null })),

  // Media groups / light groups / light patterns
  http.get('/api/homehub/light_groups', () => HttpResponse.json({ groups: [], lights: [], areas: [] })),
  http.get('/api/homehub/breaker_groups', () => HttpResponse.json({ breaker_groups: [] })),
  http.get('/api/groups/patterns', () => HttpResponse.json({ patterns: [] })),
  http.post('/api/groups/patterns', () => HttpResponse.json({ status: 'SUCCESS', message: 'Pattern created' })),
  http.delete('/api/groups/patterns/:name', () => HttpResponse.json({ status: 'SUCCESS', message: 'Pattern deleted' })),
  http.post('/execute/groups/lights', () => HttpResponse.json({ status: 'SUCCESS', message: 'Pattern executed' })),

  // Telemetry
  http.get('/api/telemetry/enroll', () => HttpResponse.json({ enrollments: [] })),
  http.post('/api/telemetry/enroll', () => HttpResponse.json({ status: 'SUCCESS', message: 'Device enrolled' })),
  http.delete('/api/telemetry/enroll/:entityId', () => HttpResponse.json({ status: 'SUCCESS', message: 'Device unenrolled' })),
  http.post('/api/telemetry/analyze', () => HttpResponse.json({ status: 'SUCCESS', message: 'Analysis queued' })),

  // Screen-time status (used by member page hooks)
  http.get('/api/screen-time/:username/status', () => HttpResponse.json({
    username: 'taylor',
    device_kinds: ['phone'],
    locked: false,
    protection: { enabled: false },
    requests: [],
    chore_checks: [],
  })),

  // Intercom
  http.get('/api/intercom/sessions', () => HttpResponse.json([])),
  http.post('/api/intercom/sessions', () => HttpResponse.json({ session_id: 'mock-session-1', status: 'active' })),
  http.delete('/api/intercom/sessions/:sessionId', () => HttpResponse.json({ status: 'SUCCESS', message: 'Session ended' })),
  http.post('/api/intercom/broadcast', () => HttpResponse.json({ status: 'SUCCESS', targets_count: 0 })),
  http.post('/api/intercom/announce', () => HttpResponse.json({ status: 'SUCCESS', targets_count: 0 })),
  http.get('/api/intercom/config', () => HttpResponse.json({
    default_tts_engine: 'kokoro',
    default_voice: 'af_heart',
    default_volume: 0.8,
    enable_espresense_routing: true,
  })),

  // Raven endpoints
  http.get('/api/admin/raven/config', () => HttpResponse.json({
    raven_suspended: false,
    raven_scan_interval: 300,
    raven_error_threshold: 5,
    active_coding_model: 'qwen2.5-coder:7b',
    system_default_tts_voice: 'af_heart',
    system_default_tts_engine: 'kokoro',
  })),
  http.patch('/api/admin/raven/config', () => HttpResponse.json({ status: 'success' })),
  http.get('/api/admin/raven/tts/voices', () => HttpResponse.json({ status: 'success', voices: ['af_heart', 'am_adam'] })),
  http.get('/api/admin/raven/queue', () => HttpResponse.json([])),
  http.post('/api/admin/raven/queue/:id/execute', () => HttpResponse.json({ status: 'SUCCESS', message: 'Dispatched' })),
  http.get('/api/raven/missions', () => HttpResponse.json([])),
  http.post('/api/raven/missions', () => HttpResponse.json({ status: 'SUCCESS', mission: { id: 1, mission_type: 'user_task', status: 'pending', progress: 0, created_at: '2026-05-15T00:00:00Z', proposed_mission: 'test' } })),
  http.post('/api/raven/missions/:id/kill', () => HttpResponse.json({ status: 'SUCCESS', message: 'Killed' })),

  // Gateway config & models
  http.get('/api/config', () => HttpResponse.json({ config: { assistant_model: 'qwen3:8b', coding_model: 'qwen2.5-coder:7b', librarian_model: 'qwen3:8b' } })),
  http.post('/api/config', () => HttpResponse.json({ config: { assistant_model: 'qwen3:8b', coding_model: 'qwen2.5-coder:7b', librarian_model: 'qwen3:8b' } })),
  http.get('/api/config/models', () => HttpResponse.json({ models: ['qwen3:8b', 'qwen2.5-coder:7b'] })),

  // Weather: no home location by default, so widgets that read the
  // forecast render their empty state unless a test supplies one.
  http.get('/api/weather', () => HttpResponse.json({ detail: 'No home location' }, { status: 404 })),
  http.get('/api/weather/alerts', () => HttpResponse.json({ items: [] })),
  // Arcade (Family > Games): nothing published by default.
  http.get('/api/arcade/family', () => HttpResponse.json({
    success: true, arcade_available: true, play_base: '', is_admin: false, games: [], review: [], unpublished: [],
  })),
  http.get('/api/arcade/games', () => HttpResponse.json({
    success: true, arcade_available: true, play_base: '', featured_source: 'none', featured: [], games: [], count: 0,
  })),
  http.get('/api/arcade/scoreboard', () => HttpResponse.json({ success: true, arcade_available: true, players: [] })),
  http.get('/api/arcade/highscores', () => HttpResponse.json({ success: true, arcade_available: true, players: [], games: [] })),
  http.get('/api/users/me/weather', () => HttpResponse.json({ status: 'SUCCESS', location: null, units: null })),
  http.get('/api/weather/integrations', () => HttpResponse.json({
    events: ['forecast.updated', 'condition.changed', 'alert.started', 'day.completed'], services: [],
    metric_modes: ['power', 'counter', 'mean', 'on_time'], metric_aggs: [], kinds: [], stream: 'weather:events', metrics: [],
  })),
  http.get('/api/weather/correlations', () => HttpResponse.json({ units: '°F', today: '', metrics: [], insights: [] })),
  // Saved places (Wander; the Admin weather reminders pick from them).
  http.get('/api/geo/saved-places', () => HttpResponse.json({ places: [] })),

  // Widgets Settings
  http.get('/api/widgets/settings', () => HttpResponse.json({
    widgets: widgetSettings,
    quick_assistant_enabled: quickAssistantEnabled,
  })),
  http.patch('/api/widgets/settings/:widgetKey', async ({ params, request }) => {
    const body = await request.json() as Record<string, unknown>;
    const widgetKey = String(params.widgetKey);
    widgetSettings = widgetSettings.map((w) =>
      w.widget_key === widgetKey ? { ...w, ...body } : w
    );
    return HttpResponse.json({ status: 'SUCCESS' });
  }),

  // Global search (RAG)
  http.get('/api/search', () => HttpResponse.json({
    answer: 'Mocked RAG search result answer',
    files: [
      { name: 'document.txt', path: '/docs/document.txt' },
      { name: 'notes.md', path: '/Notes/notes.md' }
    ]
  })),

  // HA Entities and services
  http.post('/execute/entity/search', () => HttpResponse.json({
    status: 'SUCCESS',
    result: [
      { entity_id: 'light.living_room', friendly_name: 'Living Room Light', state: 'off', domain: 'light', area_id: 'living_room' },
      { entity_id: 'switch.coffee_maker', friendly_name: 'Coffee Maker', state: 'on', domain: 'switch', area_id: 'kitchen' },
      { entity_id: 'media_player.study_speaker', friendly_name: 'Study Speaker', state: 'playing', domain: 'media_player', area_id: 'study' }
    ]
  })),
  http.post('/execute/ha_service', () => HttpResponse.json({
    status: 'SUCCESS',
    message: 'Service called successfully'
  })),

  // Telemetry summaries
  http.get('/api/telemetry/summary/:entityId', ({ params }) => HttpResponse.json({
    entity_id: String(params.entityId),
    summary: {
      current_power_w: 120,
      peak_power_w: 350,
      avg_power_w: 150,
      availability_pct: 100,
      total_activations: 15,
      data_points: [
        { recorded_at: Math.floor(Date.now() / 1000) - 3600, power_w: 100 },
        { recorded_at: Math.floor(Date.now() / 1000), power_w: 120 }
      ]
    }
  })),

);

class MockLocalStorage {
  private store: Record<string, string> = {};

  getItem(key: string): string | null {
    return this.store[key] ?? null;
  }

  setItem(key: string, value: string): void {
    this.store[key] = String(value);
  }

  removeItem(key: string): void {
    delete this.store[key];
  }

  clear(): void {
    this.store = {};
  }

  get length(): number {
    return Object.keys(this.store).length;
  }

  key(index: number): string | null {
    const keys = Object.keys(this.store);
    return keys[index] ?? null;
  }
}

const mockLocalStorage = new MockLocalStorage();
if (typeof window !== 'undefined') {
  Object.defineProperty(window, 'localStorage', {
    value: mockLocalStorage,
    writable: true,
  });
}
if (typeof globalThis !== 'undefined') {
  Object.defineProperty(globalThis, 'localStorage', {
    value: mockLocalStorage,
    writable: true,
  });
}

// findBy*/waitFor default to 1s, which whole-page renders miss when every
// worker is busy (same contention as testTimeout in vite.config.ts).
configure({ asyncUtilTimeout: 5000 });

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));

beforeEach(() => {
  resetMockState();
  mockLocalStorage.clear();
  mockLocalStorage.setItem('jarvis_api_key', 'test-token');
  class MockMediaRecorder {
    static isTypeSupported() {
      return true;
    }
    ondataavailable: ((event: BlobEvent) => void) | null = null;
    onstop: (() => void) | null = null;
    state = 'inactive';
    constructor() {}
    start() {
      this.state = 'recording';
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable?.({ data: new Blob(['mock-audio'], { type: 'audio/webm' }) } as BlobEvent);
      this.onstop?.();
    }
  }
  Object.defineProperty(window, 'MediaRecorder', {
    writable: true,
    value: MockMediaRecorder,
  });
  Object.defineProperty(window.navigator, 'mediaDevices', {
    writable: true,
    value: {
      getUserMedia: async () => ({
        getTracks: () => [{ stop: () => undefined }],
      }),
    },
  });
});

beforeEach(() => {
  const mediaSession = {
    metadata: null,
    playbackState: 'none' as 'none' | 'playing' | 'paused',
    setActionHandler: () => {},
    clearActionHandler: () => {},
  };
  Object.defineProperty(window.navigator, 'mediaSession', {
    configurable: true,
    writable: true,
    value: mediaSession,
  });
});

afterEach(() => {
  cleanup();
  server.resetHandlers();
  // The media store is a module singleton; each test starts from a fresh one.
  resetMediaStore();
  // Attachment object URLs are cached for the life of the page. Kept across
  // tests, a picture one test loaded showed in the next without the request
  // that test waits for, so the result depended on the order tests ran in.
  resetBlobUrlCache();
  telemetrySchedules = [];
  notesWriteCalls.length = 0;
  notesCheckOffCalls.length = 0;
  notesReadCalls.length = 0;
  notesDeleteCalls.length = 0;
  notesMoveCalls.length = 0;
  notesDuplicateCalls.length = 0;
  notesMetaWrites.length = 0;
  notesEmptyTrashCalls.length = 0;
  notesIndexFixture = { version: 1, notes: {} };
  for (const path of Object.keys(notesVersions)) delete notesVersions[path];
  notesFixtures.splice(0, notesFixtures.length, ...NOTES_FIXTURE_BASE.map((note) => ({ ...note })));
});

// Timers and refetch intervals can outlive a file's tests. Once msw is closed
// their requests would go out for real, to the live gateway in native-mode
// tests (DEFAULT_SERVER_URL), so the network is shut instead.
function blockNetwork() {
  const refuse = (url: string) => new TypeError(`Network is closed after the test file finished: ${url}`);
  const blockedFetch = async (input: RequestInfo | URL) => {
    throw refuse(String(input instanceof Request ? input.url : input));
  };
  globalThis.fetch = blockedFetch as typeof fetch;
  window.fetch = blockedFetch as typeof fetch;
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (this: XMLHttpRequest, method: string, url: string | URL, ...rest: unknown[]) {
    (this as XMLHttpRequest & { _blockedUrl?: string })._blockedUrl = String(url);
    return (open as (...a: unknown[]) => void).call(this, method, url, ...rest);
  } as typeof XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.send = function (this: XMLHttpRequest & { _blockedUrl?: string }) {
    throw refuse(this._blockedUrl ?? '');
  };
}

// A file is done when its last test is, but the work its pages started is not:
// a poller's next tick, a reconnect backoff, a request still in flight whose
// catch handler logs ("[AppUpdater] APK update probe failed", "[API] Response
// error", "[MAWebPlayer] ... connection closed"). Vitest tears the worker down
// right after the file, and a console.log still on its way to the main process
// then fails the whole run, in whichever file happened to be last:
// "EnvironmentTeardownError: Closing rpc while "onUserConsoleLog" was pending".
// A timer that fires after the DOM environment is gone fails differently
// ("TypeError: URL is not a constructor"). So every timer the file starts is
// tracked, and at the end of the file the pending ones are cancelled and the
// requests in flight are let finish (and log) while the worker is still there.
// Loose signatures: the DOM and Node overloads of the timer functions do not
// overlap, and these wrappers only pass their arguments through.
type LooseFn = (...args: unknown[]) => unknown;
type TimerHost = Record<'setTimeout' | 'clearTimeout' | 'setInterval' | 'clearInterval', LooseFn>;
const liveTimers = new Map<unknown, () => void>();
const realSetTimeout = globalThis.setTimeout.bind(globalThis);

function trackTimers(target: object) {
  const host = target as unknown as TimerHost;
  const setT = host.setTimeout;
  const clearT = host.clearTimeout;
  const setI = host.setInterval;
  const clearI = host.clearInterval;
  host.setTimeout = (handler: unknown, ...rest: unknown[]) => {
    if (typeof handler !== 'function') return setT.call(host, handler, ...rest);
    const id = setT.call(host, (...a: unknown[]) => {
      liveTimers.delete(id);
      (handler as LooseFn)(...a);
    }, ...rest);
    liveTimers.set(id, () => clearT.call(host, id));
    return id;
  };
  host.clearTimeout = (id: unknown) => {
    liveTimers.delete(id);
    return clearT.call(host, id);
  };
  host.setInterval = (...args: unknown[]) => {
    const id = setI.call(host, ...args);
    liveTimers.set(id, () => clearI.call(host, id));
    return id;
  };
  host.clearInterval = (id: unknown) => {
    liveTimers.delete(id);
    return clearI.call(host, id);
  };
}
trackTimers(globalThis);
if (typeof window !== 'undefined' && window.setTimeout !== globalThis.setTimeout) trackTimers(window);

const inFlight = new Set<string>();
server.events.on('request:start', ({ requestId }) => inFlight.add(requestId));
server.events.on('request:end', ({ requestId }) => inFlight.delete(requestId));
server.events.on('request:unhandled', ({ requestId }) => inFlight.delete(requestId));

const nextMacrotask = () => new Promise<void>((resolve) => realSetTimeout(resolve, 0));

async function settleFileWork() {
  // Bounded: a stream or long poll can stay open for good (the media pages
  // keep one), and the hook must still finish well inside hookTimeout.
  const deadline = Date.now() + 3000;
  for (let round = 0; round < 10 && Date.now() < deadline; round++) {
    for (const cancel of liveTimers.values()) cancel();
    liveTimers.clear();
    // Let responses already on their way reach their handlers, and the
    // handlers' own follow-ups (a log, a state update) run.
    const waitUntil = Math.min(deadline, Date.now() + 1000);
    while (inFlight.size > 0 && Date.now() < waitUntil) await nextMacrotask();
    for (let i = 0; i < 3; i++) await nextMacrotask();
    if (liveTimers.size === 0) return;
  }
}

afterAll(async () => {
  await settleFileWork();
  server.close();
  blockNetwork();
});
