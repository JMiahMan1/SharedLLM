/**
 * Whether one of this app's own calls or drop-ins is live right now.
 *
 * WebRTC sets Android to MODE_IN_COMMUNICATION while it holds the microphone.
 * That mode must never be reset underneath a real call, so the phone player
 * asks here before repairing a communication mode left behind by a finished
 * one. Counted, because a family call and a drop-in can be open together.
 */
let active = 0;

export function callStarted(): void {
  active += 1;
}

export function callEnded(): void {
  active = Math.max(0, active - 1);
}

export function phoneCallActive(): boolean {
  return active > 0;
}

/** Tests only: forget every tracked call. */
export function resetCallSessionForTests(): void {
  active = 0;
}
