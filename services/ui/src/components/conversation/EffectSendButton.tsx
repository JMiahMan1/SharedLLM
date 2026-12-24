import { useEffect, useRef, useState, type ReactNode } from 'react';
import { EFFECTS, type EffectKind } from '../../lib/messageEffects';
import type { ConversationLook } from './looks';

const HOLD_MS = 450;

interface EffectSendButtonProps {
  /** Send the message, with an effect if one was picked. */
  onSend: (effect?: EffectKind) => void;
  look: ConversationLook;
  /** False where an effect cannot go along (an edit, a file): then it is a plain send button. */
  effects: boolean;
  disabled?: boolean;
  label: string;
  className: string;
  testId?: string;
  children: ReactNode;
}

/**
 * The send button. A tap sends; holding it (or a right-click, or the up arrow)
 * offers the effects, and picking one sends with it. No second button, because
 * the writing line on a narrow phone has no room for one; the small star on the
 * corner says there is more.
 */
export default function EffectSendButton({ onSend, look, effects, disabled = false, label, className, testId, children }: EffectSendButtonProps) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement | null>(null);
  const button = useRef<HTMLButtonElement | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const held = useRef(false);
  const offered = effects && !disabled;
  const shown = open && offered;

  useEffect(() => () => window.clearTimeout(timer.current), []);

  useEffect(() => {
    if (!shown) return;
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [shown]);

  const show = () => {
    held.current = true;
    setOpen(true);
  };
  const endHold = () => window.clearTimeout(timer.current);
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };

  return (
    <span
      ref={root}
      className="relative flex shrink-0"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && shown) {
          event.stopPropagation();
          close();
        }
      }}
    >
      <button
        ref={button}
        type="button"
        disabled={disabled}
        aria-label={label}
        aria-haspopup={offered ? 'menu' : undefined}
        aria-expanded={offered ? shown : undefined}
        title={offered ? `${label} (hold for effects)` : label}
        data-testid={testId}
        className={`${className} touch-manipulation select-none [-webkit-touch-callout:none]`}
        onPointerDown={(event) => {
          held.current = false;
          if (!offered || event.button !== 0) return;
          // Kept by the button, so a finger that shifts a little (or a line that grows) does not end the hold.
          event.currentTarget.setPointerCapture?.(event.pointerId);
          timer.current = window.setTimeout(show, HOLD_MS);
        }}
        onPointerUp={endHold}
        onPointerCancel={endHold}
        onContextMenu={(event) => {
          if (!offered) return;
          event.preventDefault();
          endHold();
          show();
        }}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowUp' || !offered) return;
          event.preventDefault();
          setOpen(true);
        }}
        onClick={() => {
          // The finger coming up after a hold is not a tap.
          if (held.current) {
            held.current = false;
            return;
          }
          if (shown) close();
          else onSend();
        }}
      >
        {children}
      </button>
      {offered && (
        <span className="pointer-events-none absolute -right-0.5 -top-0.5 text-xs leading-none" aria-hidden>
          {EFFECTS[3].emoji}
        </span>
      )}
      {shown && (
        <span role="menu" aria-label="Send with an effect" className={`absolute bottom-full right-0 z-30 mb-2 flex w-max max-w-[80vw] flex-col rounded-2xl border p-1.5 shadow-xl ${look.effectPicker}`} data-testid="effect-picker">
          <span className="px-3 pb-1 pt-1.5 text-xs font-semibold text-slate-400">Send with</span>
          {EFFECTS.map((effect, index) => (
            <button
              key={effect.kind}
              type="button"
              role="menuitem"
              autoFocus={index === 0}
              data-testid={`send-effect-${effect.kind}`}
              className={`flex min-h-11 items-center gap-3 rounded-xl px-3 text-left text-sm font-medium ${look.effectOption}`}
              onClick={() => {
                setOpen(false);
                onSend(effect.kind);
              }}
              onKeyDown={(event) => {
                if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
                event.preventDefault();
                const next = event.key === 'ArrowDown' ? event.currentTarget.nextElementSibling : event.currentTarget.previousElementSibling;
                if (next instanceof HTMLButtonElement) next.focus();
              }}
            >
              <span className="text-xl leading-none" aria-hidden>{effect.emoji}</span>
              {effect.label}
            </button>
          ))}
        </span>
      )}
    </span>
  );
}
