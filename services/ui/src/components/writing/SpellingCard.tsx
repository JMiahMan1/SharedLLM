import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { BookPlus, Loader2, X } from 'lucide-react';

export interface AskedWordLike {
  word: string;
  /** A DOM range (rich editor) or a screen rect (plain text field). */
  range?: Pick<Range, 'getBoundingClientRect'>;
  rect?: DOMRect;
  /** Undefined until the dictionary has answered. */
  suggestions?: string[];
}

interface Props {
  asked: AskedWordLike;
  close: () => void;
  correct: (to: string) => void;
  /** True adds the word to "my words", false only leaves it for now. */
  leave: (always: boolean) => void;
}

/** What to put in place of an underlined word, beside the word itself. */
export default function SpellingCard({ asked, close, correct, leave }: Props) {
  const card = useRef<HTMLDivElement | null>(null);
  const [place, setPlace] = useState({ left: 0, top: 0 });

  useLayoutEffect(() => {
    if (!card.current) return;
    const word = asked.rect ?? asked.range?.getBoundingClientRect();
    if (!word) return;
    const { offsetWidth: width, offsetHeight: height } = card.current;
    // What is left above an open keyboard.
    const bottom = window.visualViewport ? window.visualViewport.offsetTop + window.visualViewport.height : window.innerHeight;
    const below = word.bottom + 6;
    setPlace({
      left: Math.max(8, Math.min(word.left, window.innerWidth - width - 8)),
      top: Math.max(8, below + height <= bottom - 8 ? below : word.top - height - 6),
    });
  }, [asked]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.stopPropagation();
      close();
    };
    const onScroll = (event: Event) => {
      if (!card.current?.contains(event.target as Node)) close();
    };
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [close]);

  const line = 'flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-white/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-purple-400';
  return createPortal(
    <div
      ref={card} role="dialog" aria-label={`Spelling of ${asked.word}`} data-testid="spelling-card" style={place}
      // The cursor and the keyboard stay where they are.
      onMouseDown={(event) => event.preventDefault()}
      className="fixed z-[200] max-h-[70dvh] w-60 max-w-[calc(100vw-16px)] overflow-y-auto rounded-xl border border-white/15 bg-slate-900 p-1.5 text-white shadow-2xl"
    >
      {!asked.suggestions && <p className={line}><Loader2 size={16} className="shrink-0 motion-safe:animate-spin" aria-hidden /> Looking it up</p>}
      {asked.suggestions?.length === 0 && <p className="px-3 py-2 text-sm text-slate-300">No suggestion for this word.</p>}
      {asked.suggestions?.map((one) => (
        <button key={one} type="button" onClick={() => correct(one)} className={`${line} break-all text-base font-semibold`}>{one}</button>
      ))}
      <div className="mt-1 border-t border-white/10 pt-1 text-slate-300">
        <button type="button" onClick={() => leave(true)} className={line}><BookPlus size={16} className="shrink-0" aria-hidden /> Add to my words</button>
        <button type="button" onClick={() => leave(false)} className={line}><X size={16} className="shrink-0" aria-hidden /> Leave it this time</button>
      </div>
    </div>,
    document.body,
  );
}
