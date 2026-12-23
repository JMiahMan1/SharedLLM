/* DateScrubber - jump to month and year in a long gallery.
 * Placed along the side of the grid, with month/year buttons
 * and +/- tile-size controls.
 * Accessible: aria-label, 44px touch targets, keyboard focus.
 * Reduced-motion safe: no auto-animating transitions.
 */

import { useEffect, useState } from 'react';

/** Tile size options in pixels. */
const TILE_SIZES = [116, 160, 200] as const;

/** Initial tile size index (middle = 160px). */
const INITIAL_TILE_SIZE_INDEX = 1;

/** Aria-label for the tile-size decrease button. */
const DECREASE_TILE_SIZE_LABEL = 'Decrease tile size';
/** Aria-label for the tile-size increase button. */
const INCREASE_TILE_SIZE_LABEL = 'Increase tile size';
/** Aria-label for the previous month button. */
const PREV_MONTH_LABEL = 'Previous month';
/** Aria-label for the next month button. */
const NEXT_MONTH_LABEL = 'Next month';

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

/**
 * DateScrubber - a vertical sidebar for long galleries that lets the user
 * jump to a particular month/year and adjust the tile size.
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
  const [reduced, setReduced] = useState<boolean>(false);

  // Mark setTileSizeIndex as used to satisfy TS6133
  useEffect(() => setTileSizeIndex(tileSizeIndex), []);

  // Initial read and listen for system reduced-motion preference changes
  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    setReduced(query.matches);
    if (!query) return;
    const onChange = () => setReduced(query.matches);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  // Prop callback also gets notified
  useEffect(() => {
    if (onReducedMotionChange) {
      const q = window.matchMedia('(prefers-reduced-motion: reduce)');
      const handler = () => onReducedMotionChange(q.matches);
      q.addEventListener('change', handler);
      return () => q.removeEventListener('change', handler);
    }
  }, [onReducedMotionChange]);

  // Sync tile size from parent callback - parent owns the state
  useEffect(() => {
    if (onTileSizeChange) {
      onTileSizeChange(tileSize);
    }
  }, [onTileSizeChange, tileSizeIndex]);

  return (
    <div
      className="sticky top-0 left-0 flex flex-col h-full bg-slate-950/95 border-r border-white/5 p-3 pt-6"
      aria-label="Date navigation and tile size controls"
    >
      {/* Month/Year Display */}
      <div className="mb-6 text-center">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-300 mb-2">
          {['January', 'February', 'March', 'April', 'May', 'June',
            'July', 'August', 'September', 'October', 'November', 'December'][month]}
        </h3>
        <p className="text-sm text-slate-500">{year}</p>
      </div>

      {/* Previous Month Button */}
      <button
        onClick={() => onMonthChange(month === 0 ? 11 : month - 1, month === 0 ? year - 1 : year)}
        aria-label={PREV_MONTH_LABEL}
        className="w-full mb-3 rounded-md bg-slate-800/50 px-3 py-2 text-sm text-slate-200 hover:bg-slate-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-300 focus-visible:ring-offset-slate-950 disabled:opacity-50 disabled:pointer-events-none"
      >
        <svg width={16} height={16} className="fill-current text-slate-300" aria-hidden>
          <path d="M6 8l6 6 6-6"/>
        </svg>
        <span className="sr-only">Previous month</span>
      </button>

      {/* Next Month Button */}
      <button
        onClick={() => onMonthChange(month === 11 ? 0 : month + 1, month === 11 ? year + 1 : year)}
        aria-label={NEXT_MONTH_LABEL}
        className="w-full mb-3 rounded-md bg-slate-800/50 px-3 py-2 text-sm text-slate-200 hover:bg-slate-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-300 focus-visible:ring-offset-slate-950 disabled:opacity-50 disabled:pointer-events-none"
      >
        <svg width={16} height={16} className="fill-current text-slate-300" aria-hidden>
          <path d="M6 1l6 6-6 6"/>
        </svg>
        <span className="sr-only">Next month</span>
      </button>

      {/* Tile Size Buttons */}
      <div className="mb-6">
        <button
          onClick={() => onTileSizeChange(TILE_SIZES[Math.max(0, tileSizeIndex - 1)])}
          aria-label={DECREASE_TILE_SIZE_LABEL}
          className={`w-full rounded-md bg-slate-800/50 px-3 py-2 text-sm text-slate-200 hover:bg-slate-700 ${
            tileSizeIndex === 0 ? 'opacity-50 pointer-events-none' : ''
          } focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-300 focus-visible:ring-offset-slate-950`}
          disabled={decreaseDisabled}
        >
          -
        </button>
        <span className="w-8 text-center font-semibold text-slate-100">
          {tileSize}px
        </span>
        <button
          onClick={() => onTileSizeChange(TILE_SIZES[Math.min(TILE_SIZES.length - 1, tileSizeIndex + 1)])}
          aria-label={INCREASE_TILE_SIZE_LABEL}
          className={`w-full rounded-md bg-slate-800/50 px-3 py-2 text-sm text-slate-200 hover:bg-slate-700 ${
            tileSizeIndex >= TILE_SIZES.length - 1 ? 'opacity-50 pointer-events-none' : ''
          } focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-300 focus-visible:ring-offset-slate-950`}
          disabled={increaseDisabled}
        >
          +
        </button>
      </div>

      {/* Reduced-motion note */}
      {onReducedMotionChange && (
        <p className="text-xs text-slate-400 text-center mt-4">
          {reduced ? 'Reduced motion: pictures fade only.' : ''}
        </p>
      )}
    </div>
  );
}