import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import type { WeatherResponse } from '../lib/weather';
import type { CallInfo } from '../context/CallContext';
import type { ActiveCall } from '../types/api';
import { server } from './setup';

const weatherState = vi.hoisted(() => ({
  data: null as WeatherResponse | null,
  isPending: false,
  isError: false,
  error: null as Error | null,
}));

vi.mock('../hooks/useWeather', () => ({ useWeather: () => weatherState }));

const callState = vi.hoisted(() => ({
  call: null as CallInfo | null,
  activeCalls: [] as ActiveCall[],
  muted: false,
  cameraOn: false,
  startCall: vi.fn<(room: string, name: string, options?: unknown) => Promise<void>>(async () => {}),
  endCall: vi.fn(),
  toggleMute: vi.fn(),
  toggleCamera: vi.fn(async () => {}),
}));

vi.mock('../context/CallContext', () => ({ useCall: () => callState }));

const haptics = vi.hoisted(() => ({ trigger: vi.fn() }));
vi.mock('../hooks/useHaptics', () => ({ useHaptics: () => haptics }));

const hardware = vi.hoisted(() => ({
  wakeScreen: vi.fn(async () => {}),
  setKeepScreenOn: vi.fn(async () => {}),
  setBrightness: vi.fn(async () => {}),
  setDucking: vi.fn(async () => {}),
  startAlarmRing: vi.fn(async () => {}),
  stopAlarmRing: vi.fn(async () => {}),
  configureArbitration: vi.fn(async () => {}),
  getHardwareState: vi.fn(async () => ({ muted: false, volume: 1, wakeWordModelReady: false })),
  addListener: vi.fn(async () => ({ remove: vi.fn(async () => {}) })),
}));
vi.mock('../plugins/kioskHardware', () => ({ default: hardware }));

type AssistEventLike = { type?: string; text?: string; level?: number };
type AssistHandler = (event: AssistEventLike) => void;
const assist = vi.hoisted(() => ({
  handler: null as AssistHandler | null,
  start: vi.fn(async () => {}),
  stop: vi.fn(async () => {}),
  stopSpeaking: vi.fn(async () => {}),
  finish: vi.fn(async () => {}),
  status: vi.fn(async () => 'idle'),
  speak: vi.fn(async () => {}),
  resetConversation: vi.fn(),
  addListener: vi.fn(async (_name: string, cb: AssistHandler) => {
    assist.handler = cb;
    return { remove: vi.fn(async () => {}) };
  }),
}));
vi.mock('../plugins/jarvisAssist', () => ({ JarvisAssist: assist }));

interface TimerEventCommand { timer_id: string; name: string; event: 'started'|'finished'|'cancelled'; is_active: boolean; seconds_left: number; total_seconds: number; }
interface SatelliteOptions {
  onTimerEvent: (command: TimerEventCommand) => void;
  onOpen?: () => void;
  onAnnounce?: (command: unknown) => void;
  onStartConversation?: (command: unknown) => void;
  onSetDnd?: (enabled: boolean) => void;
  onSetMute?: (muted: boolean) => void;
  onStartDropIn?: (command: unknown) => void;
  onEndDropIn?: () => void;
  onTimerStopAll?: () => void;
  onDuck?: (command: unknown) => void;
}

const satellite = vi.hoisted(() => ({
  options: null as SatelliteOptions | null,
  sendState: vi.fn(),
  sendTimerStopAll: vi.fn(),
  sendDuck: vi.fn(),
  connect: vi.fn(),
  disconnect: vi.fn(),
}));

vi.mock('../lib/kioskSatelliteClient', () => ({
  KioskSatelliteClient: class {
    constructor(options: SatelliteOptions) {
      satellite.options = options;
    }
    sendState = satellite.sendState;
    sendTimerStopAll = satellite.sendTimerStopAll;
    sendDuck = satellite.sendDuck;
    connect = satellite.connect;
    disconnect = satellite.disconnect;
  },
}));

vi.mock('../lib/echoDropInClient', () => ({
  EchoDropInClient: class {
    connect = vi.fn(async () => {});
    disconnect = vi.fn();
    setMuted = vi.fn();
  },
}));

