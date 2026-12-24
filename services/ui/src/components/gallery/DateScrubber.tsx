/* DateScrubber - jump to month and year in a long gallery.
 * Sits above the grid with month/year buttons and tile-size controls.
 * Accessible: aria-label, 44px touch targets, keyboard focus.
 * Reduced-motion safe: no auto-animating transitions.
 */

import { ChevronLeft, ChevronRight, Minus, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';

/** Tile size options in pixels. */
const TILE_SIZES = [116, 160, 200] as const;

/** Initial tile size index (middle = 160px). */
const INITIAL_TILE_SIZE_INDEX = 1;

const DECREASE_TILE_SIZE_LABEL = 'Make pictures smaller';
const INCREASE_TILE_SIZE_LABEL = 'Make pictures larger';
const PREV_MONTH_LABEL = 'Go to previous month';
const NEXT_MONTH_LABEL = 'Go to next month';

interface DateScrubberProps {
  /** Current month index (0 = January, 11 = December). */
  month: number;
  /** Current year. */
  year: number;
  /** Called when month changes. */
  onMonthChange: (month: number, year: number) => void;
  /** Called when tile size changes. */
  onTileSizeChange: (size: number) => void;
  /** Called when reduced-motion preference changes. */
  onReducedMotionChange?: (reduced: boolean) => void;
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/**
 * DateScrubber - a compact bar that lets the person jump by month and change
 * how large the picture tiles are.
 */
export default function DateScrubber({
  month,
  year,
  onMonthChange,
  onTileSizeChange,
  onReducedMotionChange,
}: DateScrubberProps) {
  const [tileSizeIndex, setTileSizeIndex] = useState(INITIAL_TILE_SIZE_INDEX);
  const tileSize = TILE_SIZES[tileSizeIndex];
  const decreaseDisabled = tileSizeIndex === 0;
  const increaseDisabled = tileSizeIndex >= TILE_SIZES.length - 1;
  const [reduced, setReduced] = useState<boolean>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false,
  );

  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = () => setReduced(query.matches);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    if (onReducedMotionChange) {
      onReducedMotionChange(reduced);
    }
  }, [onReducedMotionChange, reduced]);

  const changeTileSize = (nextIndex: number) => {
    const safe = Math.max(0, Math.min(TILE_SIZES.length - 1, nextIndex));
    setTileSizeIndex(safe);
    onTileSizeChange(TILE_SIZES[safe]);
  };

  const prevMonth = () => onMonthChange(month === 0 ? 11 : month - 1, month === 0 ? year - 1 : year);
  const nextMonth = () => onMonthChange(month === 11 ? 0 : month + 1, month === 11 ? year + 1 : year);

  return (
    <div
      className="mb-3 flex flex-wrap items-center gap-2 rounded-2xl border border-white/10 bg-white/5 px-2 py-2 sm:px-3"
      aria-label="Date navigation and tile size controls"
      data-testid="gallery-date-scrubber"
    >
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={prevMonth}
          aria-label={PREV_MONTH_LABEL}
          data-testid="gallery-date-prev-month"
          className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/5 text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
        >
          <ChevronLeft size={18} aria-hidden />
        </button>
        <p className="min-w-[9rem] text-center text-sm font-semibold text-slate-100" aria-live="polite">
          {MONTHS[month]} <span className="text-slate-400">{year}</span>
        </p>
        <button
          type="button"
          onClick={nextMonth}
          aria-label={NEXT_MONTH_LABEL}
          data-testid="gallery-date-next-month"
          className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/5 text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
        >
          <ChevronRight size={18} aria-hidden />
        </button>
      </div>

      <div className="ml-auto flex items-center gap-1" aria-label="Picture size">
        <span className="mr-1 text-xs text-slate-400">Picture size</span>
        <button
          type="button"
          onClick={() => changeTileSize(tileSizeIndex - 1)}
          aria-label={DECREASE_TILE_SIZE_LABEL}
          data-testid="gallery-tile-size-smaller"
          className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/5 text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300 disabled:opacity-40"
          disabled={decreaseDisabled}
        >
          <Minus size={16} aria-hidden />
        </button>
        <span className="w-12 text-center text-xs font-semibold tabular-nums text-slate-200" data-testid="gallery-tile-size-label">
          {tileSize}
        </span>
        <button
          type="button"
          onClick={() => changeTileSize(tileSizeIndex + 1)}
          aria-label={INCREASE_TILE_SIZE_LABEL}
          data-testid="gallery-tile-size-larger"
          className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/5 text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300 disabled:opacity-40"
          disabled={increaseDisabled}
        >
          <Plus size={16} aria-hidden />
        </button>
      </div>

      {onReducedMotionChange && reduced && (
        <p className="w-full text-xs text-slate-400">Reduced motion is on, so pictures fade instead of sliding.</p>
      )}
    </div>
  );
}
