import { Minus, Plus } from 'lucide-react';
import type { GalleryMonth, TileSize } from './galleryMonths';

const SIZES: TileSize[] = ['small', 'medium', 'large'];

/** Jump to a month that has pictures, and make the pictures smaller or larger. */
export default function DateScrubber({ months, size, onJump, onSizeChange }: {
  months: GalleryMonth[];
  size: TileSize;
  onJump: (month: string) => void;
  onSizeChange: (size: TileSize) => void;
}) {
  const at = SIZES.indexOf(size);
  const step = 'flex h-11 w-11 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10 disabled:opacity-35';
  return (
    <div className="mb-2 flex items-center gap-2" data-testid="gallery-date-scrubber">
      <nav aria-label="Months with pictures" className="flex min-w-0 flex-1 gap-2 overflow-x-auto [scrollbar-width:none]">
        {months.length > 1 && months.map((month) => (
          <button
            key={month.key} type="button" onClick={() => onJump(month.key)} data-testid={`gallery-month-${month.key}`}
            className="min-h-11 shrink-0 rounded-xl bg-white/5 px-3 text-sm font-medium text-slate-200 hover:bg-white/10"
          >
            {month.label}
          </button>
        ))}
      </nav>
      <div className="flex shrink-0 rounded-xl bg-white/5" role="group" aria-label="Picture size">
        <button type="button" disabled={at === 0} onClick={() => onSizeChange(SIZES[at - 1])} aria-label="Smaller pictures" data-testid="gallery-tile-size-smaller" className={step}>
          <Minus size={16} aria-hidden />
        </button>
        <button type="button" disabled={at === SIZES.length - 1} onClick={() => onSizeChange(SIZES[at + 1])} aria-label="Larger pictures" data-testid="gallery-tile-size-larger" className={step}>
          <Plus size={16} aria-hidden />
        </button>
      </div>
    </div>
  );
}