const api = vi.hoisted(() => ({
  getEntities: vi.fn(async (): Promise<Array<{
    entity_id: string;
    state: string;
    friendly_name: string;
    domain: string;
    attributes: Record<string, unknown>;
  }>> => []),
  getTimers: vi.fn(async () => []),
  getCameras: vi.fn(async () => []),
  getCalendarEvents: vi.fn(async () => ({ status: 'SUCCESS', events: [
    { id: 'e1', summary: 'Team standup', start_time: '2026-05-06T14:00:00Z', end_time: '2026-05-06T14:30:00Z' },
    { id: 'e2', summary: 'School pickup', start_time: '2026-05-06T16:00:00Z' },
  ] })),
  createTimer: vi.fn(async (): Promise<{ status: string; message?: string }> => ({ status: 'SUCCESS' })),
  timerAction: vi.fn(async () => undefined),
  callHaService: vi.fn(async () => undefined),
}));
vi.mock('../services/api', () => ({ api }));

import DisplayKiosk from '../pages/DisplayKiosk';

const forecast: WeatherResponse = {
  source: 'test',
  location: { name: 'Home', latitude: 0, longitude: 0 },
  timezone: 'UTC',
  utc_offset_seconds: 0,
  units: { system: 'metric', temp: '°C', wind: 'km/h', precip: 'mm' },
  current: {
    ts: 0, temp: 21.4, feels_like: 20, humidity: 50, precip: 0, code: 2,
    label: 'Partly cloudy', icon: 'partly_cloudy', wind: 5, gust: 8, is_day: true,
  },
  hourly: [
    { time: '2026-05-06T10:00:00Z', ts: 0, temp: 20, precip_prob: 10, precip: 0, snow: 0, code: 2, label: 'Partly cloudy', icon: 'partly_cloudy', wind: 5, gust: 8 },
    { time: '2026-05-06T11:00:00Z', ts: 0, temp: 22, precip_prob: 5, precip: 0, snow: 0, code: 1, label: 'Mainly clear', icon: 'clear', wind: 4, gust: 7 },
    { time: '2026-05-06T12:00:00Z', ts: 0, temp: 24, precip_prob: 0, precip: 0, snow: 0, code: 0, label: 'Sunny', icon: 'clear', wind: 3, gust: 6 },
    { time: '2026-05-06T13:00:00Z', ts: 0, temp: 25, precip_prob: 0, precip: 0, snow: 0, code: 0, label: 'Sunny', icon: 'clear', wind: 3, gust: 5 },
  ],
  daily: [
    { date: '2026-05-06', ts: 0, high: 26, low: 14, precip: 0, precip_prob: 10, snow: 0, gust: 10, code: 2, label: 'Partly cloudy', icon: 'partly_cloudy', sunrise: null, sunset: null },
  ],
  fetched_at: 1767225600,
};

function renderKiosk() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <DisplayKiosk />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  weatherState.data = forecast;
  weatherState.isPending = false;
  weatherState.isError = false;
  weatherState.error = null;
  callState.call = null;
  callState.activeCalls = [];
  callState.muted = false;
  callState.cameraOn = false;
  vi.clearAllMocks();
  assist.handler = null;
  satellite.options = null;
  hardware.getHardwareState.mockResolvedValue({ muted: false, volume: 1, wakeWordModelReady: false });
  hardware.addListener.mockResolvedValue({ remove: vi.fn(async () => {}) });
  assist.addListener.mockImplementation(async (_name: string, cb: AssistHandler) => {
    assist.handler = cb;
    return { remove: vi.fn(async () => {}) };
  });
  api.getEntities.mockResolvedValue([]);
  api.getTimers.mockResolvedValue([]);
  api.getCalendarEvents.mockResolvedValue({ status: 'SUCCESS', events: [
    { id: 'e1', summary: 'Team standup', start_time: '2099-05-06T14:00:00Z', end_time: '2099-05-06T14:30:00Z' },
    { id: 'e2', summary: 'School pickup', start_time: '2099-05-06T16:00:00Z' },
  ] });
  api.createTimer.mockResolvedValue({ status: 'SUCCESS' });
  server.use(
    http.get('/api/entities', () => HttpResponse.json({ entities: [] })),
    http.get('/api/communication/timers', () => HttpResponse.json([])),
    http.get('/api/cameras', () => HttpResponse.json({ cameras: [] })),
  );
});

