import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle, BellRing, CalendarDays, Camera, CameraOff, ChevronDown, Clock, Cloud, Mic, MicOff,
  Moon, Pause, Phone, PhoneOff, Play, SkipBack, SkipForward, Square, Video, VideoOff, Volume2, VolumeX, X,
} from 'lucide-react';
import { api } from '../services/api';
import { useCall, type CallInfo } from '../context/CallContext';
import { useHaptics } from '../hooks/useHaptics';
import { useWeather } from '../hooks/useWeather';
import { cameraMediaUrl, type CameraInfo } from '../lib/cameras';
import { useMediaToken } from '../lib/mediaToken';
import { extractEchoFleet, type EchoDeviceSummary, type EchoState } from '../lib/esphomeDevices';
import {
  EchoDropInClient,
  type EchoDropInClientState,
} from '../lib/echoDropInClient';
import {
  KioskSatelliteClient,
  type KioskSatelliteState,
  type KioskTimerEventCommand,
} from '../lib/kioskSatelliteClient';
import { storageGetSync } from '../lib/storage';
import {
  JarvisAssist,
  type AssistEvent,
  type AssistState,
} from '../plugins/jarvisAssist';
import KioskHardware, { type KioskHardwareEvent } from '../plugins/kioskHardware';
import RingBandOverlay from '../components/RingBandOverlay';
import JarvisHead from '../components/voice/JarvisHead';
import { faceStateFor } from '../components/voice/jarvisFace';
import { cleanVoiceDisplayText } from '../components/voice/voiceDisplayText';
import { weatherIcon } from '../lib/weather';
import { SNOOZE_DEFAULT_MINUTES } from '../lib/alarmSettings';
import type { ActiveCall, AlarmContentItem, TimerRecord } from '../types/api';
import type { CalendarEvent } from '../types/widget';
import type { WeatherIcon } from '../lib/weather';

/** 44px on touch screens without inflating the 1280x800 kiosk layout. */
const TOUCH = 'min-h-11 pointer-coarse:min-h-11';
/** Call controls stay thumb-sized even on the Show's landscape bar. */
const CALL_BUTTON = `${TOUCH} min-h-12 pointer-coarse:min-h-12`;
const STATES_KEY = ['display-kiosk', 'states'];
const TIMERS_KEY = ['display-kiosk', 'timers'];
const ALARM_SETTINGS_KEY = ['display-kiosk', 'alarm-settings'];
const CALENDAR_KEY = ['display-kiosk', 'calendar'];
const DEFAULT_AMBIENT_TIMEOUT_MINUTES = 5;
/** A plain timer's snooze, the same five minutes the phone notice's Snooze uses. */
const TIMER_SNOOZE_MINUTES = 5;
const AMBIENT_BRIGHTNESS = 0.12;
const KIOSK_MODE_KEY = 'echo.kioskMode';
type KioskMode = 'echo-home' | 'jarvis-face';
type KioskEntityState = Awaited<ReturnType<typeof api.getEntities>>[number];
const EMPTY_STATES: KioskEntityState[] = [];

interface KioskIdentity {
  node: string;
  name: string;
  area: string;
  sendspinClientId: string;
}

interface SatelliteTimer {
  timerId: string;
  name: string;
  totalSeconds: number;
  secondsLeft: number;
  active: boolean;
}

interface RingingAlarm {
  timerId: string;
  title: string;
  kind: 'alarm' | 'timer';
  /** The rich alarm's ordered content labels, for the ringing screen. */
  labels?: string[];
  /** Snooze length this alarm uses (minutes). */
  snoozeMinutes?: number;
  /** The fired alarm's own settings, so a snooze resumes the same experience. */
  alarmContent?: AlarmContentItem[];
  sound?: string | null;
  emoji?: string | null;
  targetDevice?: string | null;
  targetDevices?: string[];
}

function kioskIdentity(): KioskIdentity {
  const params = new URLSearchParams(window.location.search);
  const storedNode = storageGetSync('jarvis_kiosk_node');
  const storedName = storageGetSync('jarvis_kiosk_name');
  const storedArea = storageGetSync('jarvis_kiosk_area');
  const storedSendspin = storageGetSync('jarvis_sendspin_client_id');
  return {
    node: params.get('node') || storedNode || 'kiosk-browser',
    name: params.get('name') || storedName || 'Jarvis Kiosk',
    area: params.get('area') || storedArea || '',
    sendspinClientId: params.get('sendspin_client_id') || storedSendspin || '',
  };
}

/** Convert the assistant's 0..100 RMS level to the dBFS window used by hassmic. */
function amplitudeToDbfs(level: number): number {
  const amplitude = Math.max(0, Math.min(100, level)) / 100;
  if (amplitude <= 0) return -50;
  return Math.max(-50, Math.min(-20, 20 * Math.log10(amplitude)));
}

