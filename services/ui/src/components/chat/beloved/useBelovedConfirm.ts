import { useEffect, useRef, useState } from 'react';

export type BelovedConfirmTone = 'love' | 'quiet';

export interface BelovedConfirm {
  /** A short sentence, said once: the same words do not stack. */
  text: string;
  tone?: BelovedConfirmTone;
  /** How long it stays (ms); a heartbeat for good news, longer for problems. */
  duration?: number;
}

/**
 * Beloved's one confirmation hook. The app's corner toast stack covered the call
 * and settings buttons, and repeated sends piled up; here exactly one line is
 * shown at a time, just above the bottom bar, over nothing a person taps, and
 * the same words replace themselves instead of collecting.
 */
export function useBelovedConfirm() {
  const [confirm, setConfirm] = useState<BelovedConfirm | null>(null);
  const timer = useRef<number | null>(null);
  const last = useRef<{ text: string; at: number } | null>(null);
  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);
  const show = (next: BelovedConfirm) => {
    const now = Date.now();
    // The same words inside a second are the same confirmation, not another one.
    if (last.current && last.current.text === next.text && now - last.current.at < 1000) return;
    last.current = { text: next.text, at: now };
    if (timer.current !== null) window.clearTimeout(timer.current);
    setConfirm(next);
    timer.current = window.setTimeout(() => setConfirm(null), next.duration ?? 2400);
  };
  return { confirm, show };
}