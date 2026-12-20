/**
 * Which alarms are ringing right now, shared by every surface of the app.
 *
 * The Alarms page, the dashboard widget and the Family page's Announcements tab
 * all watch the same timer list. Without one shared state, the same expired
 * alarm would ring on every mounted surface and stopping it on one would leave
 * the others still ringing. This store is the single source of truth for "what
 * is ringing": the first surface to spot an expired alarm starts the audible
 * loop (lib/chime's singleton), later surfaces only share the banner, and
 * stopping an alarm on any surface silences it everywhere.
 *
 * The kiosk has its own hardware ring path (plugins/kioskHardware's
 * startAlarmRing/stopAlarmRing) and the Android app rings from push notices;
 * neither goes through here. The local-device scheduling job (a separate
 * Curator job) will report rings from the OS scheduler the same way: through
 * startRinging/stopRinging so the app never double-rings.
 */
export interface RingingAlarm {
  id: string;
  title: string;
  type: string;
  sound?: string | null;
  emoji?: string | null;
  scope?: string;
  /** Whose device it is ringing for, when someone set it for another member. */
  targetUser?: string | null;
  startedAt: number;
}

type Listener = () => void;

const ringers = new Map<string, RingingAlarm>();
const listeners = new Set<Listener>();

/** Cached so useSyncExternalStore sees a stable snapshot between changes. */
let snapshot: RingingAlarm[] = [];

const emit = () => {
  snapshot = Array.from(ringers.values());
  for (const fn of listeners) fn();
};

/**
 * lib/chime is imported lazily and checked per call: the dashboard widget's
 * tests mock it with only playChime/unlockChime, and a surface without the
 * looping-alarm functions must still share the ring *state* without crashing.
 */
const chimeLoop = async (): Promise<{
  startLoopingAlarm?: (sound?: string, emoji?: string, title?: string) => void;
  stopLoopingAlarm?: (id?: string) => void;
}> => {
  try {
    const mod = await import('./chime');
    return {
      startLoopingAlarm: typeof mod.startLoopingAlarm === 'function' ? mod.startLoopingAlarm : undefined,
      stopLoopingAlarm: typeof mod.stopLoopingAlarm === 'function' ? mod.stopLoopingAlarm : undefined,
    };
  } catch {
    return {};
  }
};

const stopNativeOnly = async (id?: string): Promise<void> => {
  try {
    const { default: ChatNotify } = await import('../plugins/chatNotify');
    if (typeof ChatNotify?.stopAlarm === 'function') {
      await ChatNotify.stopAlarm(id ? { id } : undefined).catch(() => {});
    }
  } catch {
    // Native bridge unavailable (browser); web loop state handled by callers.
  }
};

export const subscribeRingingAlarms = (fn: Listener): (() => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

export const listRingingAlarms = (): RingingAlarm[] => snapshot;

export const isRinging = (id: string): boolean => ringers.has(id);

/**
 * Mark an alarm as ringing. The first surface to report an alarm starts the
 * audible loop; reporting one that already rings only keeps the banner in sync.
 */
export const startRinging = (alarm: Omit<RingingAlarm, 'startedAt'>): void => {
  const already = ringers.has(alarm.id);
  ringers.set(alarm.id, { ...alarm, startedAt: Date.now() });
  emit();
  if (!already) {
    void chimeLoop().then((chime) => chime.startLoopingAlarm?.(alarm.sound ?? undefined, alarm.emoji ?? undefined, alarm.title));
  }
};

/** Stop one alarm everywhere; the loop goes quiet when nothing rings any more. */
export const stopRinging = (id: string): void => {
  const wasTracked = ringers.delete(id);
  if (wasTracked) {
    emit();
  }
  if (ringers.size === 0) {
    // No tracked JS ringers remain: stop web loop and native alarm. This also
    // covers native-started alarms that were never registered in the JS map.
    void chimeLoop().then((chime) => chime.stopLoopingAlarm?.(id));
  } else {
    // Other JS ringers remain: keep the shared web loop, but still stop the
    // native alarm for this specific id (it may be ringing natively).
    void stopNativeOnly(id);
  }
};

/** Stop everything (e.g. leaving a page, or a global "stop all" command). */
export const stopAllRinging = (): void => {
  const hadRingers = ringers.size > 0;
  ringers.clear();
  if (hadRingers) emit();
  // Always stop native/web loop even when JS map was empty (native-started ring).
  void chimeLoop().then((chime) => chime.stopLoopingAlarm?.());
};