function formatCountdown(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3_600);
  const minutes = Math.floor(total / 60) % 60;
  const remainder = total % 60;
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`;
  return `${minutes}:${String(remainder).padStart(2, '0')}`;
}

function browserSupportsEchoAudio(): boolean {
  const hasEncoder = typeof (globalThis as { AudioEncoder?: unknown }).AudioEncoder === 'function';
  const hasProcessor = typeof (globalThis as { MediaStreamTrackProcessor?: unknown }).MediaStreamTrackProcessor === 'function';
  const hasWorklet = typeof window.AudioWorkletNode === 'function';
  return hasEncoder && (hasProcessor || hasWorklet);
}

function messageError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** Shown on the Drop-In bar only: viewing hub cameras must not probe the Show webcam. */
function cameraErrorMessage(error?: unknown): string {
  const reason = error === undefined ? '' : ` ${messageError(error)}.`;
  return `Camera unavailable.${reason} Open the privacy shutter and allow camera access.`;
}

function formatDate(date: Date, options: Intl.DateTimeFormatOptions, zone?: string): string {
  try {
    return new Intl.DateTimeFormat(undefined, { ...options, ...(zone ? { timeZone: zone } : {}) }).format(date);
  } catch {
    // Say which setting is wrong; never quietly pretend it is the local zone.
    return `Invalid time zone: ${zone}`;
  }
}

function callRoom(target: CallInfo | ActiveCall): string {
  return 'room' in target ? target.room : target.token;
}

function readKioskMode(): KioskMode {
  try {
    const raw = window.localStorage.getItem(KIOSK_MODE_KEY);
    return raw === 'jarvis-face' ? 'jarvis-face' : 'echo-home';
  } catch {
    return 'echo-home';
  }
}

function writeKioskMode(mode: KioskMode): void {
  try {
    window.localStorage.setItem(KIOSK_MODE_KEY, mode);
  } catch {
    // Storage can be unavailable on locked-down WebViews; keep running.
  }
}

function toCalendarEvents(payload: unknown): CalendarEvent[] {
  if (!payload || typeof payload !== 'object') return [];
  const record = payload as { status?: string; events?: unknown; message?: unknown };
  if (record.status && record.status !== 'SUCCESS') return [];
  if (Array.isArray(record.events)) {
    return record.events
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
      .map((item) => ({
        id: typeof item.id === 'string' ? item.id : undefined,
        summary: typeof item.summary === 'string' ? item.summary : 'Untitled event',
        start_time: typeof item.start_time === 'string' ? item.start_time : '',
        end_time: typeof item.end_time === 'string' ? item.end_time : undefined,
        location: typeof item.location === 'string' ? item.location : undefined,
        integration: typeof item.integration === 'string' ? item.integration : undefined,
        calendar: typeof item.calendar === 'string' ? item.calendar : undefined,
        all_day: Boolean(item.all_day),
        recurring: Boolean(item.recurring),
      }))
      .filter((event) => Boolean(event.start_time));
  }
  return [];
}

function formatEventTime(value: string, zone?: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  try {
    return new Intl.DateTimeFormat(undefined, {
      hour: 'numeric',
      minute: '2-digit',
      ...(zone ? { timeZone: zone } : {}),
    }).format(date);
  } catch {
    return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(date);
  }
}

function formatEventDay(value: string, zone?: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  try {
    return new Intl.DateTimeFormat(undefined, {
      weekday: 'short',
      month: 'short',
      day: 'numeric',
      ...(zone ? { timeZone: zone } : {}),
    }).format(date);
  } catch {
    return new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' }).format(date);
  }
}

function weatherGlyph(icon: WeatherIcon | undefined, isDay = true) {
  const Icon = weatherIcon(icon ?? 'cloudy', isDay);
  return <Icon size={28} aria-hidden className="text-indigo-200" />;
}

function CameraPopup({ onClose }: { onClose: () => void }) {
  const token = useMediaToken();
  // These are hub/Reolink streams. Never call getUserMedia here: it switches on
  // the Show's own front webcam (and its LED) just to view the front door.
  const camerasQuery = useQuery({
    queryKey: ['display-kiosk', 'cameras'],
    queryFn: () => api.getCameras(),
    retry: 1,
  });

  const cameras: CameraInfo[] = camerasQuery.data ?? [];

  return (
    <div
      role="dialog"
      aria-label="Cameras"
      data-testid="camera-popup"
      className="fixed inset-0 z-[150] flex items-center justify-center bg-slate-950/80 p-3 sm:p-6"
    >
      <div className="w-full max-w-4xl rounded-2xl border border-slate-700 bg-slate-900 p-4 text-slate-100 shadow-2xl sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold"><Camera size={19} aria-hidden /> Cameras &amp; doorbells</h2>
          <button
            type="button"
            onClick={onClose}
            className={`${TOUCH} flex items-center gap-2 rounded-xl bg-slate-700 px-4 text-sm font-semibold text-white hover:bg-slate-600`}
          >
            <X size={16} aria-hidden /> Dismiss
          </button>
        </div>

        {camerasQuery.isPending && <p role="status" className="mt-3 text-sm text-slate-300">Loading cameras from Home Hub...</p>}
        {camerasQuery.isError && (
          <p role="alert" className="mt-3 flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-950/50 p-3 text-sm text-red-100">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
            Cameras unavailable: {messageError(camerasQuery.error)}
          </p>
        )}
        {!camerasQuery.isPending && !camerasQuery.isError && cameras.length === 0 && (
          <p role="status" className="mt-3 rounded-xl bg-slate-800 p-3 text-sm text-slate-300">
            No cameras are shared by Home Hub. Adopt a camera before using the doorbell view.
          </p>
        )}
        {cameras.length > 0 && (
          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            {cameras.map((camera) => {
              const snapshot = cameraMediaUrl(token, camera.entity_id, 'snapshot');
              return (
                <div key={camera.entity_id} className="min-w-[280px] rounded-xl bg-slate-800/70 p-3">
                  <h3 className="truncate text-sm font-semibold">{camera.name}</h3>
                  {camera.state === 'unavailable' && (
                    <p role="alert" className="mt-1 text-xs text-amber-300">This camera is offline in Home Hub.</p>
                  )}
                  {snapshot ? (
                    <img src={snapshot} alt={`${camera.name} live view`} className="mt-2 aspect-video w-full rounded-lg bg-slate-950 object-cover" />
                  ) : (
                    <p role="status" className="mt-2 text-xs text-slate-300">Waiting for a signed camera token...</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Full-screen-ish smart display for an Echo Show 8 (project `crown`, browser
 * pid `kiosk-satellite`). hassmic still owns wake word and audio; this page is
 * the glass. It reads every value from the hub/weather APIs and names any
 * missing integration rather than painting a plausible fake reading.
 */
export default function DisplayKiosk() {
  const weather = useWeather();
  const { call, activeCalls, muted, cameraOn, startCall, endCall, toggleMute, toggleCamera } = useCall();
  const haptics = useHaptics();
  const queryClient = useQueryClient();

  const [now, setNow] = useState(() => new Date());
  const [camerasOpen, setCamerasOpen] = useState(false);
  const [roomsOpen, setRoomsOpen] = useState(false);
  const [dismissedVoice, setDismissedVoice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [assistState, setAssistState] = useState<AssistState>('idle');
  const [talkerDbfs, setTalkerDbfs] = useState(-50);
  const [localLevel, setLocalLevel] = useState(0);
  const [assistReaction, setAssistReaction] = useState<'happy' | 'error' | null>(null);
  const [localPartial, setLocalPartial] = useState('');
  const [localTranscript, setLocalTranscript] = useState('');
  const [localReply, setLocalReply] = useState('');
  const [kioskMode, setKioskMode] = useState<KioskMode>(() => readKioskMode());
  const [hardwareMuted, setHardwareMuted] = useState(false);
  const [hardwareVolume, setHardwareVolume] = useState(1);
  const [wakeWordModelReady, setWakeWordModelReady] = useState(false);
  const [dnd, setDnd] = useState(false);
  const [echoDropInState, setEchoDropInState] = useState<EchoDropInClientState>('idle');
  const [dropInWith, setDropInWith] = useState<string | null>(null);
  const [satelliteTimers, setSatelliteTimers] = useState<Record<string, SatelliteTimer>>({});
  const [ringingAlarm, setRingingAlarm] = useState<RingingAlarm | null>(null);
  const ringingAlarmRef = useRef<RingingAlarm | null>(null);
  /** The timer list as last fetched: the ringing screen reads the alarm's own content from it. */
  const timersRef = useRef<TimerRecord[]>([]);
  const assistReactionTimerRef = useRef<number | null>(null);
  const localReplyRef = useRef('');
  /** True when the last reply was a calm offline limitation (no happy/error face). */
  const offlineNoticeRef = useRef(false);
  const [ambientMode, setAmbientMode] = useState(false);
  const [ambientEnabled, setAmbientEnabled] = useState(true);
  const [ambientTimeoutMinutes, setAmbientTimeoutMinutes] = useState(DEFAULT_AMBIENT_TIMEOUT_MINUTES);
  const [lastActivityAt, setLastActivityAt] = useState(() => Date.now());

  const identity = useMemo(() => kioskIdentity(), []);
  const kioskClientRef = useRef<KioskSatelliteClient | null>(null);
  const echoDropInRef = useRef<EchoDropInClient | null>(null);
  const assistStateRef = useRef<AssistState>('idle');
  const hardwareMutedRef = useRef(false);
  const dndRef = useRef(false);
  const echoDropInStateRef = useRef<EchoDropInClientState>('idle');
  const dropInWithRef = useRef<string | null>(null);
  const ambientModeRef = useRef(false);

  useEffect(() => {
    localReplyRef.current = localReply;
  }, [localReply]);

  useEffect(() => {
    writeKioskMode(kioskMode);
  }, [kioskMode]);

  useEffect(
    () => () => {
      if (assistReactionTimerRef.current !== null) window.clearTimeout(assistReactionTimerRef.current);
    },
    [],
  );

  const flashAssistReaction = useCallback((kind: 'happy' | 'error', ms: number) => {
    setAssistReaction(kind);
    if (assistReactionTimerRef.current !== null) window.clearTimeout(assistReactionTimerRef.current);
    assistReactionTimerRef.current = window.setTimeout(() => {
      assistReactionTimerRef.current = null;
      setAssistReaction(null);
    }, ms);
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const reportFailure = useCallback((label: string, error: unknown) => {
    setActionError(`${label}: ${messageError(error)}`);
  }, []);

  const updateHardwareMuted = useCallback((muted: boolean) => {
    hardwareMutedRef.current = muted;
    setHardwareMuted(muted);
  }, []);

  const updateDnd = useCallback((enabled: boolean) => {
    dndRef.current = enabled;
    setDnd(enabled);
  }, []);

  const updateEchoDropInState = useCallback((next: EchoDropInClientState) => {
    echoDropInStateRef.current = next;
    setEchoDropInState(next);
  }, []);

  const sendSatelliteState = useCallback(() => {
    const callState: KioskSatelliteState = {
      assist_state: assistStateRef.current,
      dnd: dndRef.current,
      muted: hardwareMutedRef.current,
      drop_in_state: echoDropInStateRef.current === 'idle' ? null : echoDropInStateRef.current,
      drop_in_with: dropInWithRef.current,
    };
    kioskClientRef.current?.sendState(callState);
  }, []);

  const leaveAmbient = useCallback(() => {
    if (!ambientModeRef.current) return;
    ambientModeRef.current = false;
    setAmbientMode(false);
    void KioskHardware.setBrightness({ level: -1 }).catch(() => undefined);
  }, []);

  const wakeDisplay = useCallback(() => {
    setLastActivityAt(Date.now());
    leaveAmbient();
    void KioskHardware.wakeScreen().catch(() => undefined);
    void KioskHardware.setBrightness({ level: -1 }).catch(() => undefined);
  }, [leaveAmbient]);

  const enterAmbient = useCallback(() => {
    ambientModeRef.current = true;
    setAmbientMode(true);
    void KioskHardware.setBrightness({ level: AMBIENT_BRIGHTNESS }).catch(() => undefined);
  }, []);

  const connectEchoDropIn = useCallback(async (node: string, name: string) => {
    echoDropInRef.current?.disconnect();
    const token = storageGetSync('jarvis_api_key') ?? '';
    const client = new EchoDropInClient({
      node,
      token,
      onStateChange: updateEchoDropInState,
    });
    echoDropInRef.current = client;
    dropInWithRef.current = name;
    setDropInWith(name);
    updateEchoDropInState('connecting');
    try {
      await client.connect();
    } catch (error) {
      if (echoDropInRef.current === client) {
        echoDropInRef.current = null;
        dropInWithRef.current = null;
        setDropInWith(null);
        updateEchoDropInState('idle');
      }
      throw error;
    }
    return client;
  }, [updateEchoDropInState]);

  const disconnectEchoDropIn = useCallback(() => {
    echoDropInRef.current?.disconnect();
    echoDropInRef.current = null;
    dropInWithRef.current = null;
    setDropInWith(null);
    updateEchoDropInState('idle');
  }, [updateEchoDropInState]);

  const startRingingAlarm = useCallback((command: KioskTimerEventCommand) => {
    const timerId = command.timer_id || `satellite-${Date.now()}`;
    const title = command.name || 'Timer finished';
    // The timer's own record carries the rich alarm experience and snooze
    // length (Execution puts them on the fired timer); the satellite event only
    // names the timer, so the ringing screen shows what will actually play.
    const record = timersRef.current.find((timer) => timer.id === timerId);
    const isAlarm = record?.type === 'alarm' || Boolean(record?.alarm_content?.length);
    const kind: 'alarm' | 'timer' = isAlarm ? 'alarm' : 'timer';
    setRingingAlarm({
      timerId,
      title,
      kind,
      labels: record?.alarm_labels?.length ? record.alarm_labels : undefined,
      snoozeMinutes: record?.snooze_minutes,
      alarmContent: record?.alarm_content,
      sound: record?.sound,
      emoji: record?.emoji,
      targetDevice: record?.target_device,
      targetDevices: record?.target_devices,
    });
    wakeDisplay();
    void KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
    void KioskHardware.startAlarmRing({ timerId, title, kind, labels: record?.alarm_labels ?? undefined })
      .catch(() => undefined);
  }, [wakeDisplay]);

  const dismissRingingAlarm = useCallback(async () => {
    const alarm = ringingAlarm;
    if (!alarm) return;
    setActionError(null);
    await Promise.allSettled([
      KioskHardware.stopAlarmRing({ timerId: alarm.timerId, broadcastStop: true }),
      Promise.resolve(kioskClientRef.current?.sendTimerStopAll()),
    ]);
    try {
      const stopResult = await api.timerAction('stop', {
        title: alarm.title,
        type: alarm.kind,
        id: alarm.timerId,
      });
      if (stopResult && typeof stopResult === 'object' && 'status' in stopResult && (stopResult as { status?: string }).status !== 'SUCCESS') {
        throw new Error((stopResult as { message?: string }).message || 'Timer stop failed');
      }
    } catch (error) {
      reportFailure(`Could not dismiss ${alarm.title}`, error);
      return;
    }
    setRingingAlarm(null);
    void KioskHardware.setDucking({ active: false }).catch(() => undefined);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: STATES_KEY }),
      queryClient.invalidateQueries({ queryKey: TIMERS_KEY }),
    ]);
  }, [queryClient, reportFailure, ringingAlarm]);

  const snoozeRingingAlarm = useCallback(async () => {
    const alarm = ringingAlarm;
    if (!alarm) return;
    setActionError(null);
    await Promise.allSettled([
      KioskHardware.stopAlarmRing({ timerId: alarm.timerId, broadcastStop: true }),
      Promise.resolve(kioskClientRef.current?.sendTimerStopAll()),
    ]);
    try {
      const stopResult = await api.timerAction('stop', {
        title: alarm.title,
        type: alarm.kind,
        id: alarm.timerId,
      });
      if (stopResult && typeof stopResult === 'object' && 'status' in stopResult && (stopResult as { status?: string }).status !== 'SUCCESS') {
        throw new Error((stopResult as { message?: string }).message || 'Timer stop failed');
      }
    } catch (error) {
      reportFailure(`Could not stop ${alarm.title} before snoozing`, error);
      return;
    }
    // The length an alarm snoozes: the alarm's own, else the person's default
    // from Settings > Alarms (Identity), read rather than guessed. A plain timer
    // keeps the five minutes a timer always snoozed, which is also what the
    // phone notice's Snooze uses when it names no length.
    let snoozeFor = alarm.snoozeMinutes;
    if (!snoozeFor) {
      if (alarm.kind !== 'alarm') {
        snoozeFor = TIMER_SNOOZE_MINUTES;
      } else {
        try {
          const settings = typeof api.getAlarmSettings === 'function'
            ? await api.getAlarmSettings('me')
            : null;
          snoozeFor = settings?.default_snooze_minutes;
        } catch (error) {
          reportFailure(`Could not read the snooze length for ${alarm.title}`, error);
          return;
        }
        if (!snoozeFor) {
          reportFailure(
            `Could not read the snooze length for ${alarm.title}`,
            new Error('Set a default snooze length in Settings > Alarms'),
          );
          return;
        }
      }
    }
    try {
      const createResult = await api.createTimer({
        title: `${alarm.title} (Snoozed)`,
        // A snoozed alarm resumes the same experience on the same devices, for
        // the length the Snooze button promised.
        duration_str: `${snoozeFor} minutes`,
        type: alarm.kind,
        ...(alarm.alarmContent?.length ? { alarm_content: alarm.alarmContent } : {}),
        ...(alarm.sound ? { sound: alarm.sound } : {}),
        ...(alarm.emoji ? { emoji: alarm.emoji } : {}),
        ...(alarm.targetDevice ? { target_device: alarm.targetDevice } : {}),
        ...(alarm.targetDevices?.length ? { target_devices: alarm.targetDevices } : {}),
        ...(alarm.snoozeMinutes ? { snooze_minutes: alarm.snoozeMinutes } : {}),
      });
      if (createResult && typeof createResult === 'object' && 'status' in createResult && (createResult as { status?: string }).status !== 'SUCCESS') {
        throw new Error((createResult as { message?: string }).message || 'Snooze timer was not created');
      }
    } catch (error) {
      reportFailure(`Could not snooze ${alarm.title}`, error);
      return;
    }
    setRingingAlarm(null);
    void KioskHardware.setDucking({ active: false }).catch(() => undefined);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: STATES_KEY }),
      queryClient.invalidateQueries({ queryKey: TIMERS_KEY }),
    ]);
  }, [queryClient, reportFailure, ringingAlarm]);

  const statesQuery = useQuery({
    queryKey: STATES_KEY,
    queryFn: () => api.getEntities(),
    retry: 1,
  });
  const timersQuery = useQuery({
    queryKey: TIMERS_KEY,
    queryFn: () => api.getTimers(),
    refetchInterval: 10_000,
    retry: 1,
  });
  // A ringing alarm whose own record names no snooze length uses the person's
  // default from Settings > Alarms; the screen must show the length the Snooze
  // button will really use, so it asks Identity rather than guessing.
  const needsDefaultSnooze = Boolean(
    ringingAlarm && ringingAlarm.kind === 'alarm' && !ringingAlarm.snoozeMinutes,
  );
  const alarmSettingsQuery = useQuery({
    queryKey: ALARM_SETTINGS_KEY,
    queryFn: async () => (typeof api.getAlarmSettings === 'function' ? api.getAlarmSettings('me') : null),
    enabled: needsDefaultSnooze,
    staleTime: Infinity,
    retry: 1,
  });
  /** The snooze length the ringing alarm uses: its own, else the person's default. */
  const ringingSnoozeMinutes = ringingAlarm?.snoozeMinutes
    ?? (ringingAlarm?.kind === 'alarm' ? alarmSettingsQuery.data?.default_snooze_minutes : undefined);
  const calendarQuery = useQuery({
    queryKey: CALENDAR_KEY,
    queryFn: async () => {
      if (typeof api.getCalendarEvents !== 'function') return [];
      return toCalendarEvents(await api.getCalendarEvents());
    },
    refetchInterval: 60_000,
    retry: 0,
  });

  const states = statesQuery.data ?? EMPTY_STATES;
  const fleet = useMemo(() => extractEchoFleet(states as EchoState[]), [states]);
  const timers = (timersQuery.data ?? []).filter((timer) => timer.active);

  useEffect(() => {
    timersRef.current = timersQuery.data ?? [];
  }, [timersQuery.data]);
  const mediaPlayers = states.filter((state) => state.domain === 'media_player');
  const activeMedia = mediaPlayers.find((state) => state.state === 'playing') ?? mediaPlayers[0];
  // Home Hub reports volume as 0..1. Never invent a default: when it is not
  // published the slider is disabled and says so.
  const mediaVolume = activeMedia?.attributes?.volume_level;
  const reportedVolume = typeof mediaVolume === 'number'
    ? Math.max(0, Math.min(100, Math.round(mediaVolume * 100)))
    : null;
  const mediaTitle = typeof activeMedia?.attributes?.media_title === 'string' ? activeMedia.attributes.media_title : null;
  const mediaArtist = typeof activeMedia?.attributes?.media_artist === 'string' ? activeMedia.attributes.media_artist : null;
  const mediaArtwork = typeof activeMedia?.attributes?.entity_picture === 'string'
    ? activeMedia.attributes.entity_picture
    : (typeof activeMedia?.attributes?.entity_picture_local === 'string' ? activeMedia.attributes.entity_picture_local : null);
  const mediaMuted = activeMedia?.attributes?.is_volume_muted === true;
  const quickToggles = states
    .filter((state) => (state.domain === 'light' || state.domain === 'switch' || state.domain === 'scene') && state.state !== 'unavailable')
    .slice(0, 8);
  const lightToggles = quickToggles.filter((state) => state.domain === 'light');
  const switchToggles = quickToggles.filter((state) => state.domain === 'switch');
  const sceneToggles = quickToggles.filter((state) => state.domain === 'scene');

  const applySatelliteTimerEvent = useCallback((command: KioskTimerEventCommand) => {
    setSatelliteTimers((current) => {
      if (command.all && (command.event === 'cancelled' || command.event === 'finished')) return {};
      if (command.event === 'cancelled') {
        const alarm = ringingAlarmRef.current;
        if (alarm && (command.all || alarm.timerId === command.timer_id)) {
          void KioskHardware.stopAlarmRing({ timerId: alarm.timerId, broadcastStop: true }).catch(() => undefined);
          setRingingAlarm(null);
        }
        const next = { ...current };
        if (command.all) return {};
        delete next[command.timer_id];
        return next;
      }
      return {
        ...current,
        [command.timer_id]: {
          timerId: command.timer_id,
          name: command.name || 'Timer',
          totalSeconds: command.total_seconds,
          secondsLeft: command.seconds_left,
          active: command.is_active && command.event !== 'finished',
        },
      };
    });
    if (command.event === 'finished') startRingingAlarm(command);
  }, [startRingingAlarm]);

  const beginSatelliteDropIn = useCallback(async (command: {
    target: string;
    target_kind: string;
    room: string;
  }) => {
    wakeDisplay();
    void KioskHardware.setDucking({ active: true, gain: 0.3 }).catch(() => undefined);
    const room = command.room || command.target;
    try {
      if (command.target_kind === 'echo') {
        await connectEchoDropIn(command.target || room, command.target || room);
        return;
      }
      await startCall(room, command.target || 'Family call', {
        video: command.target_kind === 'kiosk',
      });
    } catch (error) {
      reportFailure('Could not start Drop In', error);
      void KioskHardware.setDucking({ active: false }).catch(() => undefined);
    }
  }, [connectEchoDropIn, reportFailure, startCall, wakeDisplay]);

  useEffect(() => {
    let active = true;
    let listener: { remove: () => Promise<void> } | null = null;

    const onHardware = (event: KioskHardwareEvent) => {
      if (typeof event.talkerDb === 'number' && Number.isFinite(event.talkerDb)) {
        setTalkerDbfs(event.talkerDb);
      }
      if (event.type === 'action_press') {
        wakeDisplay();
        void KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
        void JarvisAssist.start({ wake: true, handsFree: true }).catch(() => undefined);
        return;
      }
      if (event.type === 'mute_change') {
        const muted = event.muted ?? !hardwareMutedRef.current;
        updateHardwareMuted(muted);
        if (muted) {
          void JarvisAssist.stop().catch(() => undefined);
        } else {
          void JarvisAssist.start({ wake: true, handsFree: true }).catch(() => undefined);
        }
        sendSatelliteState();
        return;
      }
      if (event.type === 'volume_change') {
        if (typeof event.volume === 'number' && Number.isFinite(event.volume)) {
          setHardwareVolume(event.volume);
        }
        return;
      }
      if (event.type === 'peer_duck') {
        void KioskHardware.setDucking({ active: Boolean(event.active) }).catch(() => undefined);
        return;
      }
      if (event.type === 'peer_ring') {
        wakeDisplay();
        return;
      }
      if (event.type === 'peer_stop') {
        setRingingAlarm(null);
        void KioskHardware.stopAlarmRing().catch(() => undefined);
        void KioskHardware.setDucking({ active: false }).catch(() => undefined);
      }
    };

    void KioskHardware.addListener('hardware', onHardware).then((handle) => {
      if (active) listener = handle;
      else void handle.remove();
    }).catch(() => undefined);
    void KioskHardware.getHardwareState().then((state) => {
      if (!active) return;
      updateHardwareMuted(state.muted);
      setHardwareVolume(state.volume);
      setWakeWordModelReady(state.wakeWordModelReady);
    }).catch(() => undefined);
    void KioskHardware.configureArbitration({ node: identity.node }).catch(() => undefined);

    return () => {
      active = false;
      if (listener) void listener.remove();
    };
  }, [identity.node, sendSatelliteState, updateHardwareMuted, wakeDisplay]);

  useEffect(() => {
    let active = true;
    let listener: { remove: () => Promise<void> } | null = null;

    const onAssist = (event: AssistEvent) => {
      if (event.type === 'level' && typeof event.level === 'number') {
        setLocalLevel(Math.max(0, Math.min(100, event.level)));
        setTalkerDbfs(amplitudeToDbfs(event.level));
        return;
      }
      if (event.type === 'partial' && typeof event.text === 'string') {
        setLocalPartial(event.text);
        return;
      }
      if (event.type === 'transcript' && typeof event.text === 'string') {
        setLocalTranscript(event.text);
        setLocalPartial('');
        localReplyRef.current = '';
        setLocalReply('');
        setAssistReaction(null);
        return;
      }
      if (event.type === 'sentence' && typeof event.text === 'string') {
        setLocalReply((prev) => {
          const next = prev ? `${prev} ${event.text}` : String(event.text);
          localReplyRef.current = next;
          return next;
        });
        return;
      }
      if (event.type === 'reply' && typeof event.text === 'string') {
        localReplyRef.current = event.text;
        setLocalReply(event.text);
        return;
      }
      if (event.type === 'error') {
        if (event.code === 'local_ai_offline') {
          // Local AI offline is a limitation, not a failure: calm message, no red face.
          offlineNoticeRef.current = true;
          const offlineText = event.text || "My thinking brain is offline right now.";
          localReplyRef.current = offlineText;
          setLocalReply(offlineText);
          setLocalPartial('');
          setAssistReaction(null);
          assistStateRef.current = 'idle';
          setAssistState('idle');
          void KioskHardware.setDucking({ active: false }).catch(() => undefined);
          sendSatelliteState();
          return;
        }
        flashAssistReaction('error', 2400);
        assistStateRef.current = 'idle';
        setAssistState('idle');
        setLocalPartial('');
        void KioskHardware.setDucking({ active: false }).catch(() => undefined);
        sendSatelliteState();
        return;
      }
      if (event.type !== 'state' || typeof event.text !== 'string') return;
      const next = event.text as AssistState;
      if (next !== 'idle' && next !== 'listening' && next !== 'thinking' && next !== 'speaking') return;
      assistStateRef.current = next;
      setAssistState(next);
      if (next === 'listening') {
        setLocalTranscript('');
        setLocalPartial('');
        localReplyRef.current = '';
        setLocalReply('');
        setAssistReaction(null);
        offlineNoticeRef.current = false;
        wakeDisplay();
        void KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
      } else if (next === 'speaking') {
        wakeDisplay();
        void KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
      } else if (next === 'idle' && !ringingAlarmRef.current) {
        void KioskHardware.setDucking({ active: false }).catch(() => undefined);
        if (localReplyRef.current && !offlineNoticeRef.current) flashAssistReaction('happy', 1800);
        offlineNoticeRef.current = false;
      }
      sendSatelliteState();
    };

    void JarvisAssist.addListener('assist', onAssist).then((handle) => {
      if (active) listener = handle;
      else void handle.remove();
    }).catch(() => undefined);

    return () => {
      active = false;
      if (listener) void listener.remove();
    };
  }, [flashAssistReaction, sendSatelliteState, wakeDisplay]);

  useEffect(() => {
    // The native bridge reports whether an offline wake-word model is ready.
    // Do not open a browser microphone speculatively when it is not.
    if (hardwareMuted || !wakeWordModelReady) return;
    void JarvisAssist.start({ wake: true, handsFree: true }).catch(() => undefined);
    return () => {
      void JarvisAssist.stop().catch(() => undefined);
    };
  }, [hardwareMuted, wakeWordModelReady]);

  useEffect(() => {
    const token = storageGetSync('jarvis_api_key') ?? '';
    const client = new KioskSatelliteClient({
      node: identity.node,
      name: identity.name,
      area: identity.area,
      sendspinClientId: identity.sendspinClientId,
      token,
      onOpen: () => sendSatelliteState(),
      onAnnounce: (command) => {
        wakeDisplay();
        void (async () => {
          await KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
          try {
            if (command.message) {
              await JarvisAssist.speak({ text: command.message }).catch(() => undefined);
            } else if (command.media_id) {
              try {
                const mediaUrl = new URL(command.media_id, window.location.href).toString();
                await new Audio(mediaUrl).play().catch(() => undefined);
              } catch {
                // An invalid media id never breaks the announcement command.
              }
            }
          } finally {
            await KioskHardware.setDucking({ active: false }).catch(() => undefined);
          }
        })().catch(() => undefined);
      },
      onStartConversation: (command) => {
        wakeDisplay();
        void KioskHardware.setDucking({ active: true, gain: 0.25 }).catch(() => undefined);
        const begin = async () => {
          if (command.start_message) await JarvisAssist.speak({ text: command.start_message });
          await JarvisAssist.start({ wake: true, handsFree: true });
        };
        void begin().catch(() => undefined);
      },
      onTimerEvent: applySatelliteTimerEvent,
      onSetDnd: (enabled) => {
        updateDnd(enabled);
        sendSatelliteState();
      },
      onSetMute: (muted) => {
        updateHardwareMuted(muted);
        if (muted) void JarvisAssist.stop().catch(() => undefined);
        else void JarvisAssist.start({ wake: true, handsFree: true }).catch(() => undefined);
        sendSatelliteState();
      },
      onStartDropIn: (command) => {
        void beginSatelliteDropIn(command);
      },
      onEndDropIn: () => {
        if (echoDropInRef.current) disconnectEchoDropIn();
        else endCall();
      },
      onTimerStopAll: () => {
        setRingingAlarm(null);
        void KioskHardware.stopAlarmRing().catch(() => undefined);
      },
      onDuck: (command) => {
        void KioskHardware.setDucking({ active: command.active }).catch(() => undefined);
      },
    });
    kioskClientRef.current = client;
    client.connect();

    return () => {
      if (kioskClientRef.current === client) kioskClientRef.current = null;
      client.disconnect();
    };
  }, [
    applySatelliteTimerEvent,
    beginSatelliteDropIn,
    disconnectEchoDropIn,
    endCall,
    identity.area,
    identity.name,
    identity.node,
    identity.sendspinClientId,
    sendSatelliteState,
    updateDnd,
    updateHardwareMuted,
    wakeDisplay,
  ]);

  useEffect(() => {
    if (!ambientEnabled || ambientMode) return;
    const timeoutMs = Math.max(1, ambientTimeoutMinutes) * 60_000;
    const remainingMs = timeoutMs - (Date.now() - lastActivityAt);
    const timer = window.setTimeout(() => {
      if (ambientEnabled && !ambientMode) enterAmbient();
    }, Math.max(0, remainingMs));
    return () => window.clearTimeout(timer);
  }, [ambientEnabled, ambientMode, ambientTimeoutMinutes, enterAmbient, lastActivityAt]);

  useEffect(() => {
    const markActivity = () => {
      if (ambientModeRef.current) {
        wakeDisplay();
        return;
      }
      setLastActivityAt(Date.now());
    };
    window.addEventListener('pointerdown', markActivity);
    window.addEventListener('keydown', markActivity);
    return () => {
      window.removeEventListener('pointerdown', markActivity);
      window.removeEventListener('keydown', markActivity);
    };
  }, [wakeDisplay]);

  useEffect(() => {
    sendSatelliteState();
  }, [assistState, dnd, dropInWith, echoDropInState, hardwareMuted, sendSatelliteState]);

  useEffect(() => {
    ringingAlarmRef.current = ringingAlarm;
  }, [ringingAlarm]);

  useEffect(() => () => {
    disconnectEchoDropIn();
    endCall();
  }, [disconnectEchoDropIn, endCall]);

  const voiceDevice: EchoDeviceSummary | undefined = fleet.find((device) => device.lastHeard || device.lastReply);
  const voiceKey = voiceDevice
    ? `${voiceDevice.node}:${voiceDevice.lastHeard ?? ''}:${voiceDevice.lastReply ?? ''}`
    : null;
  const showVoice = Boolean(voiceKey && voiceKey !== dismissedVoice);
  const zone = weather.data?.timezone ?? undefined;
  const time = formatDate(now, { hour: 'numeric', minute: '2-digit' }, zone);
  const date = formatDate(now, { weekday: 'long', month: 'long', day: 'numeric' }, zone);

  /** A command changes hub state; refetch both the entity and timer snapshots. */
  const refreshKioskData = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: STATES_KEY }),
      queryClient.invalidateQueries({ queryKey: TIMERS_KEY }),
    ]);
  };

  const stopTimer = async (timer: TimerRecord) => {
    setActionError(null);
    try {
      const type = timer.type === 'alarm' || timer.type === 'reminder' ? timer.type : 'timer';
      await api.timerAction('stop', { title: timer.title, type, id: timer.id });
      await refreshKioskData();
      void haptics.trigger('medium');
    } catch (error) {
      reportFailure(`Could not stop ${timer.title}`, error);
    }
  };

  const controlMedia = async (
    service: 'media_play' | 'media_pause' | 'media_next_track' | 'media_previous_track' | 'volume_set' | 'volume_mute',
    data?: Record<string, unknown>,
  ) => {
    if (!activeMedia) return;
    setActionError(null);
    try {
      await api.callHaService('media_player', service, activeMedia.entity_id, data ?? null);
      await refreshKioskData();
      void haptics.trigger('light');
    } catch (error) {
      reportFailure(`Could not control ${activeMedia.friendly_name}`, error);
    }
  };

  const toggleRoom = async (entityId: string, isOn: boolean) => {
    setActionError(null);
    try {
      await api.callHaService(entityId.split('.', 1)[0] ?? '', isOn ? 'turn_off' : 'turn_on', entityId);
      await refreshKioskData();
      void haptics.trigger('light');
    } catch (error) {
      reportFailure(`Could not switch ${entityId}`, error);
    }
  };

  const answer = async (video: boolean) => {
    const target = call ?? activeCalls[0];
    if (!target) {
      setActionError('No incoming Drop-In call is available to answer.');
      return;
    }
    setActionError(null);
    setCameraError(null);
    if (video && !navigator.mediaDevices?.getUserMedia) {
      setCameraError(cameraErrorMessage());
      return;
    }
    try {
      await startCall(callRoom(target), target.name || 'Family call', { video, private: target.private });
      void haptics.trigger('medium');
    } catch (error) {
      if (video) setCameraError(cameraErrorMessage(error));
      else reportFailure('Could not answer the Drop-In', error);
    }
  };

  const handleToggleCamera = async () => {
    setCameraError(null);
    if (!cameraOn && !navigator.mediaDevices?.getUserMedia) {
      setCameraError(cameraErrorMessage());
      return;
    }
    try {
      await toggleCamera();
      void haptics.trigger('light');
    } catch (error) {
      setCameraError(cameraErrorMessage(error));
    }
  };

  const dropInto = async (device: EchoDeviceSummary) => {
    if (!device.satelliteEntityId && !device.dropInEntityId) {
      setActionError(`Drop-In is unavailable for ${device.name}: Home Hub has no satellite or drop-in entity for it.`);
      return;
    }
    setActionError(null);
    try {
      if (browserSupportsEchoAudio()) {
        try {
          await connectEchoDropIn(device.node, device.name);
        } catch {
          // Older WebViews lack the WebCodecs/audio-worklet path. The regular
          // family call transport still gives the room a usable audio session.
          await startCall(device.node, device.name, { video: false });
        }
      } else {
        await startCall(device.node, device.name, { video: false });
      }
      void haptics.trigger('medium');
      setRoomsOpen(false);
    } catch (error) {
      reportFailure(`Could not drop in on ${device.name}`, error);
    }
  };

  const currentTemp = weather.data?.current.temp;
  const temperature = currentTemp === null || currentTemp === undefined
    ? 'temperature not reported'
    : `${Math.round(currentTemp)}${weather.data?.units.temp ?? ''}`;
  const todayForecast = weather.data?.daily?.[0];
  const nextHours = (weather.data?.hourly ?? []).slice(0, 4);
  const weatherIsDay = weather.data?.current?.is_day ?? true;
  const nowMinuteBucket = Math.floor(now.getTime() / 60000);
  const calendarEvents = useMemo(() => {
    const minuteNow = nowMinuteBucket * 60000;
    return (calendarQuery.data ?? [])
      .filter((event) => {
        const ts = Date.parse(event.start_time);
        if (Number.isNaN(ts)) return false;
        const endTs = event.end_time ? Date.parse(event.end_time) : NaN;
        return (Number.isNaN(endTs) ? ts >= minuteNow - 60 * 60 * 1000 : endTs >= minuteNow);
      })
      .sort((a, b) => Date.parse(a.start_time) - Date.parse(b.start_time))
      .slice(0, 4);
  }, [calendarQuery.data, nowMinuteBucket]);

  const ambientTimerPills = useMemo(() => {
    const pills: Array<{ id: string; name: string; seconds: number }> = [];
    for (const timer of timers) {
      const expiresAt = Date.parse(timer.expires_at);
      const seconds = Number.isFinite(expiresAt)
        ? Math.floor((expiresAt - now.getTime()) / 1_000)
        : timer.duration_sec ?? 0;
      if (seconds > 0) {
        pills.push({ id: timer.id, name: timer.title, seconds });
      }
    }
    for (const timer of Object.values(satelliteTimers)) {
      if (timer.active && timer.secondsLeft > 0) {
        pills.push({ id: timer.timerId, name: timer.name, seconds: timer.secondsLeft });
      }
    }
    return pills;
  }, [now, satelliteTimers, timers]);

  const dropInConnected = echoDropInState === 'connected' || call?.status === 'connected';
  const dropInRinging = echoDropInState === 'connecting'
    || call?.status === 'connecting'
    || Boolean(call?.outgoing && call.status === 'connected');

  const localAssistActive = assistState === 'listening' || assistState === 'thinking' || assistState === 'speaking';
  const showLocalVoiceStage = localAssistActive || assistReaction !== null;
  const jarvisFaceState = ambientMode ? 'sleeping' : faceStateFor(assistState, assistReaction);
  const localCaption = cleanVoiceDisplayText(localReply) || (localPartial ? cleanVoiceDisplayText(localPartial) : '');

  const handleJarvisTap = useCallback(() => {
    if (assistState === 'listening') {
      void JarvisAssist.finish?.();
      return;
    }
    if (assistState === 'thinking') {
      void JarvisAssist.stop();
      return;
    }
    if (assistState === 'speaking') {
      void JarvisAssist.stopSpeaking();
      return;
    }
    wakeDisplay();
    setActionError(null);
    void JarvisAssist.start({ wake: false, handsFree: true }).catch(() => {
      flashAssistReaction('error', 2400);
    });
  }, [assistState, flashAssistReaction, wakeDisplay]);

  return (
    <div className="min-h-dvh w-full bg-slate-950 px-3 pb-[calc(var(--safe-bottom)+1.5rem)] pt-[calc(var(--safe-top)+1rem)] text-slate-100 sm:px-5 lg:px-8">
      <div className="mx-auto flex max-w-[1600px] flex-col gap-4 sm:gap-5">
        <header className="flex flex-wrap items-start justify-between gap-3">
          {kioskMode !== 'jarvis-face' ? (
            <div className="flex items-start gap-3">
              <button
                type="button"
                data-testid="kiosk-jarvis-badge"
                onClick={handleJarvisTap}
                aria-label="Tap to talk to Jarvis"
                className={`${TOUCH} flex items-center gap-2 rounded-2xl border border-indigo-400/25 bg-slate-900/70 px-2 py-1 pr-3 text-left hover:bg-slate-800/80`}
              >
                <JarvisHead state={jarvisFaceState} level={localLevel} size={44} compact />
                <span className="hidden sm:block">
                  <span className="block text-[10px] font-semibold uppercase tracking-[0.2em] text-indigo-300">Jarvis</span>
                  <span className="block text-xs text-slate-300">{localAssistActive ? 'Listening...' : 'Tap to talk'}</span>
                </span>
              </button>
              <div>
                <p className="text-xs font-semibold uppercase tracking-[0.2em] text-indigo-300">Jarvis | smart display</p>
                <p data-testid="kiosk-clock" className="text-4xl font-light tabular-nums text-white sm:text-5xl lg:text-6xl">{time}</p>
                <p data-testid="kiosk-date" className="text-sm text-slate-300 sm:text-base">{date}</p>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-indigo-300">Jarvis | smart display</p>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center rounded-xl border border-slate-700 bg-slate-900 p-1" aria-label="Kiosk mode">
              <button
                type="button"
                data-testid="kiosk-mode-echo-home"
                aria-pressed={kioskMode === 'echo-home'}
                onClick={() => setKioskMode('echo-home')}
                className={`${TOUCH} rounded-lg px-3 text-sm font-semibold ${kioskMode === 'echo-home' ? 'bg-indigo-500 text-white' : 'text-slate-300 hover:bg-slate-800'}`}
              >
                Echo Home
              </button>
              <button
                type="button"
                data-testid="kiosk-mode-jarvis-face"
                aria-pressed={kioskMode === 'jarvis-face'}
                onClick={() => setKioskMode('jarvis-face')}
                className={`${TOUCH} rounded-lg px-3 text-sm font-semibold ${kioskMode === 'jarvis-face' ? 'bg-indigo-500 text-white' : 'text-slate-300 hover:bg-slate-800'}`}
              >
                Jarvis Face
              </button>
            </div>
            {dnd && (
              <span data-testid="kiosk-dnd-badge" className="rounded-full border border-violet-400/40 bg-violet-950/60 px-3 py-2 text-xs font-bold uppercase tracking-wider text-violet-200">
                DND
              </span>
            )}
            {hardwareMuted && (
              <span data-testid="kiosk-mute-badge" className="rounded-full border border-red-400/40 bg-red-950/60 px-3 py-2 text-xs font-bold uppercase tracking-wider text-red-200">
                Muted
              </span>
            )}
            <button
              type="button"
              onClick={enterAmbient}
              aria-label="Night Clock"
              className={`${TOUCH} flex items-center gap-2 rounded-xl border border-indigo-400/40 bg-indigo-950/60 px-4 text-sm font-semibold text-indigo-100 hover:bg-indigo-900/60`}
            >
              <Moon size={17} aria-hidden /> Night Clock
            </button>
            <button
              type="button"
              onClick={() => {
                setAmbientEnabled((enabled) => !enabled);
                setLastActivityAt(Date.now());
              }}
              aria-label={ambientEnabled ? 'Disable ambient clock' : 'Enable ambient clock'}
              aria-pressed={ambientEnabled}
              className={`${TOUCH} rounded-xl border border-slate-700 bg-slate-800 px-4 text-sm font-semibold text-slate-100 hover:bg-slate-700`}
            >
              Ambient {ambientEnabled ? 'on' : 'off'}
            </button>
            <select
              aria-label="Idle clock timeout"
              value={ambientTimeoutMinutes}
              disabled={!ambientEnabled}
              onChange={(event) => {
                setAmbientTimeoutMinutes(Number(event.target.value));
                setLastActivityAt(Date.now());
              }}
              className={`${TOUCH} rounded-xl border border-slate-700 bg-slate-800 px-3 text-sm font-semibold text-slate-100 disabled:opacity-50`}
            >
              <option value={1}>1 min idle</option>
              <option value={5}>5 min idle</option>
              <option value={10}>10 min idle</option>
              <option value={30}>30 min idle</option>
            </select>
            <button
              type="button"
              onClick={() => setCamerasOpen(true)}
              aria-label="Cameras"
              className={`${TOUCH} flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-800 px-4 text-sm font-semibold text-slate-100 hover:bg-slate-700`}
            >
              <Camera size={17} aria-hidden /> Cameras
            </button>
            <button
              type="button"
              onClick={() => setRoomsOpen((open) => !open)}
              aria-expanded={roomsOpen}
              aria-label="Drop In rooms"
              className={`${TOUCH} flex items-center gap-2 rounded-xl bg-indigo-500 px-4 text-sm font-semibold text-white hover:bg-indigo-400`}
            >
              <Phone size={17} aria-hidden /> Drop In rooms <ChevronDown size={15} aria-hidden />
            </button>
          </div>
        </header>

        {actionError && (
          <p role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-950/60 p-3 text-sm text-red-100">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden /> {actionError}
          </p>
        )}
        {statesQuery.isError && (
          <p role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-950/60 p-3 text-sm text-red-100">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
            Home Hub is unavailable: {messageError(statesQuery.error)}. Drop-In rooms and quick controls cannot be shown.
          </p>
        )}

        {kioskMode === 'jarvis-face' && (
          <section
            data-testid="kiosk-jarvis-face-mode"
            className="rounded-3xl border border-indigo-500/20 bg-gradient-to-b from-slate-900 to-slate-950 px-6 py-6 pb-24 md:py-8"
          >
            <div className="mx-auto flex w-full max-w-6xl flex-col items-center justify-center gap-6 md:min-h-[calc(100dvh-14rem)] md:flex-row md:items-center md:justify-between md:gap-10">
              <div className="flex flex-col items-center justify-center text-center md:w-[42%]">
                {!showLocalVoiceStage ? (
                  <button
                    type="button"
                    data-testid="jarvis-face-ask"
                    onClick={handleJarvisTap}
                    aria-label="Tap to ask Jarvis"
                    className={`${TOUCH} rounded-full p-2 transition-transform hover:scale-[1.02] active:scale-[0.99]`}
                  >
                    <JarvisHead state={jarvisFaceState} level={localLevel} size={240} />
                  </button>
                ) : (
                  <div aria-hidden="true" className="h-[256px] w-[256px]" />
                )}
                <p className="mt-3 text-sm font-semibold uppercase tracking-[0.24em] text-indigo-300">
                  {localAssistActive ? 'Jarvis is listening' : 'Tap to ask Jarvis'}
                </p>
              </div>

              <div className="flex flex-1 flex-col items-center justify-center gap-4 text-center md:items-start md:text-left">
                <p data-testid="jarvis-face-clock" className="text-6xl font-light tabular-nums text-white sm:text-7xl lg:text-8xl">{time}</p>
                <p data-testid="jarvis-face-date" className="text-lg text-slate-300 sm:text-xl">{date}</p>
                <div className="flex flex-wrap items-center justify-center gap-3 md:justify-start">
                  <span data-testid="jarvis-face-weather" className="inline-flex items-center gap-2 rounded-full border border-slate-700 bg-slate-900/80 px-4 py-2 text-sm font-semibold text-slate-100">
                    {weatherGlyph(weather.data?.current?.icon, weatherIsDay)}
                    <span>{temperature}</span>
                  </span>
                  {ambientTimerPills.slice(0, 3).map((timer) => (
                    <span key={timer.id} className="rounded-full border border-indigo-400/30 bg-indigo-950/50 px-4 py-2 text-sm font-semibold tabular-nums text-indigo-100">
                      {timer.name} {formatCountdown(timer.seconds)}
                    </span>
                  ))}
                </div>
                <button
                  type="button"
                  data-testid="kiosk-return-echo-home"
                  onClick={() => setKioskMode('echo-home')}
                  className={`${TOUCH} mt-2 rounded-xl border border-slate-700 bg-slate-800 px-5 text-sm font-semibold text-slate-100 hover:bg-slate-700`}
                >
                  Return to Echo Home
                </button>
              </div>
            </div>
          </section>
        )}

        <div className={kioskMode === 'echo-home' ? 'grid grid-cols-1 items-start gap-4 pb-24 sm:grid-cols-2 lg:grid-cols-3' : 'hidden'}>
          <section data-testid="kiosk-weather" className="min-w-[280px] rounded-2xl border border-slate-700/70 bg-slate-900/80 p-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-300"><Cloud size={17} aria-hidden /> Weather</h2>
            {weather.isPending && <p role="status" className="mt-2 text-sm text-slate-300">Loading forecast...</p>}
            {weather.isError && (
              <p role="alert" className="mt-2 text-sm text-red-200">
                Forecast unavailable: {messageError(weather.error)}
              </p>
            )}
            {weather.data && (
              <div className="mt-2">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="text-3xl font-light text-white">{temperature}</p>
                    <p className="text-sm text-slate-200">{weather.data.current.label || 'condition not reported'}</p>
                    <p className="mt-1 text-xs text-slate-400">{weather.data.location.name}</p>
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    {weatherGlyph(weather.data.current.icon, weatherIsDay)}
                    {todayForecast && (todayForecast.high !== null || todayForecast.low !== null) && (
                      <p className="text-xs text-slate-300">
                        H {todayForecast.high === null ? '--' : `${Math.round(todayForecast.high)}${weather.data.units.temp}`}
                        {' / '}
                        L {todayForecast.low === null ? '--' : `${Math.round(todayForecast.low)}${weather.data.units.temp}`}
                      </p>
                    )}
                  </div>
                </div>
                {nextHours.length > 0 && (
                  <div className="mt-3 grid grid-cols-4 gap-2" data-testid="kiosk-weather-hours">
                    {nextHours.map((hour) => (
                      <div key={hour.time} className="rounded-lg bg-slate-800/80 px-2 py-2 text-center">
                        <p className="text-[11px] text-slate-400">{formatEventTime(hour.time, weather.data.timezone ?? undefined)}</p>
                        <p className="mt-1 text-sm font-semibold text-white">
                          {hour.temp === null ? '--' : `${Math.round(hour.temp)}${weather.data.units.temp}`}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>

          <section data-testid="kiosk-calendar" className="min-w-[280px] rounded-2xl border border-slate-700/70 bg-slate-900/80 p-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-300"><CalendarDays size={17} aria-hidden /> Agenda</h2>
            {calendarQuery.isPending && <p role="status" className="mt-2 text-sm text-slate-300">Loading calendar...</p>}
            {calendarQuery.isError && (
              <p role="status" className="mt-2 text-sm text-slate-400">Calendar unavailable. Connect a calendar in settings.</p>
            )}
            {!calendarQuery.isPending && !calendarQuery.isError && calendarEvents.length === 0 && (
              <p role="status" className="mt-2 text-sm text-slate-400">No upcoming events.</p>
            )}
            {calendarEvents.length > 0 && (
              <ul className="mt-3 space-y-2">
                {calendarEvents.map((event, index) => (
                  <li key={event.id || `${event.summary}-${event.start_time}-${index}`} className="rounded-xl bg-slate-800/80 px-3 py-2">
                    <p className="truncate text-sm font-semibold text-white">{event.summary}</p>
                    <p className="text-xs text-slate-400">
                      {formatEventDay(event.start_time, weather.data?.timezone ?? undefined)} {formatEventTime(event.start_time, weather.data?.timezone ?? undefined)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section data-testid="now-playing" className="min-w-[280px] rounded-2xl border border-slate-700/70 bg-slate-900/80 p-4">
            <h2 className="text-sm font-semibold text-slate-300">Now Playing</h2>
            {activeMedia ? (
              <>
                <div className="mt-2 flex items-start gap-3">
                  {mediaArtwork ? (
                    <img src={mediaArtwork} alt="" className="h-16 w-16 rounded-xl border border-slate-700 object-cover" loading="lazy" />
                  ) : (
                    <div className="flex h-16 w-16 items-center justify-center rounded-xl border border-slate-700 bg-slate-800 text-slate-400">
                      <Play size={22} aria-hidden />
                    </div>
                  )}
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-lg font-semibold text-white">{mediaTitle || activeMedia.friendly_name}</p>
                    <p className="truncate text-sm text-slate-300">{mediaArtist || activeMedia.friendly_name}</p>
                    <p className="text-xs text-slate-400">state: {activeMedia.state}</p>
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button
                    type="button"
                    aria-label="Previous track"
                    onClick={() => void controlMedia('media_previous_track')}
                    className={`${TOUCH} flex items-center gap-2 rounded-xl bg-slate-700 px-3 text-sm font-semibold text-white hover:bg-slate-600`}
                  ><SkipBack size={16} aria-hidden /></button>
                  <button
                    type="button"
                    aria-label="Play music"
                    onClick={() => void controlMedia('media_play')}
                    className={`${TOUCH} flex items-center gap-2 rounded-xl bg-indigo-500 px-4 text-sm font-semibold text-white hover:bg-indigo-400`}
                  ><Play size={16} aria-hidden /> Play</button>
                  <button
                    type="button"
                    aria-label="Pause music"
                    onClick={() => void controlMedia('media_pause')}
                    className={`${TOUCH} flex items-center gap-2 rounded-xl bg-slate-700 px-4 text-sm font-semibold text-white hover:bg-slate-600`}
                  ><Pause size={16} aria-hidden /> Pause</button>
                  <button
                    type="button"
                    aria-label="Next track"
                    onClick={() => void controlMedia('media_next_track')}
                    className={`${TOUCH} flex items-center gap-2 rounded-xl bg-slate-700 px-3 text-sm font-semibold text-white hover:bg-slate-600`}
                  ><SkipForward size={16} aria-hidden /></button>
                </div>
                <div className="mt-3 block text-xs text-slate-300">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2"><Volume2 size={15} aria-hidden /> Volume</span>
                    <button
                      type="button"
                      aria-label={mediaMuted ? 'Unmute media' : 'Mute media'}
                      aria-pressed={mediaMuted}
                      onClick={() => void controlMedia('volume_mute', { is_volume_muted: !mediaMuted })}
                      className={`${TOUCH} rounded-lg px-3 text-xs font-semibold ${mediaMuted ? 'bg-amber-500 text-slate-950' : 'bg-slate-700 text-white hover:bg-slate-600'}`}
                    >
                      {mediaMuted ? <span className="inline-flex items-center gap-1"><VolumeX size={14} aria-hidden /> Muted</span> : <span className="inline-flex items-center gap-1"><Volume2 size={14} aria-hidden /> Mute</span>}
                    </button>
                  </div>
                  {reportedVolume === null ? (
                    <>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={0}
                        disabled
                        aria-label="Volume"
                        className={`${TOUCH} w-full accent-indigo-400 disabled:opacity-50`}
                      />
                      <span role="status" className="mt-1 block text-[11px] text-amber-300">Volume not reported by Home Hub.</span>
                    </>
                  ) : (
                    <input
                      key={`${activeMedia?.entity_id ?? 'media'}:${reportedVolume}`}
                      type="range"
                      min={0}
                      max={100}
                      defaultValue={reportedVolume}
                      aria-label="Volume"
                      onChange={(event) => void controlMedia('volume_set', { volume_level: Number(event.target.value) / 100 })}
                      className={`${TOUCH} w-full accent-indigo-400`}
                    />
                  )}
                </div>
              </>
            ) : (
              <p role="status" className="mt-2 text-sm text-slate-400">
                No media player entities are published by Home Hub.
              </p>
            )}
          </section>

          <section data-testid="active-timers" className="min-w-[280px] rounded-2xl border border-slate-700/70 bg-slate-900/80 p-4 sm:col-span-2 lg:col-span-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-300"><Clock size={17} aria-hidden /> Active timers</h2>
            {timersQuery.isPending && <p role="status" className="mt-2 text-sm text-slate-300">Loading timers...</p>}
            {timersQuery.isError && (
              <p role="alert" className="mt-2 text-sm text-red-200">Timers unavailable: {messageError(timersQuery.error)}</p>
            )}
            {!timersQuery.isPending && !timersQuery.isError && timers.length === 0 && (
              <p role="status" className="mt-2 text-sm text-slate-400">No active timers.</p>
            )}
            {timers.length > 0 && (
              <ul className="mt-3 flex flex-wrap gap-3">
                {timers.map((timer) => (
                  <li key={timer.id} className={`${TOUCH} flex items-center gap-3 rounded-xl bg-slate-800 px-3`}>
                    <span className="text-sm font-semibold text-white">{timer.title}</span>
                    <button
                      type="button"
                      aria-label={`Stop ${timer.title}`}
                      onClick={() => void stopTimer(timer)}
                      className={`${TOUCH} flex items-center gap-2 rounded-lg bg-red-500 px-3 text-sm font-bold text-white hover:bg-red-400`}
                    >
                      <Square size={15} aria-hidden /> Stop
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section data-testid="quick-rooms" className="min-w-[280px] rounded-2xl border border-slate-700/70 bg-slate-900/80 p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-300">Quick room controls</h2>
              <div className="flex flex-wrap gap-1 text-[11px]">
                {lightToggles.length > 0 && <span className="rounded-full bg-amber-500/15 px-2 py-1 text-amber-200">Lights {lightToggles.filter((e) => e.state === 'on').length}/{lightToggles.length}</span>}
                {switchToggles.length > 0 && <span className="rounded-full bg-sky-500/15 px-2 py-1 text-sky-200">Switches {switchToggles.filter((e) => e.state === 'on').length}/{switchToggles.length}</span>}
                {sceneToggles.length > 0 && <span className="rounded-full bg-violet-500/15 px-2 py-1 text-violet-200">Scenes {sceneToggles.length}</span>}
              </div>
            </div>
            {quickToggles.length === 0 ? (
              <p role="status" className="mt-2 text-sm text-slate-400">No switchable room entities are published by Home Hub.</p>
            ) : (
              <div className="mt-3 space-y-3">
                {([
                  { label: 'Lights', items: lightToggles },
                  { label: 'Switches', items: switchToggles },
                  { label: 'Scenes', items: sceneToggles },
                ] as const).filter((group) => group.items.length > 0).map((group) => (
                  <div key={group.label}>
                    <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-slate-400">{group.label}</p>
                    <ul className="grid grid-cols-1 gap-2">
                      {group.items.map((entity) => {
                        const isOn = entity.state === 'on';
                        const isScene = entity.domain === 'scene';
                        return (
                          <li key={entity.entity_id} className={`${TOUCH} flex items-center justify-between gap-3 rounded-xl px-3 ${isOn ? 'bg-emerald-900/35 ring-1 ring-emerald-400/30' : 'bg-slate-800'}`}>
                            <span className="truncate text-sm">{entity.friendly_name}</span>
                            <button
                              type="button"
                              aria-label={`Toggle ${entity.friendly_name}`}
                              onClick={() => void toggleRoom(entity.entity_id, isOn)}
                              className={`${TOUCH} rounded-lg px-3 text-xs font-semibold ${isOn ? 'bg-emerald-500 text-emerald-950 hover:bg-emerald-400' : 'bg-slate-600 text-white hover:bg-slate-500'}`}
                            >
                              {isScene ? 'Run' : (isOn ? 'On' : 'Off')}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section
            data-testid="dropin-bar"
            aria-label="Audio and video Drop-In"
            className="min-w-[280px] rounded-2xl border border-indigo-500/30 bg-indigo-950/40 p-4 sm:col-span-2 lg:col-span-3"
          >
            <h2 className="flex items-center gap-2 text-sm font-semibold text-indigo-200"><Phone size={17} aria-hidden /> Audio &amp; video Drop-In</h2>
            <p data-testid="echo-dropin-status" className="mt-1 text-xs text-indigo-200">
              Echo Drop-In: {echoDropInState}{dropInWith ? ` | ${dropInWith}` : ''} | Hardware volume {Math.round(hardwareVolume * 100)}%
            </p>
            {cameraError && (
              <p role="alert" className="mt-2 flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-950/40 p-3 text-sm text-amber-100">
                <CameraOff size={16} className="mt-0.5 shrink-0" aria-hidden /> {cameraError}
              </p>
            )}
            {call && <p className="mt-1 text-xs text-indigo-200">{call.name} | {call.status}</p>}
            {activeCalls.map((active) => (
              <p key={active.token} className="mt-1 truncate text-sm text-white">
                {active.caller ? `${active.caller} to ` : ''}{active.name}
                {active.video ? ' | video' : ' | audio'}
              </p>
            ))}
            {activeCalls.length === 0 && !call && echoDropInState === 'idle' && (
              <p role="status" className="mt-2 text-sm text-indigo-200">No active Drop-In calls.</p>
            )}
            <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-6">
              <button
                type="button"
                onClick={() => void answer(false)}
                className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-emerald-500 px-3 text-sm font-bold text-emerald-950 hover:bg-emerald-400`}
              ><Phone size={17} aria-hidden /> Answer (Audio)</button>
              <button
                type="button"
                onClick={() => void answer(true)}
                className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-sky-500 px-3 text-sm font-bold text-white hover:bg-sky-400`}
              ><Video size={17} aria-hidden /> Answer (Video)</button>
              <button
                type="button"
                onClick={toggleMute}
                className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-slate-700 px-3 text-sm font-semibold text-white hover:bg-slate-600`}
              >{muted ? <MicOff size={17} aria-hidden /> : <Mic size={17} aria-hidden />} {muted ? 'Unmute' : 'Mute'}</button>
              <button
                type="button"
                onClick={() => void handleToggleCamera()}
                className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-slate-700 px-3 text-sm font-semibold text-white hover:bg-slate-600`}
              >{cameraOn ? <VideoOff size={17} aria-hidden /> : <Camera size={17} aria-hidden />} Camera</button>
              <button
                type="button"
                onClick={endCall}
                className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-red-500 px-3 text-sm font-bold text-white hover:bg-red-400`}
              ><PhoneOff size={17} aria-hidden /> End Call</button>
              {(echoDropInState === 'connecting' || echoDropInState === 'connected') && (
                <button
                  type="button"
                  onClick={disconnectEchoDropIn}
                  className={`${CALL_BUTTON} flex items-center justify-center gap-2 rounded-xl bg-rose-600 px-3 text-sm font-bold text-white hover:bg-rose-500`}
                ><PhoneOff size={17} aria-hidden /> End Drop In</button>
              )}
            </div>
          </section>
        </div>

        {roomsOpen && (
          <section data-testid="dropin-rooms" className="rounded-2xl border border-slate-700 bg-slate-900 p-4" aria-label="Drop In rooms">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-sm font-semibold text-slate-200">Drop In on an Echo room</h2>
              <button
                type="button"
                onClick={() => setRoomsOpen(false)}
                aria-label="Close Drop In rooms"
                className={`${TOUCH} rounded-lg bg-slate-700 px-3 text-xs font-semibold text-white`}
              >Close</button>
            </div>
            {fleet.length === 0 ? (
              <p role="status" className="mt-2 text-sm text-slate-400">No Echo rooms are published by Home Hub.</p>
            ) : (
              <ul className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {fleet.map((device) => (
                  <li key={device.node} className={`${TOUCH} flex items-center justify-between gap-3 rounded-xl bg-slate-800 px-3`}>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-white">{device.name}</p>
                      <p className="truncate text-[11px] text-slate-400">{device.dropInState}</p>
                    </div>
                    <button
                      type="button"
                      aria-label={`Drop In on ${device.name}`}
                      onClick={() => void dropInto(device)}
                      className={`${TOUCH} shrink-0 rounded-lg bg-indigo-500 px-3 text-xs font-bold text-white hover:bg-indigo-400`}
                    >Drop In</button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {ambientMode && (
          <section
            data-testid="kiosk-ambient-clock"
            role="dialog"
            aria-modal="true"
            aria-label="Night Clock"
            onClick={wakeDisplay}
            className="fixed inset-0 z-[170] flex cursor-pointer flex-col items-center justify-center bg-slate-950 px-6 text-center text-slate-100"
          >
            <p className="text-xs font-semibold uppercase tracking-[0.35em] text-indigo-300">Jarvis Night Clock</p>
            <div className="mt-4 opacity-70">
              <JarvisHead state="sleeping" level={0} size={120} />
            </div>
            <p data-testid="ambient-clock-time" className="mt-4 text-7xl font-light tabular-nums text-white/90 sm:text-9xl">{time}</p>
            <p data-testid="ambient-clock-date" className="mt-2 text-lg text-slate-400">{date}</p>
            <div className="mt-6 flex flex-wrap justify-center gap-2">
              <span data-testid="ambient-weather-pill" className="inline-flex items-center gap-2 rounded-full border border-slate-700 bg-slate-900/80 px-4 py-2 text-sm font-bold text-slate-200">
                {weatherGlyph(weather.data?.current?.icon, weatherIsDay)}
                <span>{temperature}</span>
              </span>
              <span className={`rounded-full border px-4 py-2 text-sm font-bold ${dnd ? 'border-violet-400/50 bg-violet-950/70 text-violet-200' : 'border-slate-800 bg-slate-900 text-slate-600'}`}>
                DND {dnd ? 'on' : 'off'}
              </span>
              <span className={`rounded-full border px-4 py-2 text-sm font-bold ${hardwareMuted ? 'border-red-400/50 bg-red-950/70 text-red-200' : 'border-slate-800 bg-slate-900 text-slate-600'}`}>
                Mute {hardwareMuted ? 'on' : 'off'}
              </span>
            </div>
            {ambientTimerPills.length > 0 && (
              <ul data-testid="ambient-timers" className="mt-6 flex flex-wrap justify-center gap-3">
                {ambientTimerPills.map((timer) => (
                  <li key={timer.id} className="rounded-2xl border border-indigo-400/25 bg-indigo-950/50 px-5 py-3 text-xl font-semibold tabular-nums text-indigo-100">
                    {timer.name} <span className="text-indigo-300">{formatCountdown(timer.seconds)}</span>
                  </li>
                ))}
              </ul>
            )}
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                wakeDisplay();
              }}
              className={`${TOUCH} mt-8 rounded-xl border border-white/15 bg-white/10 px-6 text-sm font-semibold text-white hover:bg-white/15`}
            >
              Wake display
            </button>
          </section>
        )}

        {ringingAlarm && (
          <section
            data-testid="kiosk-alarm-overlay"
            role="alertdialog"
            aria-modal="true"
            aria-label={`${ringingAlarm.title} finished`}
            className="fixed inset-0 z-[180] flex flex-col items-center justify-center bg-gradient-to-b from-orange-950 via-slate-950 to-slate-950 px-6 text-center text-white"
          >
            <div className="flex items-center gap-6">
              <JarvisHead state="error" level={0} size={140} />
              <span className="flex h-24 w-24 items-center justify-center rounded-full bg-orange-500/20 text-orange-300">
                <BellRing size={48} aria-hidden />
              </span>
            </div>
            <p className="mt-6 text-sm font-bold uppercase tracking-[0.3em] text-orange-300">
              {ringingAlarm.kind === 'alarm' ? 'Alarm ringing' : 'Timer finished'}
            </p>
            <h2 className="mt-3 max-w-3xl text-4xl font-bold sm:text-6xl">{ringingAlarm.title}</h2>
            {ringingAlarm.labels && ringingAlarm.labels.length > 0 && (
              <ul
                data-testid="kiosk-alarm-content"
                aria-label="Alarm experience"
                className="mt-4 flex max-w-3xl flex-wrap items-center justify-center gap-2 text-sm text-indigo-100"
              >
                {ringingAlarm.labels.map((label, index) => (
                  <li key={`${label}-${index}`} className="rounded-full border border-indigo-300/30 bg-indigo-500/15 px-3 py-1">
                    {index + 1}. {label}
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-3 text-sm text-indigo-200/80">
              {ringingAlarm.kind === 'alarm'
                ? 'This alarm keeps ringing until you stop or snooze it.'
                : 'This timer rings until you stop or snooze it.'}
            </p>
            <div className="mt-10 flex flex-wrap items-center justify-center gap-4">
              <button
                type="button"
                data-testid="kiosk-alarm-snooze"
                onClick={() => void snoozeRingingAlarm()}
                className={`${TOUCH} min-w-48 rounded-2xl border border-orange-300/40 bg-orange-950/40 px-8 py-5 text-xl font-bold text-orange-100 hover:bg-orange-900/50`}
              >
                Snooze (+{ringingSnoozeMinutes ?? SNOOZE_DEFAULT_MINUTES} min)
              </button>
              <button
                type="button"
                onClick={() => void dismissRingingAlarm()}
                className={`${TOUCH} min-w-56 rounded-2xl bg-orange-500 px-10 py-5 text-xl font-black text-white shadow-2xl shadow-orange-950 hover:bg-orange-400`}
              >
                Dismiss
              </button>
            </div>
          </section>
        )}

        {showLocalVoiceStage && (
          <div
            data-testid="kiosk-voice-stage"
            role="status"
            aria-live="polite"
            className="fixed bottom-[calc(var(--safe-bottom)+1rem)] left-1/2 z-[145] w-[min(94vw,56rem)] -translate-x-1/2 rounded-3xl border border-indigo-400/40 bg-slate-950 p-4 shadow-2xl shadow-black/60 ring-1 ring-white/5 sm:p-5"
          >
            <div className="flex items-center gap-4 sm:gap-6">
              <div className="relative grid shrink-0 place-items-center">
                {(assistState === 'speaking' || assistState === 'listening') && (
                  <>
                    <span aria-hidden className="absolute h-44 w-44 rounded-full border border-indigo-300/25 motion-safe:animate-ping" />
                    <span aria-hidden className="absolute h-48 w-48 rounded-full border border-indigo-200/15" />
                  </>
                )}
                <JarvisHead state={jarvisFaceState === 'sleeping' ? 'idle' : jarvisFaceState} level={localLevel} size={240} />
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-bold uppercase tracking-[0.24em] text-indigo-300">
                  {assistState === 'listening' ? 'Listening' : assistState === 'thinking' ? 'Thinking' : assistState === 'speaking' ? 'Speaking' : 'Jarvis'}
                </p>
                {(localTranscript || localPartial) && (
                  <p data-testid="kiosk-voice-heard" className="mt-2 text-lg font-semibold text-white sm:text-2xl">
                    {localTranscript || localPartial}
                  </p>
                )}
                {localCaption && (
                  <p data-testid="kiosk-voice-reply-local" className="mt-2 text-base text-indigo-100/90 sm:text-lg">
                    {localCaption}
                  </p>
                )}
                {!localTranscript && !localPartial && !localCaption && (
                  <p className="mt-2 text-base text-slate-300">
                    {assistState === 'listening' ? 'Go ahead, I am listening.' : assistState === 'thinking' ? 'One moment...' : assistState === 'speaking' ? 'Speaking...' : 'Done.'}
                  </p>
                )}
              </div>
              <button
                type="button"
                aria-label="Dismiss voice stage"
                onClick={() => {
                  void JarvisAssist.stop();
                  void JarvisAssist.stopSpeaking();
                  if (assistReactionTimerRef.current !== null) window.clearTimeout(assistReactionTimerRef.current);
                  assistReactionTimerRef.current = null;
                  setAssistReaction(null);
                  assistStateRef.current = 'idle';
                  setAssistState('idle');
                  setLocalPartial('');
                  setLocalTranscript('');
                  localReplyRef.current = '';
                  setLocalReply('');
                  if (!ringingAlarmRef.current && echoDropInStateRef.current !== 'connected' && call?.status !== 'connected') {
                    void KioskHardware.setDucking({ active: false }).catch(() => undefined);
                  }
                  sendSatelliteState();
                }}
                className={`${TOUCH} flex shrink-0 items-center gap-2 rounded-xl bg-white/10 px-3 text-sm font-semibold text-white hover:bg-white/15`}
              >
                <X size={16} aria-hidden /> Dismiss
              </button>
            </div>
          </div>
        )}

        {showVoice && voiceDevice && voiceKey && (
          <div
            data-testid="voice-overlay"
            role="status"
            onClick={() => setDismissedVoice(voiceKey)}
            className={`fixed left-1/2 z-[140] w-[min(94vw,64rem)] -translate-x-1/2 cursor-pointer rounded-2xl border-2 border-white bg-slate-950 p-4 text-white shadow-2xl ${showLocalVoiceStage ? 'bottom-[calc(var(--safe-bottom)+18rem)]' : 'bottom-[calc(var(--safe-bottom)+1rem)]'}`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-xs font-bold uppercase tracking-widest text-emerald-300">Listening | {voiceDevice.name}</p>
                {voiceDevice.lastHeard && (
                  <p data-testid="voice-transcript" className="mt-1 text-lg font-semibold">"{voiceDevice.lastHeard}"</p>
                )}
                {voiceDevice.lastReply && (
                  <p data-testid="voice-reply" className="mt-1 text-base text-amber-200">Jarvis: {voiceDevice.lastReply}</p>
                )}
              </div>
              <button
                type="button"
                aria-label="Dismiss voice transcript"
                onClick={() => setDismissedVoice(voiceKey)}
                className={`${TOUCH} flex shrink-0 items-center gap-2 rounded-xl bg-white px-3 text-sm font-bold text-slate-950`}
              ><X size={16} aria-hidden /> Dismiss</button>
            </div>
          </div>
        )}

        {camerasOpen && <CameraPopup onClose={() => setCamerasOpen(false)} />}

        <RingBandOverlay
          muted={hardwareMuted}
          ringingAlarm={Boolean(ringingAlarm)}
          dropInConnected={dropInConnected}
          dropInRinging={dropInRinging}
          listening={assistState === 'listening'}
          thinking={assistState === 'thinking'}
          speaking={assistState === 'speaking'}
          dnd={dnd}
          levelDbfs={talkerDbfs}
        />
      </div>
    </div>
  );
}
