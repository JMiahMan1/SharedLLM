import { motion, AnimatePresence, useReducedMotion } from 'framer-motion';
import { Heart, Sparkles } from 'lucide-react';
import type { BelovedConfirm } from './useBelovedConfirm';

export type { BelovedConfirm, BelovedConfirmTone } from './useBelovedConfirm';
export { useBelovedConfirm } from './useBelovedConfirm';

/**
 * Beloved's one confirmation strip. The app's corner toast stack covered the call
 * and settings buttons, and repeated sends piled up; here exactly one line is
 * shown at a time, just above the bottom bar, over nothing a person taps, and
 * the same words replace themselves instead of collecting.
 */
export function BelovedConfirmStrip({ confirm }: { confirm: BelovedConfirm | null }) {
  const reduce = useReducedMotion();
  return (
    <div
      className="pointer-events-none absolute inset-x-0 bottom-16 z-[80] flex justify-center px-3 pb-[max(0.5rem,var(--safe-bottom))]"
      aria-live="polite"
      data-testid="beloved-confirm"
    >
      <AnimatePresence>
        {confirm && (
          <motion.p
            key={confirm.text}
            initial={reduce ? false : { opacity: 0, transform: 'translateY(8px)' }}
            animate={{ opacity: 1, transform: 'translateY(0px)' }}
            exit={reduce ? undefined : { opacity: 0, transform: 'translateY(6px)' }}
            transition={{ duration: 0.22, ease: 'easeOut' }}
            role="status"
            className={`flex min-w-0 max-w-full items-center gap-1.5 rounded-full border px-4 py-2.5 text-sm font-semibold shadow-lg ${
              confirm.tone === 'quiet'
                ? 'border-rose-300/25 bg-[#2c1c24]/95 text-[#f2e7db]'
                : 'border-rose-400/40 bg-[#3a2029]/95 text-[#f7d9e0]'
            }`}
          >
            {confirm.tone === 'quiet' ? (
              <Sparkles size={14} className="shrink-0 text-[#e6c99a]" aria-hidden />
            ) : (
              <Heart size={14} className="shrink-0 fill-[#e77e97] text-[#e77e97]" aria-hidden />
            )}
            <span className="min-w-0 truncate">{confirm.text}</span>
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}