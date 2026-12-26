import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { addMyWord, checkGrammar, checkSpelling, myWords, setSpellingOn, spellingOn, suggestSpelling, together, type Mistake } from '.';
import { rangeOf, readEditor } from './editorText';

const NAME = 'spelling';
const GRAMMAR = 'grammar';
const PAUSE_MS = 500;

export interface AskedWord {
  word: string;
  range: Range;
  /** Grammar only: what is wrong. */
  why?: string;
  /** Undefined until the dictionary has answered. */
  suggestions?: string[];
}

/** The browser draws the underlines beside the text (CSS highlights), so the cursor and undo are never disturbed. */
const canMark = () => typeof CSS !== 'undefined' && 'highlights' in CSS && typeof Worker !== 'undefined';

/** Spelling and grammar while typing for one contentEditable. `changed` is called after a correction. */
export function useSpelling(editorRef: RefObject<HTMLElement | null>, active: boolean, changed: () => void) {
  const available = active && canMark();
  const [on, setOn] = useState(spellingOn);
  const [asked, setAsked] = useState<AskedWord | null>(null);
  const marked = useRef<(Pick<Mistake, 'word' | 'why' | 'instead'> & { range: Range })[]>([]);
  const ignored = useRef(new Set<string>());
  const timer = useRef<number | undefined>(undefined);
  const round = useRef(0);

  const clear = useCallback(() => {
    marked.current = [];
    if (canMark()) for (const name of [NAME, GRAMMAR]) CSS.highlights.delete(name);
  }, []);

  const check = useCallback(async () => {
    const root = editorRef.current;
    if (!root) return;
    round.current += 1;
    const mine = round.current;
    const before = readEditor(root);
    let spelling: Mistake[];
    const grammar = checkGrammar(before.text, before.protectedSpans).catch(() => [] as Mistake[]); // Its file is not there (offline).
    try {
      spelling = await checkSpelling(before.text, [...myWords(), ...ignored.current], before.protectedSpans);
    } catch {
      return; // No dictionary (offline at the very first check): the next pause asks again.
    }
    const mark = (mistakes: Mistake[]) => {
      // Written on meanwhile: the check after that is on its way.
      if (mine !== round.current || editorRef.current !== root) return;
      const now = readEditor(root);
      if (now.text !== before.text) return;
      // The word being written is not wrong yet.
      const cursor = document.activeElement === root ? window.getSelection() : null;
      marked.current = mistakes.flatMap(({ word, start, end, why, instead }) => {
        const range = rangeOf(now, { start, end });
        const writing = range && cursor?.isCollapsed && cursor.anchorNode === range.endContainer && cursor.anchorOffset === range.endOffset;
        return range && !writing ? [{ range, word, why, instead }] : [];
      });
      CSS.highlights.set(NAME, new Highlight(...marked.current.filter((one) => !one.why).map((one) => one.range)));
      CSS.highlights.set(GRAMMAR, new Highlight(...marked.current.filter((one) => one.why).map((one) => one.range)));
    };
    // The spelling is ready at once; the grammar follows, the first time after its file has arrived.
    mark(spelling);
    mark(together(spelling, (await grammar).filter((one) => !ignored.current.has(one.word))));
  }, [editorRef]);

  const soon = useCallback(() => {
    window.clearTimeout(timer.current);
    round.current += 1;
    if (available && on) timer.current = window.setTimeout(() => void check(), PAUSE_MS);
  }, [available, on, check]);

  useEffect(() => {
    const root = editorRef.current;
    if (!root || !available || !on) {
      clear();
      return undefined;
    }
    soon();
    // Typing, the toolbar, undo and another document all change what is there.
    const watch = new MutationObserver(soon);
    watch.observe(root, { childList: true, characterData: true, subtree: true });
    return () => {
      watch.disconnect();
      window.clearTimeout(timer.current);
    };
  }, [editorRef, available, on, soon, clear]);
  useEffect(() => clear, [clear]);

  /** A tap or click: opens the suggestions when it hit an underlined word. */
  const tapped = useCallback((x: number, y: number) => {
    const hit = marked.current.find(({ range, word }) => range.toString() === word
      && [...range.getClientRects()].some((box) => x >= box.left - 2 && x <= box.right + 2 && y >= box.top - 4 && y <= box.bottom + 6));
    if (!hit) {
      setAsked(null);
      return;
    }
    const range = hit.range.cloneRange();
    setAsked({ word: hit.word, range, why: hit.why, suggestions: hit.instead });
    if (hit.instead) return;
    suggestSpelling(hit.word)
      .catch(() => [] as string[])
      .then((suggestions) => setAsked((now) => (now?.range === range ? { ...now, suggestions } : now)));
  }, []);

  const correct = useCallback((to: string) => {
    if (!asked || asked.range.toString() !== asked.word) {
      setAsked(null); // The word was changed in the meantime.
      return;
    }
    editorRef.current?.focus();
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(asked.range);
    // As if typed: one "undo" brings the old word back.
    document.execCommand('insertText', false, to);
    setAsked(null);
    changed();
  }, [asked, editorRef, changed]);

  const leave = useCallback((always: boolean) => {
    if (!asked) return;
    if (always) addMyWord(asked.word);
    else ignored.current.add(asked.word);
    setAsked(null);
    void check();
  }, [asked, check]);

  const toggle = useCallback(() => {
    setSpellingOn(!on);
    setOn(!on);
    setAsked(null);
  }, [on]);

  const close = useCallback(() => setAsked(null), []);

  return { available, on, toggle, asked, close, tapped, correct, leave };
}
