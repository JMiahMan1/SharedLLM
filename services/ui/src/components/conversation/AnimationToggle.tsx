import { Pause, Play } from 'lucide-react';

/** Keeps a press on the control from also opening the picture, the message's sheet or a long press. */
const keep = (event: { stopPropagation: () => void }) => event.stopPropagation();

/**
 * The pause and play control over an animated picture: a 44px target, a
 * labelled toggle (aria-pressed is "paused"), and a "GIF" tag while paused so
 * a still picture still says it moves.
 */
export default function AnimationToggle({
  paused,
  onToggle,
  className = 'absolute left-1.5 top-1.5',
  testId = 'animation-toggle',
}: {
  paused: boolean;
  onToggle: () => void;
  className?: string;
  testId?: string;
}) {
  return (
    <button
      type="button"
      aria-label="Pause animation"
      aria-pressed={paused}
      title={paused ? 'Play' : 'Pause'}
      data-testid={testId}
      onClick={(event) => {
        event.stopPropagation();
        event.preventDefault();
        onToggle();
      }}
      onKeyDown={keep}
      onPointerDown={keep}
      onTouchStart={keep}
      onContextMenu={keep}
      className={`${className} z-10 flex min-h-11 min-w-11 items-center justify-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-white/90`}
    >
      <span
        className={`flex h-8 items-center justify-center gap-1 rounded-full bg-black/60 text-white shadow-lg ring-1 ring-white/30 backdrop-blur-sm transition-colors hover:bg-black/75 ${
          paused ? 'px-2.5' : 'w-8'
        }`}
      >
        {paused ? (
          <>
            <Play size={13} fill="currentColor" aria-hidden />
            <span className="text-xs font-bold tracking-wide" aria-hidden>
              GIF
            </span>
          </>
        ) : (
          <Pause size={13} fill="currentColor" aria-hidden />
        )}
      </span>
    </button>
  );
}
