import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { useDialogFocus } from '../../lib/focusTrap';

interface BottomSheetProps {
  open: boolean;
  onClose: () => void;
  /** Shown as the sheet's heading and its accessible name. */
  title?: string;
  children: ReactNode;
  /** Put on the panel so a test (or a page) can find this sheet by name. */
  testId?: string;
  /** Extra classes for the panel, for a caller that needs a themed surface. */
  panelClassName?: string;
}

/**
 * A thumb-reachable panel that rises from the bottom of the screen.
 *
 * Phones have no room for a toolbar's worth of icons and no right-click, so
 * the secondary actions live here. It is a real dialog: focus moves in, Tab
 * stays inside, Escape and the backdrop close it, the page behind cannot
 * scroll, and the panel clears the home bar / gesture area.
 *
 * It is rendered into `document.body` so it sits above a full-screen layer
 * (the IDE is `fixed inset-0 z-50`) without that layer having to raise its
 * own stacking context.
 */
export default function BottomSheet({ open, onClose, title, children, testId, panelClassName }: BottomSheetProps) {
  const panelRef = useDialogFocus<HTMLDivElement>(open, onClose);

  useEffect(() => {
    if (!open) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [open]);

  if (!open) return null;

  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-end justify-center">
      <div
        className="absolute inset-0 bg-black/60 backdrop-blur-sm"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        data-testid={testId}
        className={`relative flex max-h-[80dvh] w-full max-w-lg flex-col rounded-t-2xl border-t border-white/10 bg-[var(--site-menu-a)] text-slate-200 shadow-2xl outline-none safe-area-bottom motion-safe:animate-fade-up ${panelClassName ?? ''}`}
      >
        <div className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-white/20" aria-hidden="true" />
        <div className="flex shrink-0 items-center justify-between gap-3 px-4 pb-1 pt-2">
          {title ? <h2 className="truncate text-sm font-semibold text-white">{title}</h2> : <span />}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sheet"
            className="flex min-h-11 min-w-11 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10 hover:text-white"
          >
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto custom-scrollbar px-2 pb-3">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

/** The three resting heights: a glance, half the screen, and most of it. */
export type SheetSnap = 'peek' | 'half' | 'full';

const SNAP_FRACTIONS: Record<SheetSnap, number> = { peek: 0.3, half: 0.55, full: 0.9 };
const SNAP_ORDER: SheetSnap[] = ['peek', 'half', 'full'];

function nextSnap(snap: SheetSnap): SheetSnap {
  return SNAP_ORDER[(SNAP_ORDER.indexOf(snap) + 1) % SNAP_ORDER.length];
}

/** How much of the screen the sheet is allowed to use, above the app bar. */
function availableHeight(): number {
  if (typeof window === 'undefined') return 1;
  const bar = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--bottom-bar'));
  return Math.max(1, window.innerHeight - (Number.isFinite(bar) ? bar : 0));
}

interface SnapSheetProps {
  /** The resting height. The page controls this so a route can open half. */
  snap: SheetSnap;
  onSnapChange: (snap: SheetSnap) => void;
  /** Accessible name for the sheet. */
  label: string;
  children: ReactNode;
  /** Optional close control, for content that can be dismissed. */
  onClose?: () => void;
  testId?: string;
}

/**
 * A non-modal bottom sheet for map screens: the map stays live behind it, so
 * there is no backdrop and focus is not trapped.
 *
 * It rests at one of three heights and snaps to the nearest on release. The
 * handle is a real button as well, so a keyboard or screen reader can cycle
 * the heights without dragging.
 */
export function SnapSheet({ snap, onSnapChange, label, children, onClose, testId }: SnapSheetProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{ startY: number; startHeight: number } | null>(null);
  const movedRef = useRef(false);
  const [dragHeight, setDragHeight] = useState<number | null>(null);

  const onPointerDown = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    dragRef.current = {
      startY: event.clientY,
      startHeight: panelRef.current?.getBoundingClientRect().height ?? SNAP_FRACTIONS[snap] * availableHeight(),
    };
    movedRef.current = false;
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    if (Math.abs(event.clientY - drag.startY) > 4) movedRef.current = true;
    const limit = availableHeight();
    setDragHeight(
      Math.min(limit * 0.95, Math.max(limit * 0.15, drag.startHeight + (drag.startY - event.clientY))),
    );
  };

  const endDrag = () => {
    const drag = dragRef.current;
    if (!drag) return;
    dragRef.current = null;
    // A tap is not a drag: leave the choice to the click handler so a tap can
    // only ever advance one step.
    if (!movedRef.current) {
      setDragHeight(null);
      return;
    }
    const landed = dragHeight ?? drag.startHeight;
    setDragHeight(null);
    const limit = availableHeight();
    const nearest = SNAP_ORDER.reduce((best, candidate) =>
      Math.abs(SNAP_FRACTIONS[candidate] * limit - landed) < Math.abs(SNAP_FRACTIONS[best] * limit - landed)
        ? candidate
        : best,
    );
    if (nearest !== snap) onSnapChange(nearest);
  };


  const handleClick = () => {
    // A drag ends with a click; do not let it also cycle the height.
    if (movedRef.current) {
      movedRef.current = false;
      return;
    }
    onSnapChange(nextSnap(snap));
  };

  const height = dragHeight === null
    ? `calc((100dvh - var(--bottom-bar, 0px)) * ${SNAP_FRACTIONS[snap]})`
    : `${dragHeight}px`;

  return (
    <div
      ref={panelRef}
      role="region"
      aria-label={label}
      data-testid={testId}
      data-snap={snap}
      style={{ height, transition: dragHeight === null ? undefined : 'none' }}
      className="fixed inset-x-0 bottom-[var(--bottom-bar)] z-30 flex flex-col overflow-hidden rounded-t-2xl border-t border-white/10 bg-[var(--site-menu-a)] text-slate-200 shadow-2xl motion-safe:transition-[height] motion-safe:duration-200 motion-safe:ease-out"
    >
      <div className="relative flex shrink-0 items-center justify-center">
        <button
          type="button"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onClick={handleClick}
          aria-label={`Show sheet at ${nextSnap(snap)} height`}
          title="Drag for more or less, or tap to change height"
          className="flex min-h-11 w-full cursor-grab touch-none items-center justify-center active:cursor-grabbing"
        >
          <span className="h-1 w-10 rounded-full bg-white/20" aria-hidden="true" />
        </button>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sheet"
            className="absolute right-1 top-0 flex min-h-11 min-w-11 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10 hover:text-white"
          >
            <X size={18} />
          </button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain custom-scrollbar px-3 pb-3">
        {children}
      </div>
    </div>
  );
}
