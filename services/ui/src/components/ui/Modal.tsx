import { FC, ReactNode, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { focusableIn, trapTab } from '../../lib/focusTrap';

interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title?: string;
  children: ReactNode;
  size?: string;
  /** Fill the viewport instead of the phone bottom sheet/desktop dialog. */
  fullScreen?: boolean;
}

const SIZE_MAP: Record<string, string> = {
  'sm': 'max-w-sm',
  'md': 'max-w-md',
  'lg': 'max-w-lg',
  'xl': 'max-w-xl',
  '2xl': 'max-w-2xl',
  '3xl': 'max-w-3xl',
  '4xl': 'max-w-4xl',
  '5xl': 'max-w-5xl',
  '6xl': 'max-w-6xl',
  '7xl': 'max-w-7xl',
};

/** The open dialogs, the one on top last. Only that one hears the keyboard. */
const stack: symbol[] = [];

/**
 * Centred dialog on desktop, **bottom sheet on phones**.
 *
 * A centred dialog at 375px wide leaves ~20px of margin and traps the content
 * against the screen edges; a sheet anchored to the bottom is thumb-reachable and
 * gets the full width. This was previously centre-only, which is why Wander's
 * three trip modals (edit / share / locations) felt cramped on a phone.
 *
 * Also adds Escape-to-close and a body scroll lock, which the old version
 * lacked: Escape is an expected affordance on desktop, and without a scroll lock
 * the page behind scrolls under an open dialog.
 *
 * Renders via createPortal to document.body so the dialog always sits above all
 * page content regardless of ancestor stacking contexts (e.g. a backdrop-filter
 * card). Keeps focus management, Tab trap, Escape-to-close, scroll lock, exit
 * animation, and z-order when a dialog opens another dialog.
 */
const Modal: FC<ModalProps> = ({ isOpen, onClose, title, children, size, fullScreen = false }) => {
  const maxWClass = SIZE_MAP[size || ''] || 'max-w-2xl';
  const panelRef = useRef<HTMLDivElement | null>(null);

  // Callers pass an inline arrow, so `onClose` is a new function every render.
  // Depending on it re-ran this effect on each keystroke, and the cleanup then
  // restored focus to whatever was focused before the dialog opened - so a
  // text field inside a dialog kept only its first character.
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!isOpen) return;
    // `role="dialog" aria-modal="true"` promises a modal: focus has to move in
    // on open, Tab has to stay inside, and focus has to come back on close.
    // Without this, Tab walked into the page behind the overlay.
    const restoreTo = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const first = focusableIn(panelRef.current)[0];
    (first ?? panelRef.current)?.focus();
    const me = Symbol('dialog');
    stack.push(me);
    const onKey = (e: KeyboardEvent) => {
      if (stack[stack.length - 1] !== me) return;
      if (e.key === 'Escape') {
        closeRef.current();
        return;
      }
      trapTab(e, panelRef.current);
    };
    document.addEventListener('keydown', onKey);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      // After this key press is over: the dialog below must not take the same Escape as its own.
      setTimeout(() => stack.splice(stack.indexOf(me), 1));
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = previousOverflow;
      restoreTo?.focus();
    };
  }, [isOpen]);

  // The portal and AnimatePresence stay mounted, so a closing dialog can slide away.
  return createPortal(
    <AnimatePresence>
      {isOpen && (
        // `items-end` + `p-0` on phones, centred with padding from `sm` up.
        <div className={`fixed inset-0 z-50 flex ${fullScreen ? '' : 'items-end sm:items-center sm:justify-center sm:p-4'}`}>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="absolute inset-0 bg-black/70 backdrop-blur-md"
          />
          <motion.div
            ref={panelRef}
            tabIndex={-1}
            role="dialog"
            aria-modal="true"
            aria-label={title}
            initial={{ opacity: 0, y: 24, scale: 1 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 24 }}
            className={
              fullScreen
                ? 'dialog-panel relative z-10 flex h-[100dvh] max-h-[100dvh] w-full flex-col overflow-hidden rounded-none shadow-2xl shadow-black/50 safe-area-top safe-area-bottom'
                : `dialog-panel w-full ${maxWClass} max-h-[90dvh] overflow-hidden flex flex-col relative z-10 shadow-2xl shadow-black/50 rounded-t-2xl sm:rounded-2xl safe-area-bottom`
            }
          >
            <div className={`border-b border-white/5 flex items-center justify-between bg-white/5 ${fullScreen ? 'px-3 py-2' : 'p-4 sm:p-6'}`}>
              <h3 className="min-w-0 text-lg sm:text-xl font-bold text-white tracking-tight [overflow-wrap:anywhere]">{title}</h3>
              <button
                onClick={onClose}
                aria-label="Close dialog"
                className="flex items-center justify-center h-9 w-9 shrink-0 text-slate-400 hover:text-white hover:bg-white/5 rounded-xl transition-all pointer-coarse:h-11 pointer-coarse:w-11"
              >
                <X size={22} />
              </button>
            </div>
            <div className={fullScreen ? 'flex min-h-0 flex-1 flex-col overflow-hidden p-0 sm:p-2' : 'p-4 sm:p-6 overflow-y-auto flex-1'}>
              {children}
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>,
    document.body,
  );
};

export default Modal;