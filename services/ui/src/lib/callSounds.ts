/**
 * Call and drop-in sounds, synthesized with Web Audio so no asset has to load
 * before an incoming call can alert. The ring and drop-in warning are
 * deliberately loud, patterned, and different from each other: a ring is a
 * repeating two-tone pulse, while a drop-in gets two ascending warning bursts
 * before the microphone opens.
 */

/** How long the pre-drop-in alert sounds before the call opens the mic. */
export const DROP_IN_PREROLL_MS = 1200;

type AudioContextCtor = typeof AudioContext;

function vibrate(pattern: number | number[]): void {
  try {
    navigator.vibrate?.(pattern);
  } catch {
    // Vibration is unavailable on desktop and some browsers.
  }
}

function openAudio(): AudioContext | null {
  if (typeof window === 'undefined') return null;
  try {
    const Ctor = (window.AudioContext
      || (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext) as AudioContextCtor | undefined;
    if (!Ctor) return null;
    const context = new Ctor();
    void context.resume?.().catch(() => {});
    return context;
  } catch {
    return null;
  }
}

function playTone(
  context: AudioContext,
  frequency: number,
  offset: number,
  duration: number,
  gainPeak: number,
  type: OscillatorType = 'sine',
): void {
  const now = context.currentTime + offset;
  const oscillator = context.createOscillator();
  const gain = context.createGain();
  oscillator.type = type;
  oscillator.frequency.value = frequency;
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(gainPeak, now + 0.025);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
  oscillator.connect(gain);
  gain.connect(context.destination);
  oscillator.start(now);
  oscillator.stop(now + duration + 0.02);
}

function closeLater(context: AudioContext, delayMs: number): void {
  window.setTimeout(() => {
    try {
      void context.close?.().catch(() => {});
    } catch {
      // Already closed.
    }
  }, delayMs);
}

/** A loud, urgent two-tone ring with a long vibration: clearly a call, not a notification chime. */
export function playCallRing(): void {
  vibrate([400, 180, 400, 180, 650]);
  const context = openAudio();
  if (!context) return;
  try {
    const pattern: Array<[number, number, number]> = [
      [988, 0, 0.18],
      [1318.51, 0.22, 0.18],
      [988, 0.48, 0.18],
      [1318.51, 0.70, 0.18],
      [988, 0.96, 0.18],
      [1318.51, 1.18, 0.26],
    ];
    for (const [frequency, offset, duration] of pattern) {
      playTone(context, frequency, offset, duration, 0.32, 'triangle');
    }
    closeLater(context, 1700);
  } catch {
    // Vibration still alerts on mobile even when audio is unavailable.
  }
}

/** A distinct two-burst warning before an auto drop-in opens the microphone. */
export function playDropInAlert(): void {
  vibrate([0, 320, 120, 320, 120, 520]);
  const context = openAudio();
  if (!context) return;
  try {
    const pattern: Array<[number, number, number]> = [
      [659.25, 0, 0.22],
      [987.77, 0.24, 0.22],
      [1318.51, 0.48, 0.30],
      [659.25, 0.86, 0.22],
      [987.77, 1.10, 0.22],
      [1318.51, 1.34, 0.40],
    ];
    for (const [frequency, offset, duration] of pattern) {
      playTone(context, frequency, offset, duration, 0.34, 'triangle');
    }
    closeLater(context, 2000);
  } catch {
    // Vibration still warns on mobile even when audio is unavailable.
  }
}

/** A single soft chime for a call banner that is already in progress. */
export function playCallBanner(): void {
  vibrate([100, 60, 100]);
  const context = openAudio();
  if (!context) return;
  try {
    const notes = [880, 1174.66, 880];
    notes.forEach((frequency, index) => {
      playTone(context, frequency, index * 0.18, 0.16, 0.16, 'sine');
    });
    closeLater(context, 1200);
  } catch {
    // Sound is a nicety; the banner still works without it.
  }
}
