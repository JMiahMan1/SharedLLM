import { motion, AnimatePresence, useReducedMotion } from 'framer-motion';
import { Heart, Sparkles } from 'lucide-react';
import type { BelovedConfirm } from './useBelovedConfirm';

/**
 * Beloved's one confirmation line. It has a place of its own at the end of the page, above the
 * bottom bar: while it shows, the page gets that much shorter, so it never lies over anything.
 */
export function BelovedConfirmStrip({ confirm }: { confirm: BelovedConfirm | null }) {
  const reduce = useReducedMotion();
  return (
    <div className="pointer-events-none shrink-0" aria-live="polite" data-testid="beloved-confirm">
      <AnimatePresence>
        {confirm && (
          <motion.p
            key={confirm.text}
            initial={reduce ? false : { opacity: 0, transform: 'translateY(8px)' }}
            animate={{ opacity: 1, transform: 'translateY(0px)' }}
            transition={{ duration: 0.22, ease: 'easeOut' }}
            role="status"
            className={`flex w-full min-w-0 items-center justify-center gap-2 border-t px-4 py-2.5 text-sm font-semibold ${
              confirm.tone === 'quiet' ? 'border-rose-300/15 bg-[var(--ht-surface)] text-[var(--site-text)]' : 'border-rose-400/30 bg-[var(--ht-surface)] text-[var(--site-text)]'
            }`}
          >
            {confirm.tone === 'quiet' ? (
              <Sparkles size={14} className="shrink-0 text-[var(--site-accent-text)]" aria-hidden />
            ) : (
              <Heart size={14} className="shrink-0 fill-current text-rose-300" aria-hidden />
            )}
            <span className="min-w-0 break-words">{confirm.text}</span>
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}
