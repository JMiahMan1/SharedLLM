import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const weatherState = vi.hoisted(() => ({
  data: {
    source: 'test',
    location: { name: 'Home', latitude: 0, longitude: 0 },
    timezone: 'UTC',
    utc_offset_seconds: 0,
    units: { system: 'metric', temp: '°C', wind: 'km/h', precip: 'mm' },
    current: {
      ts: 0,
      temp: 21,
      feels_like: 21,
      humidity: 50,
      precip: 0,
      code: 2,
      label: 'Clear',
      icon: 'clear',
      wind: 3,
      gust: 4,
      is_day: true,
    },
    hourly: [],
    daily: [],
    fetched_at: 0,
  },
  isPending: false,
  isError: false,
  error: null as Error | null,
}));

vi.mock('../hooks/useWeather', () => ({ useWeather: () => weatherState }));

const callState = vi.hoisted(() => ({
  call: null,
  activeCalls: [] as unknown[],
  muted: false,
  cameraOn: false,
  startCall: vi.fn(async () => {}),
  endCall: vi.fn(),
  toggleMute: vi.fn(),
  toggleCamera: vi.fn(async () => {}),
}));

vi.mock('../context/CallContext', () => ({ useCall: () => callState }));

const hardware = vi.hoisted(() => ({
  wakeScreen: vi.fn(async () => {}),
  setKeepScreenOn: vi.fn(async () => {}),
  setBrightness: vi.fn(async () => {}),
  setDucking: vi.fn(async () => {}),
  startAlarmRing: vi.fn(async () => {}),
  stopAlarmRing: vi.fn(async () => {}),
  configureArbitration: vi.fn(async () => {}),
  getHardwareState: vi.fn(async () => ({
    muted: false,
    volume: 1,
    wakeWordModelReady: false,
  })),
  addListener: vi.fn(async () => ({ remove: vi.fn(async () => {}) })),
}));

vi.mock('../plugins/kioskHardware', () => ({ default: hardware }));

const assist = vi.hoisted(() => ({
  start: vi.fn(async () => {}),
  stop: vi.fn(async () => {}),
  status: vi.fn(async () => 'idle'),
  speak: vi.fn(async () => {}),
  addListener: vi.fn(async () => ({ remove: vi.fn(async () => {}) })),
}));

vi.mock('../plugins/jarvisAssist', () => ({ JarvisAssist: assist }));

interface SatelliteOptions {
  onTimerEvent: (command: {
    timer_id: string;
    name: string;
    event: 'started' | 'finished' | 'cancelled';
    is_active: boolean;
    seconds_left: number;
    total_seconds: number;
  }) => void;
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
  getEntities: vi.fn(async () => [] as unknown[]),
  getTimers: vi.fn(async (): Promise<Array<Record<string, unknown>>> => []),
  getCameras: vi.fn(async () => [] as unknown[]),
  timerAction: vi.fn(async () => undefined),
  createTimer: vi.fn(async () => ({ status: 'SUCCESS' })),
  getAlarmSettings: vi.fn(async () => ({ default_snooze_minutes: 9, music: {} })),
  callHaService: vi.fn(async () => undefined),
}));

vi.mock('../services/api', () => ({ api }));

import DisplayKiosk from '../pages/DisplayKiosk';

function renderKiosk() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <DisplayKiosk />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  satellite.options = null;
  hardware.getHardwareState.mockResolvedValue({
    muted: false,
    volume: 1,
    wakeWordModelReady: false,
  });
  hardware.addListener.mockResolvedValue({ remove: vi.fn(async () => {}) });
  assist.addListener.mockResolvedValue({ remove: vi.fn(async () => {}) });
  api.getEntities.mockResolvedValue([]);
  api.getTimers.mockResolvedValue([]);
  api.getAlarmSettings.mockResolvedValue({ default_snooze_minutes: 9, music: {} });
});

