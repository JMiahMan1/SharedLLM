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
  /** The occurrence (expires_at ISO-8601 UTC) this ring was scheduled for. */
  occurrence?: string | null;
  startedAt: number;
}

type Listener = () => void;

/** Key is "timer_id:occurrence" so a recurring alarm's next ring is tracked separately. */
const ringers = new Map<string, RingingAlarm>();
const listeners = new Set<Listener>();

function ringKey(id: string, occurrence?: string | null): string {
  // By moment, not by text: the server writes +00:00 where the page writes Z.
  return occurrence ? `${id}:${Date.parse(occurrence) || occurrence}` : id;
}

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
  startLoopingAlarm?: (sound?: string, emoji?: string, title?: string, options?: { id?: string; occurrence?: string | null }) => void;
  stopLoopingAlarm?: (id?: string, occurrence?: string | null) => void;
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

const stopNativeOnly = async (id?: string, occurrence?: string | null): Promise<void> => {
  try {
    const { default: ChatNotify } = await import('../plugins/chatNotify');
    if (typeof ChatNotify?.stopAlarm === 'function') {
      // Pass occurrence if available for native alarm stopping
      await ChatNotify.stopAlarm(id ? { id, occurrence } : undefined).catch(() => {});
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

/** Check if any ring of this timer id is ringing (with optional occurrence filter). */
export const isRinging = (id: string, occurrence?: string | null): boolean => {
  if (occurrence) {
    return ringers.has(ringKey(id, occurrence));
  }
  // Without occurrence, match every ring of that id
  for (const key of ringers.keys()) {
    if (key.startsWith(`${id}:`) || key === id) {
      return true;
    }
  }
  return false;
};

/**
 * Mark an alarm as ringing. The first surface to report an alarm starts the
 * audible loop; reporting one that already rings only keeps the banner in sync.
 */
export const startRinging = (reported: Omit<RingingAlarm, 'startedAt'>): void => {
  // A repeating alarm's list entry may already name its next moment; that one is not ringing.
  const ahead = Date.parse(reported.occurrence ?? '') > Date.now() + 5000;
  const alarm = ahead ? { ...reported, occurrence: undefined } : reported;
  const key = ringKey(alarm.id, alarm.occurrence);
  const already = ringers.has(key);
  ringers.set(key, { ...alarm, startedAt: Date.now() });
  emit();
  if (!already) {
    void chimeLoop().then((chime) => chime.startLoopingAlarm?.(alarm.sound ?? undefined, alarm.emoji ?? undefined, alarm.title, {
      id: alarm.id,
      occurrence: alarm.occurrence,
    }));
  }
};

/** Stop one alarm everywhere; the loop goes quiet when nothing rings any more. */
export const stopRinging = (id: string, occurrence?: string | null): void => {
  if (occurrence) {
    // Stop specific occurrence
    // A ring this page started without knowing its occurrence has the plain id as its key.
    const tracked = ringers.delete(ringKey(id, occurrence));
    if (ringers.delete(id) || tracked) {
      emit();
    }
  } else {
    // Stop all occurrences of this timer id
    let anyDeleted = false;
    for (const key of ringers.keys()) {
      if (key.startsWith(`${id}:`) || key === id) {
        ringers.delete(key);
        anyDeleted = true;
      }
    }
    if (anyDeleted) {
      emit();
    }
  }
  // Always stop the native alarm for this specific id/occurrence
  void stopNativeOnly(id, occurrence);
  if (ringers.size === 0) {
    // No tracked JS ringers remain: stop web loop and native alarm for this timer.
    // This also covers native-started alarms that were never registered in the JS map.
    void chimeLoop().then((chime) => chime.stopLoopingAlarm?.(id, occurrence));
  }
  // If other JS ringers remain, the shared web loop continues (handled by stopNativeOnly above)
};

/** Handle timer_ring_ended signal from the server - stop the specific occurrence. */
export const handleRingEnded = (timerId: string, occurrence: string): void => {
  stopRinging(timerId, occurrence);
};

/** Stop everything (e.g. leaving a page, or a global "stop all" command). */
export const stopAllRinging = (): void => {
  const hadRingers = ringers.size > 0;
  ringers.clear();
  if (hadRingers) emit();
  // Always stop native/web loop even when JS map was empty (native-started ring).
  void chimeLoop().then((chime) => chime.stopLoopingAlarm?.());
};
