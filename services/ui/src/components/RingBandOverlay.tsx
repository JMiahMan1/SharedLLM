import type { CSSProperties } from 'react';

export type RingBandState =
  | 'muted'
  | 'ringing_alarm'
  | 'drop_in_connected'
  | 'drop_in_ringing'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'dnd'
  | 'idle';

export interface RingBandOverlayProps {
  /** An explicit state, used when no individual signal props are supplied. */
  state?: RingBandState;
  muted?: boolean;
  ringingAlarm?: boolean;
  dropInConnected?: boolean;
  dropInRinging?: boolean;
  listening?: boolean;
  thinking?: boolean;
  speaking?: boolean;
  dnd?: boolean;
  /** Live microphone level in dBFS. */
  levelDbfs?: number;
  className?: string;
}

/** The narrowest visible listening bar, as a fraction of the display width. */
export const TALKER_MIN_WIDTH = 0.05;

/**
 * Scale a dBFS level over the same -50..-20 dBFS window used by hassmic.
 * Values outside the window are clamped, so a hot mic cannot overflow.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function talkerLevelWidth(levelDbfs: number): number {
  const db = Number.isFinite(levelDbfs) ? levelDbfs : -50;
  const normalized = Math.max(0, Math.min(1, (db + 50) / 30));
  return TALKER_MIN_WIDTH + normalized * (1 - TALKER_MIN_WIDTH);
}

/** Resolve the visible state using hassmic's strict priority order. */
// eslint-disable-next-line react-refresh/only-export-components
export function resolveRingBandState(props: RingBandOverlayProps): RingBandState {
  if (props.muted) return 'muted';
  if (props.ringingAlarm) return 'ringing_alarm';
  if (props.dropInConnected) return 'drop_in_connected';
  if (props.dropInRinging) return 'drop_in_ringing';
  if (props.listening) return 'listening';
  if (props.thinking) return 'thinking';
  if (props.speaking) return 'speaking';
  if (props.dnd) return 'dnd';
  return props.state ?? 'idle';
}

