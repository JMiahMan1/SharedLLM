// One gentle card at the top of a gallery: the pictures from this day in
// earlier years. It takes plain entries, a way to show one picture (decryption
// stays with the caller), and callbacks; it stores nothing itself.
import type { ReactNode } from 'react';
import { Sparkles, X } from 'lucide-react';
import { onThisDayLine, type OnThisDayEntry } from './onThisDay';

export default function OnThisDayCard<P extends { id: string }>({
  entries,
  thumb,
  onOpen,
  onDismiss,
  heading = 'On this day',
}: {
  entries: Array<OnThisDayEntry<P>>;
  /** How one memory is shown; when left out the card is words only. */
  thumb?: (picture: P) => ReactNode;
  /** Opened: the first memory of the day. */
  onOpen: (picture: P) => void;
  /** Put away for the rest of today. */
  onDismiss: () => void;
  heading?: string;
}) {
  if (!entries.length) return null;
  const shown = entries.slice(0, 3);
  return (
    <div className="flex items-center gap-1 rounded-2xl border border-white/10 bg-slate-900/70 p-2 pr-1" data-testid="gallery-on-this-day">
      <button
        type="button"
        onClick={() => onOpen(entries[0].picture)}
        aria-label="Open the pictures from this day in earlier years"
        data-testid="gallery-on-this-day-open"
        className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-xl px-1 text-left hover:bg-white/5"
      >
        {thumb && (
          <span className="flex shrink-0 -space-x-2">
            {shown.map((entry) => (
              <span key={entry.picture.id} className="h-12 w-12 [&:nth-child(n+3)]:hidden sm:[&:nth-child(n+3)]:block overflow-hidden rounded-xl border border-white/10 bg-white/5 [&>*]:h-full [&>*]:w-full [&>*]:object-cover">
                {thumb(entry.picture)}
              </span>
            ))}
          </span>
        )}
        <Sparkles size={18} className="shrink-0 text-rose-300" aria-hidden />
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-white">{heading}</span>
          <span className="block text-xs text-slate-300" data-testid="gallery-on-this-day-line">
            {onThisDayLine(entries)}
          </span>
        </span>
      </button>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Put this away for today"
        data-testid="gallery-on-this-day-dismiss"
        className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-300 hover:bg-white/10"
      >
        <X size={18} />
      </button>
    </div>
  );
}