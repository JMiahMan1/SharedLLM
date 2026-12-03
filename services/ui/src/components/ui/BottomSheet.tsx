import { useEffect, type ReactNode } from 'react';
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