const RING_BAND_CSS = `
.ring-band-overlay {
  position: fixed;
  inset: auto 0 0;
  z-index: 200;
  height: 10px;
  width: 100%;
  overflow: hidden;
  pointer-events: none;
  contain: strict;
  opacity: 1;
  transition: opacity 160ms ease;
}
.ring-band-overlay[data-ring-state="idle"] { opacity: 0; }
.ring-band-overlay__fill {
  position: absolute;
  inset: 0 auto 0 0;
  width: 100%;
  height: 100%;
  transform: translateZ(0);
  will-change: opacity, transform;
}
.ring-band-overlay[data-ring-state="muted"] .ring-band-overlay__fill {
  background: #ff0000;
  box-shadow: 0 0 12px 3px rgba(255, 0, 0, 0.9);
}
.ring-band-overlay[data-ring-state="ringing_alarm"] .ring-band-overlay__fill {
  background: #ff5500;
  box-shadow: 0 0 14px 4px rgba(255, 85, 0, 0.9);
  animation: ring-band-alarm-pulse 900ms ease-in-out infinite;
}
.ring-band-overlay[data-ring-state="drop_in_connected"] .ring-band-overlay__fill {
  background: #00ff18;
  box-shadow: 0 0 12px 3px rgba(0, 255, 24, 0.82);
}
.ring-band-overlay[data-ring-state="drop_in_ringing"] .ring-band-overlay__fill {
  background: linear-gradient(90deg, #00ff66, #00ffff, #00ff66);
  background-size: 200% 100%;
  box-shadow: 0 0 14px 4px rgba(0, 255, 160, 0.9);
  animation: ring-band-drop-pulse 720ms ease-in-out infinite;
}
.ring-band-overlay[data-ring-state="listening"] .ring-band-overlay__fill {
  background: linear-gradient(90deg, #0000ff, #00ffff);
  box-shadow: 0 0 12px 3px rgba(0, 255, 255, 0.78);
}
.ring-band-overlay[data-ring-state="thinking"] .ring-band-overlay__fill {
  overflow: hidden;
  background: linear-gradient(90deg, transparent 0%, #00ffff 48%, #0000ff 70%, transparent 100%);
  background-size: 45% 100%;
  background-repeat: no-repeat;
  box-shadow: 0 0 12px 3px rgba(0, 220, 255, 0.72);
  animation: ring-band-comet 1.35s linear infinite;
}
.ring-band-overlay[data-ring-state="speaking"] .ring-band-overlay__fill {
  background: linear-gradient(90deg, #0000ff, #00ffff, #0000ff);
  background-size: 200% 100%;
  box-shadow: 0 0 13px 3px rgba(0, 170, 255, 0.82);
  animation: ring-band-breathe 1.45s ease-in-out infinite;
}
.ring-band-overlay[data-ring-state="dnd"] .ring-band-overlay__fill {
  background: #6000c0;
  box-shadow: 0 0 8px 2px rgba(96, 0, 192, 0.62);
}
@keyframes ring-band-alarm-pulse {
  0%, 100% { opacity: 0.42; transform: scaleY(0.72); }
  50% { opacity: 1; transform: scaleY(1); }
}
@keyframes ring-band-drop-pulse {
  0%, 100% { opacity: 0.5; background-position: 0% 0; }
  50% { opacity: 1; background-position: 100% 0; }
}
@keyframes ring-band-comet {
  from { background-position: -50% 0; }
  to { background-position: 150% 0; }
}
@keyframes ring-band-breathe {
  0%, 100% { opacity: 0.5; background-position: 0% 0; }
  50% { opacity: 1; background-position: 100% 0; }
}
@media (prefers-reduced-motion: reduce) {
  .ring-band-overlay__fill { animation: none !important; }
}
`;

const STATE_LABELS: Record<RingBandState, string> = {
  muted: 'Microphone muted',
  ringing_alarm: 'Alarm ringing',
  drop_in_connected: 'Drop In connected',
  drop_in_ringing: 'Drop In ringing',
  listening: 'Jarvis listening',
  thinking: 'Jarvis thinking',
  speaking: 'Jarvis speaking',
  dnd: 'Do Not Disturb',
  idle: 'Kiosk idle',
};

/**
 * The always-visible smart-display status band.
 *
 * This component only renders state; every animation is CSS so the band stays
 * smooth on an Echo Show without waking JavaScript once per frame.
 */
export default function RingBandOverlay({
  state,
  muted = false,
  ringingAlarm = false,
  dropInConnected = false,
  dropInRinging = false,
  listening = false,
  thinking = false,
  speaking = false,
  dnd = false,
  levelDbfs = -50,
  className = '',
}: RingBandOverlayProps) {
  const effectiveState = resolveRingBandState({
    state,
    muted,
    ringingAlarm,
    dropInConnected,
    dropInRinging,
    listening,
    thinking,
    speaking,
    dnd,
  });
  const width = talkerLevelWidth(levelDbfs);
  const fillStyle: CSSProperties = {
    width: effectiveState === 'listening' ? `${(width * 100).toFixed(2)}%` : '100%',
  };

  return (
    <>
      <style>{RING_BAND_CSS}</style>
      <div
        role="status"
        aria-live="polite"
        aria-label={STATE_LABELS[effectiveState]}
        aria-hidden={effectiveState === 'idle'}
        data-ring-state={effectiveState}
        data-talker-dbfs={Number.isFinite(levelDbfs) ? levelDbfs : -50}
        data-talker-width={effectiveState === 'listening' ? width.toFixed(4) : undefined}
        className={`ring-band-overlay ${className}`.trim()}
      >
        <div className="ring-band-overlay__fill" style={fillStyle} />
      </div>
    </>
  );
}