describe('DisplayKiosk Jarvis upgrades', () => {
  it('shows Jarvis presence badge and switches between Echo Home and Jarvis Face modes', async () => {
    const user = userEvent.setup();
    renderKiosk();

    expect(await screen.findByTestId('kiosk-jarvis-badge')).toBeInTheDocument();
    expect(screen.getByTestId('kiosk-weather')).toBeInTheDocument();
    expect(screen.queryByTestId('kiosk-jarvis-face-mode')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('kiosk-mode-jarvis-face'));

    expect(await screen.findByTestId('kiosk-jarvis-face-mode')).toBeInTheDocument();
    expect(screen.getByTestId('jarvis-face-ask')).toBeInTheDocument();
    expect(screen.getByTestId('jarvis-face-clock')).not.toBeEmptyDOMElement();
    expect(screen.getByTestId('jarvis-face-weather')).toHaveTextContent('21°C');
    expect(localStorage.getItem('echo.kioskMode')).toBe('jarvis-face');

    await user.click(screen.getByTestId('kiosk-return-echo-home'));
    expect(await screen.findByTestId('kiosk-weather')).toBeInTheDocument();
    expect(localStorage.getItem('echo.kioskMode')).toBe('echo-home');
  });

  it('wires live assist level and state into JarvisHead and shows local voice stage captions', async () => {
    renderKiosk();
    await screen.findByTestId('kiosk-jarvis-badge');

    await waitFor(() => expect(assist.handler).toBeTruthy());
    const emit = (event: AssistEventLike) => assist.handler?.(event);

    emit({ type: 'state', text: 'listening' });
    emit({ type: 'level', level: 72 });
    emit({ type: 'partial', text: 'turn on the lights' });

    const stage = await screen.findByTestId('kiosk-voice-stage');
    expect(stage).toHaveTextContent('Listening');
    expect(within(stage).getByTestId('kiosk-voice-heard')).toHaveTextContent('turn on the lights');

    const head = within(stage).getByRole('img', { name: 'Jarvis, listening' });
    expect(head.getAttribute('data-face-state')).toBe('listening');
    // Raw RMS level (0-100) drives the face; ears brighten with level.
    expect(Number(head.getAttribute('data-ear'))).toBeGreaterThan(0.7);

    emit({ type: 'transcript', text: 'Turn on the lights' });
    emit({ type: 'state', text: 'thinking' });
    expect(await within(stage).findByRole('img', { name: 'Jarvis, thinking' })).toBeInTheDocument();

    emit({ type: 'state', text: 'speaking' });
    emit({ type: 'sentence', text: 'Done.' });
    expect(await within(stage).findByRole('img', { name: 'Jarvis, speaking' })).toBeInTheDocument();
    expect(within(stage).getByTestId('kiosk-voice-reply-local')).toHaveTextContent('Done.');

    emit({ type: 'state', text: 'idle' });
    // Happy reaction flash keeps the stage briefly visible.
    expect(await within(stage).findByRole('img', { name: 'Jarvis, pleased' })).toBeInTheDocument();
  });

  it('shows error reaction on assist error and clears on next listening turn', async () => {
    renderKiosk();
    await screen.findByTestId('kiosk-jarvis-badge');
    await waitFor(() => expect(assist.handler).toBeTruthy());
    const emit = (event: AssistEventLike) => assist.handler?.(event);

    emit({ type: 'error', text: 'mic failed' });
    const stage = await screen.findByTestId('kiosk-voice-stage');
    expect(within(stage).getByRole('img', { name: 'Jarvis, sorry' })).toBeInTheDocument();

    emit({ type: 'state', text: 'listening' });
    expect(await within(stage).findByRole('img', { name: 'Jarvis, listening' })).toBeInTheDocument();
  });

  it('snoozes a ringing alarm and schedules a 5 minute timer', async () => {
    const user = userEvent.setup();
    renderKiosk();
    await waitFor(() => expect(satellite.options).not.toBeNull());

    satellite.options?.onTimerEvent({
      timer_id: 'timer-42',
      name: 'Tea',
      event: 'finished',
      is_active: false,
      seconds_left: 0,
      total_seconds: 300,
    });

    const overlay = await screen.findByTestId('kiosk-alarm-overlay');
    expect(within(overlay).getByRole('img', { name: 'Jarvis, sorry' })).toBeInTheDocument();
    await user.click(within(overlay).getByTestId('kiosk-alarm-snooze'));

    await waitFor(() => {
      expect(screen.queryByTestId('kiosk-alarm-overlay')).not.toBeInTheDocument();
    });
    expect(hardware.stopAlarmRing).toHaveBeenCalledWith({ timerId: 'timer-42', broadcastStop: true });
    expect(satellite.sendTimerStopAll).toHaveBeenCalled();
    expect(api.timerAction).toHaveBeenCalledWith('stop', { title: 'Tea', type: 'timer', id: 'timer-42' });
    expect(api.createTimer).toHaveBeenCalledWith({ title: 'Tea (Snoozed)', duration_str: '5 minutes', type: 'timer' });
  });

  it('renders richer weather and calendar agenda cards', async () => {
    renderKiosk();

    const weather = await screen.findByTestId('kiosk-weather');
    expect(weather).toHaveTextContent('21°C');
    expect(weather).toHaveTextContent('Partly cloudy');
    expect(weather).toHaveTextContent('H 26°C / L 14°C');
    expect(within(weather).getByTestId('kiosk-weather-hours')).toBeInTheDocument();
    expect(weather).toHaveTextContent('20°C');

    const calendar = await screen.findByTestId('kiosk-calendar');
    await waitFor(() => expect(calendar).toHaveTextContent('Team standup'));
    expect(calendar).toHaveTextContent('School pickup');
  });

  it('shows graceful calendar empty state when no events are available', async () => {
    api.getCalendarEvents.mockResolvedValueOnce({ status: 'SUCCESS', events: [] });
    renderKiosk();
    const calendar = await screen.findByTestId('kiosk-calendar');
    await waitFor(() => expect(calendar).toHaveTextContent('No upcoming events.'));
  });

  it('shows sleeping Jarvis in ambient night clock mode', async () => {
    const user = userEvent.setup();
    renderKiosk();
    await screen.findByTestId('kiosk-jarvis-badge');
    await user.click(screen.getByRole('button', { name: 'Night Clock' }));
    const ambient = await screen.findByTestId('kiosk-ambient-clock');
    expect(within(ambient).getByRole('img', { name: 'Jarvis, resting' })).toBeInTheDocument();
    expect(within(ambient).getByTestId('ambient-weather-pill')).toHaveTextContent('21°C');
  });

  it('surfaces snooze createTimer failure and keeps alarm visible', async () => {
    const user = userEvent.setup();
    api.createTimer.mockResolvedValueOnce({ status: 'FAILURE', message: 'nope' });
    renderKiosk();
    await waitFor(() => expect(satellite.options).not.toBeNull());

    satellite.options?.onTimerEvent({
      timer_id: 'timer-42',
      name: 'Tea',
      event: 'finished',
      is_active: false,
      seconds_left: 0,
      total_seconds: 300,
    });

    const overlay = await screen.findByTestId('kiosk-alarm-overlay');
    await user.click(within(overlay).getByTestId('kiosk-alarm-snooze'));

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not snooze Tea');
    expect(screen.getByTestId('kiosk-alarm-overlay')).toBeInTheDocument();
  });

  it('clears ducking and captions on assist error and voice-stage dismiss', async () => {
    const user = userEvent.setup();
    renderKiosk();
    await screen.findByTestId('kiosk-jarvis-badge');
    await waitFor(() => expect(assist.handler).toBeTruthy());
    const emit = (event: AssistEventLike) => assist.handler?.(event);

    emit({ type: 'state', text: 'listening' });
    emit({ type: 'partial', text: 'hello there' });
    emit({ type: 'error', text: 'mic failed' });

    const stage = await screen.findByTestId('kiosk-voice-stage');
    expect(within(stage).getByRole('img', { name: 'Jarvis, sorry' })).toBeInTheDocument();
    await waitFor(() => {
      expect(hardware.setDucking).toHaveBeenCalledWith({ active: false });
    });

    emit({ type: 'state', text: 'listening' });
    emit({ type: 'partial', text: 'turn on lamp' });
    const stage2 = await screen.findByTestId('kiosk-voice-stage');
    expect(within(stage2).getByTestId('kiosk-voice-heard')).toHaveTextContent('turn on lamp');

    await user.click(within(stage2).getByRole('button', { name: 'Dismiss voice stage' }));

    await waitFor(() => {
      expect(screen.queryByTestId('kiosk-voice-stage')).not.toBeInTheDocument();
    });
    expect(hardware.setDucking).toHaveBeenCalledWith({ active: false });
    expect(satellite.sendState).toHaveBeenCalled();
  });

  it('renders Now Playing controls and sends prev/next/mute actions', async () => {
    const user = userEvent.setup();
    api.getEntities.mockResolvedValue([
      { entity_id: 'media_player.kitchen', state: 'playing', friendly_name: 'Kitchen Speaker', domain: 'media_player', attributes: { media_title: 'Song A', media_artist: 'Artist B', volume_level: 0.4, is_volume_muted: false } },
    ]);
    renderKiosk();

    const nowPlaying = await screen.findByTestId('now-playing');
    expect(await within(nowPlaying).findByText('Song A')).toBeInTheDocument();

    await user.click(within(nowPlaying).getByRole('button', { name: 'Previous track' }));
    await user.click(within(nowPlaying).getByRole('button', { name: 'Next track' }));
    await user.click(within(nowPlaying).getByRole('button', { name: 'Mute media' }));

    await waitFor(() => {
      expect(api.callHaService).toHaveBeenCalledWith('media_player', 'media_previous_track', 'media_player.kitchen', null);
      expect(api.callHaService).toHaveBeenCalledWith('media_player', 'media_next_track', 'media_player.kitchen', null);
      expect(api.callHaService).toHaveBeenCalledWith('media_player', 'volume_mute', 'media_player.kitchen', { is_volume_muted: true });
    });
  });

  it('renders grouped quick-control badges and runs scene actions', async () => {
    const user = userEvent.setup();
    api.getEntities.mockResolvedValue([
      { entity_id: 'light.kitchen', state: 'on', friendly_name: 'Kitchen Light', domain: 'light', attributes: {} },
      { entity_id: 'switch.fan', state: 'off', friendly_name: 'Fan', domain: 'switch', attributes: {} },
      { entity_id: 'scene.movie', state: 'scening', friendly_name: 'Movie Night', domain: 'scene', attributes: {} },
    ]);
    renderKiosk();

    const quick = await screen.findByTestId('quick-rooms');
    expect(await within(quick).findByText('Lights 1/1')).toBeInTheDocument();
    expect(within(quick).getByText('Switches 0/1')).toBeInTheDocument();
    expect(within(quick).getByText('Scenes 1')).toBeInTheDocument();

    await user.click(within(quick).getByRole('button', { name: 'Toggle Movie Night' }));
    await waitFor(() => {
      expect(api.callHaService).toHaveBeenCalledWith('scene', 'turn_on', 'scene.movie');
    });
  });

  it('uses motion-safe animation class for voice-stage pulse ring', async () => {
    renderKiosk();
    await screen.findByTestId('kiosk-jarvis-badge');
    await waitFor(() => expect(assist.handler).toBeTruthy());
    const emit = (event: AssistEventLike) => assist.handler?.(event);

    emit({ type: 'state', text: 'listening' });
    const stage = await screen.findByTestId('kiosk-voice-stage');
    const ping = stage.querySelector('.motion-safe\\:animate-ping');
    expect(ping).toBeTruthy();
  });
});
