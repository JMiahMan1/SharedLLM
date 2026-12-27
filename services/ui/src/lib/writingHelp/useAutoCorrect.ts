import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { addMyWord, checkSpelling, myWords, setAutoCorrectOn, autoCorrectOn, type Mistake } from '.';
import { rangeOf, readEditor } from './editorText';

const PAUSE_MS = 500;

/** Correct plain spelling mistakes as the person types, each fix undoable.
 *  Never touches names, numbers, dates, links, quoted text, Bible quotes or code.
 *  Off until the person switches it on. */
export function useAutoCorrect(editorRef: RefObject<HTMLElement | null>, active: boolean, changed: () => void) {
  const available = active;
  const [on, setOn] = useState(autoCorrectOn());
  const timer = useRef<number | undefined>(undefined);
  const round = useRef(0);
  const lastCorrected = useRef<string>('');

  const clear = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  const checkAndCorrect = useCallback(async () => {
    const root = editorRef.current;
    if (!root || !available || !on) return;
    round.current += 1;
    const mine = round.current;
    const before = readEditor(root);
    let spelling: Mistake[];
    try {
      spelling = await checkSpelling(before.text, [...myWords()], before.protectedSpans);
    } catch {
      return; // No dictionary: try again next pause.
    }
    // The first plain mistake (not protected: names/numbers/dates/links/quotes/code already skipped).
    const mistake = spelling.find((m) => {
      const range = rangeOf(before, { start: m.start, end: m.end });
      return Boolean(range && range.toString() === m.word);
    });
    if (!mistake || !mistake.instead?.[0]) return;
    const correction = mistake.instead[0];
    if (correction === lastCorrected.current) return;
    lastCorrected.current = correction;
    // Write as if typed: one undo brings the old word back.
    const range = rangeOf(root, { start: mistake.start, end: mistake.end });
    if (!range) return;
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
    document.execCommand('insertText', false, correction);
    changed();
  }, [editorRef, available, on, changed]);

  const soon = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    if (available && on) timer.current = window.setTimeout(() => void checkAndCorrect(), PAUSE_MS);
  }, [available, on, checkAndCorrect]);

  useEffect(() => {
    const root = editorRef.current;
    if (!root || !available || !on) return undefined;
    soon();
    const watch = new MutationObserver(soon);
    watch.observe(root, { childList: true, characterData: true, subtree: true });
    return () => {
      watch.disconnect();
      if (timer.current) window.clearTimeout(timer.current);
    };
  }, [editorRef, available, on, soon]);
  useEffect(() => clear, [clear]);

  const toggle = useCallback(() => {
    const next = !on;
    setAutoCorrectOn(next);
    setOn(next);
  }, [on]);

  return { available, on, toggle };
}