describe('DisplayKiosk ambient and alarm parity', () => {
  it('dims into Night Clock and restores full brightness when woken', async () => {
    const user = userEvent.setup();
    renderKiosk();

    await user.click(await screen.findByRole('button', { name: 'Night Clock' }));

    expect(await screen.findByTestId('kiosk-ambient-clock')).toBeInTheDocument();
    expect(screen.getByTestId('ambient-clock-time')).not.toBeEmptyDOMElement();
    expect(hardware.setBrightness).toHaveBeenCalledWith({ level: 0.12 });

    await user.click(screen.getByRole('button', { name: 'Wake display' }));

    await waitFor(() => {
      expect(screen.queryByTestId('kiosk-ambient-clock')).not.toBeInTheDocument();
    });
    expect(hardware.setBrightness).toHaveBeenCalledWith({ level: -1 });
    expect(hardware.wakeScreen).toHaveBeenCalled();
  });

  it('shows a full-screen alarm and dismisses it across hardware, satellite, and hub', async () => {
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
    expect(overlay).toHaveAttribute('role', 'alertdialog');
    expect(overlay).toHaveTextContent('Tea');
    expect(hardware.startAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-42',
      title: 'Tea',
      kind: 'timer',
    });

    await user.click(within(overlay).getByRole('button', { name: 'Dismiss' }));

    await waitFor(() => {
      expect(screen.queryByTestId('kiosk-alarm-overlay')).not.toBeInTheDocument();
    });
    expect(hardware.stopAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-42',
      broadcastStop: true,
    });
    expect(satellite.sendTimerStopAll).toHaveBeenCalled();
    expect(api.timerAction).toHaveBeenCalledWith('stop', {
      title: 'Tea',
      type: 'timer',
      id: 'timer-42',
    });
  });

  it('stops a ringing alarm when the satellite reports it cancelled', async () => {
    renderKiosk();

    await waitFor(() => expect(satellite.options).not.toBeNull());
    satellite.options?.onTimerEvent({
      timer_id: 'timer-77',
      name: 'Laundry',
      event: 'finished',
      is_active: false,
      seconds_left: 0,
      total_seconds: 600,
    });

    const overlay = await screen.findByTestId('kiosk-alarm-overlay');
    expect(overlay).toBeInTheDocument();
    expect(hardware.startAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-77',
      title: 'Laundry',
      kind: 'timer',
    });

    // Remote stop (voice "stop", phone button, or hub): the cancelled event must
    // silence the local ringer and drop the overlay without re-stopping the timer.
    satellite.options?.onTimerEvent({
      timer_id: 'timer-77',
      name: 'Laundry',
      event: 'cancelled',
      is_active: false,
      seconds_left: 0,
      total_seconds: 600,
    });

    await waitFor(() => {
      expect(screen.queryByTestId('kiosk-alarm-overlay')).not.toBeInTheDocument();
    });
    expect(hardware.stopAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-77',
      broadcastStop: true,
    });
    expect(api.timerAction).not.toHaveBeenCalled();
  });

  it('shows a rich alarm experience with the alarm own snooze length', async () => {
    const user = userEvent.setup();
    // The fired timer record carries what Execution made of the alarm; the
    // satellite event only names the timer, so the screen reads the record.
    api.getTimers.mockResolvedValue([
      {
        id: 'timer-88',
        type: 'alarm',
        title: 'School Run',
        expires_at: '2026-05-06T07:00:00',
        active: true,
        alarm_content: [{ kind: 'weather' }, { kind: 'chime', sound: 'classic_alarm' }],
        alarm_labels: ['Weather', 'Chime (Classic Alarm)'],
        snooze_minutes: 12,
      },
    ]);
    renderKiosk();

    await waitFor(() => expect(api.getTimers).toHaveBeenCalled());
    // The ringing screen reads the alarm's record from the loaded list.
    await screen.findByText('School Run');
    satellite.options?.onTimerEvent({
      timer_id: 'timer-88',
      name: 'School Run',
      event: 'finished',
      is_active: false,
      seconds_left: 0,
      total_seconds: 0,
    });

    const overlay = await screen.findByTestId('kiosk-alarm-overlay');
    expect(await within(overlay).findByTestId('kiosk-alarm-content')).toHaveTextContent('1. Weather');
    expect(within(overlay).getByText('Alarm ringing')).toBeInTheDocument();
    expect(hardware.startAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-88',
      title: 'School Run',
      kind: 'alarm',
      labels: ['Weather', 'Chime (Classic Alarm)'],
    });

    // Snooze creates the same alarm again, for the alarm's own length.
    await user.click(within(overlay).getByRole('button', { name: /snooze \(\+12 min\)/i }));
    await waitFor(() => expect(api.timerAction).toHaveBeenCalled());
    expect(hardware.stopAlarmRing).toHaveBeenCalledWith({
      timerId: 'timer-88',
      broadcastStop: true,
    });
  });

  it('snoozes an alarm for the person default when the alarm names no length', async () => {
    const user = userEvent.setup();
    api.getAlarmSettings.mockResolvedValue({ default_snooze_minutes: 14, music: {} });
    api.getTimers.mockResolvedValue([
      {
        id: 'timer-99',
        type: 'alarm',
        title: 'Wake Up',
        expires_at: '2026-05-06T07:00:00',
        active: true,
      },
    ]);
    renderKiosk();

    await screen.findByText('Wake Up');
    satellite.options?.onTimerEvent({
      timer_id: 'timer-99',
      name: 'Wake Up',
      event: 'finished',
      is_active: false,
      seconds_left: 0,
      total_seconds: 0,
    });

    const overlay = await screen.findByTestId('kiosk-alarm-overlay');
    // The button names the length the person configured, not a guessed one.
    expect(await within(overlay).findByRole('button', { name: /snooze \(\+14 min\)/i })).toBeInTheDocument();
    await user.click(within(overlay).getByRole('button', { name: /snooze \(\+14 min\)/i }));

    await waitFor(() => expect(api.timerAction).toHaveBeenCalled());
    await waitFor(() => expect(api.createTimer).toHaveBeenCalledWith({
      title: 'Wake Up (Snoozed)',
      duration_str: '14 minutes',
      type: 'alarm',
    }));
  });
});
