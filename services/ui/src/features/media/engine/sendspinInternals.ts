/**
 * The only place that reaches into @sendspin/sendspin-js private fields.
 *
 * sendspin-js (pinned at 3.2.0) offers no public way to get the WebSocket it
 * adopted or to resume its Web Audio context from a user gesture, and the web
 * player needs both. Every such access lives here, so a library upgrade that
 * renames them breaks one file and one test (`sendspinInternals.test.ts`
 * checks the shape against the real library), not the player.
 */

interface SendspinScheduler {
  resumeAudioContext?: () => Promise<void>;
  audioContext?: AudioContext | null;
  gainNode?: GainNode | null;
  streamDestination?: MediaStreamAudioDestinationNode | null;
  scheduledSources?: Array<{ stop?: () => void }>;
  nextPlaybackTime?: number;
  nextScheduleTime?: number;
  lastScheduledServerTime?: number;
  scheduleTimeout?: number | null;
  refillTimeout?: number | null;
  initAudioContext?: () => void;
  processAudioQueue?: () => void;
}

interface SendspinPrivate {
  core?: { wsManager?: { ws?: WebSocket | null } };
  scheduler?: SendspinScheduler;
}

const priv = (player: unknown): SendspinPrivate => (player ?? {}) as SendspinPrivate;

/** The socket sendspin-js is actually using (it may replace the one it was given). */
export function sendspinSocket(player: unknown): WebSocket | null {
  return priv(player).core?.wsManager?.ws ?? null;
}

/** Resume Sendspin's AudioContext; call from inside a user gesture. */
export function resumeSendspinAudio(player: unknown): void {
  const sched = priv(player).scheduler;
  if (!sched) return;
  if (sched.resumeAudioContext) void sched.resumeAudioContext().catch(() => {});
  else if (sched.audioContext?.state === 'suspended') void sched.audioContext.resume().catch(() => {});
}

/**
 * Sendspin's AudioContext details, for the phone player's diagnostics. Null
 * until the first stream started (the context is created on demand).
 */
export function sendspinAudioContextInfo(player: unknown): {
  state: string;
  sampleRate: number | null;
  baseLatency: number | null;
  outputLatency: number | null;
} | null {
  const ctx = priv(player).scheduler?.audioContext;
  if (!ctx) return null;
  try {
    return {
      state: ctx.state,
      sampleRate: typeof ctx.sampleRate === 'number' ? ctx.sampleRate : null,
      baseLatency: typeof ctx.baseLatency === 'number' ? ctx.baseLatency : null,
      outputLatency: typeof ctx.outputLatency === 'number' ? ctx.outputLatency : null,
    };
  } catch {
    return null;
  }
}

/**
 * Close Sendspin's AudioContext and build a fresh one, which is the only thing
 * that reliably follows a changed Android route: Chromium keeps rendering into
 * the sink the context was created for, so merely resuming after a Bluetooth
 * speaker slept gives silence or the phone speaker. The scheduler's own
 * `initAudioContext` rebuilds the gain node and re-attaches the media element's
 * stream, and queued chunks are scheduled into the new context.
 *
 * Returns false when the player has no context yet or the library shape is not
 * one this file knows; callers then simply resume as before.
 */
export function rebuildSendspinAudioContext(player: unknown): boolean {
  const sched = priv(player).scheduler;
  const old = sched?.audioContext;
  if (!sched || !old || typeof sched.initAudioContext !== 'function') return false;
  try {
    for (const source of sched.scheduledSources ?? []) {
      try { source.stop?.(); } catch { /* already stopped */ }
    }
    sched.scheduledSources = [];
    if (typeof window !== 'undefined') {
      if (sched.scheduleTimeout != null) window.clearTimeout(sched.scheduleTimeout);
      if (sched.refillTimeout != null) window.clearTimeout(sched.refillTimeout);
    }
    sched.scheduleTimeout = null;
    sched.refillTimeout = null;
    // Null it first: a late callback must see "no context", not a closed one.
    sched.audioContext = null;
    sched.gainNode = null;
    sched.streamDestination = null;
    sched.nextPlaybackTime = 0;
    sched.nextScheduleTime = 0;
    sched.lastScheduledServerTime = 0;
    try { void old.close().catch(() => {}); } catch { /* already closed */ }
    sched.initAudioContext();
    if (!sched.audioContext) return false;
    try { sched.processAudioQueue?.(); } catch { /* nothing queued yet */ }
    void sched.resumeAudioContext?.().catch(() => {});
    return true;
  } catch {
    return false;
  }
}

/** The private fields this file relies on that a player instance lacks. */
export function missingSendspinInternals(player: unknown): string[] {
  const p = priv(player);
  const missing: string[] = [];
  if (!p.core || typeof p.core !== 'object') missing.push('core');
  else if (!p.core.wsManager || typeof p.core.wsManager !== 'object') missing.push('core.wsManager');
  else if (!('ws' in p.core.wsManager)) missing.push('core.wsManager.ws');
  if (!p.scheduler || typeof p.scheduler !== 'object') missing.push('scheduler');
  else if (typeof p.scheduler.resumeAudioContext !== 'function') missing.push('scheduler.resumeAudioContext');
  return missing;
}
