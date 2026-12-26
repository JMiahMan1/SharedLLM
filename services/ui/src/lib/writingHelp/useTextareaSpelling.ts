import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { addMyWord, checkGrammar, checkSpelling, myWords, setSpellingOn, spellingOn, suggestSpelling, together } from '.';
import type { Mistake } from './spelling';

const PAUSE_MS = 500;

export interface AskedPlainWord {
  word: string;
  start: number;
  end: number;
  /** Where the word is now: the field scrolls, and a phone's keyboard moves the page. */
  range: Pick<Range, 'getBoundingClientRect'>;
  /** Grammar only: what is wrong. */
  why?: string;
  /** Undefined until the dictionary has answered. */
  suggestions?: string[];
}

const canCheck = () => typeof Worker !== 'undefined';
const NONE: { start: number; end: number }[] = [];

function caretRect(area: HTMLTextAreaElement, start: number, end: number): DOMRect {
  const style = window.getComputedStyle(area);
  const mirror = document.createElement('div');
  const props = [
    'fontFamily', 'fontSize', 'fontWeight', 'fontStyle', 'letterSpacing', 'textTransform',
    'wordSpacing', 'textIndent', 'whiteSpace', 'wordWrap', 'overflowWrap', 'lineHeight',
    'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'borderLeftWidth',
    'borderRightWidth', 'borderTopWidth', 'borderBottomWidth', 'boxSizing',
  ] as const;
  for (const prop of props) mirror.style[prop] = style[prop];
  mirror.style.position = 'fixed';
  mirror.style.visibility = 'hidden';
  mirror.style.whiteSpace = 'pre-wrap';
  mirror.style.wordWrap = 'break-word';
  mirror.style.overflow = 'hidden';
  const box = area.getBoundingClientRect();
  mirror.style.left = `${box.left}px`;
  mirror.style.top = `${box.top}px`;
  mirror.style.width = `${box.width}px`;
  mirror.style.height = `${box.height}px`;
  mirror.textContent = area.value.slice(0, start);
  const mark = document.createElement('span');
  mark.textContent = area.value.slice(start, end) || '\u200b';
  mirror.appendChild(mark);
  mirror.scrollTop = area.scrollTop;
  mirror.scrollLeft = area.scrollLeft;
  document.body.appendChild(mirror);
  // The span's rect is in document coords of the mirror; adjust for textarea scroll.
  const spanRect = mark.getBoundingClientRect();
  const mirrorRect = mirror.getBoundingClientRect();
  document.body.removeChild(mirror);
  return new DOMRect(
    spanRect.left - (mirror.scrollLeft) + (box.left - mirrorRect.left),
    spanRect.top - (mirror.scrollTop) + (box.top - mirrorRect.top),
    spanRect.width,
    spanRect.height,
  );
}

/**
 * Spelling and grammar while typing for a plain textarea. Reuses the same checker and
 * personal word list as the rich editor, but works on plain text.
 * `protectedSpans` (e.g. quoted mail) are never marked.
 */
export function useTextareaSpelling(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  value: string,
  setValue: (next: string) => void,
  active: boolean,
  protectedSpans: { start: number; end: number }[] = NONE,
) {
  const available = active && canCheck();
  const [on, setOn] = useState(spellingOn);
  const [mistakes, setMistakes] = useState<Mistake[]>([]);
  const [asked, setAsked] = useState<AskedPlainWord | null>(null);
  const ignored = useRef(new Set<string>());
  const timer = useRef<number | undefined>(undefined);
  const round = useRef(0);
  const latest = useRef(value);
  const protRef = useRef(protectedSpans);
  useEffect(() => { latest.current = value; protRef.current = protectedSpans; });

  const check = useCallback(async (text: string) => {
    round.current += 1;
    const mine = round.current;
    let found: Mistake[];
    const grammar = checkGrammar(text, protRef.current).catch(() => [] as Mistake[]); // Its file is not there (offline).
    try {
      found = await checkSpelling(text, [...myWords(), ...ignored.current], protRef.current);
    } catch {
      return;
    }
    const mark = (all: Mistake[]) => {
      if (mine !== round.current || latest.current !== text) return;
      // Don't mark the word being typed at the caret.
      const area = textareaRef.current;
      const caret = area && document.activeElement === area ? area.selectionStart : -1;
      setMistakes(all.filter((m) => !(caret > m.start && caret <= m.end)));
    };
    // The spelling is ready at once; the grammar follows, the first time after its file has arrived.
    mark(found);
    mark(together(found, (await grammar).filter((one) => !ignored.current.has(one.word))));
  }, [textareaRef]);

  useEffect(() => {
    window.clearTimeout(timer.current);
    round.current += 1;
    if (!available || !on) return;
    timer.current = window.setTimeout(() => void check(value), PAUSE_MS);
    return () => window.clearTimeout(timer.current);
  }, [value, available, on, check]);

  const pick = useCallback((clientX?: number, clientY?: number) => {
    const area = textareaRef.current;
    if (!area) return;
    const pos = area.selectionStart ?? 0;
    const hit = mistakes.find((m) => pos >= m.start && pos <= m.end)
      ?? mistakes.find((m) => {
        // fallback: if clicked by coordinates, try to find by approximate rect
        if (clientX === undefined || clientY === undefined) return false;
        const r = caretRect(area, m.start, m.end);
        return clientX >= r.left - 2 && clientX <= r.right + 2 && clientY >= r.top - 4 && clientY <= r.bottom + 6;
      });
    if (!hit) { setAsked(null); return; }
    setAsked({ word: hit.word, start: hit.start, end: hit.end, range: { getBoundingClientRect: () => caretRect(area, hit.start, hit.end) }, why: hit.why, suggestions: hit.instead });
    if (hit.instead) return;
    suggestSpelling(hit.word)
      .catch(() => [] as string[])
      .then((suggestions) => setAsked((now) => (now && now.start === hit.start && now.end === hit.end && now.word === hit.word ? { ...now, suggestions } : now)));
  }, [textareaRef, mistakes]);

  const correct = useCallback((to: string) => {
    if (!asked) return;
    const text = latest.current;
    if (text.slice(asked.start, asked.end) !== asked.word) { setAsked(null); return; }
    const next = text.slice(0, asked.start) + to + text.slice(asked.end);
    setValue(next);
    setAsked(null);
    // Restore caret after React updates the value.
    requestAnimationFrame(() => {
      const area = textareaRef.current;
      if (!area) return;
      const pos = asked.start + to.length;
      area.focus();
      area.setSelectionRange(pos, pos);
    });
  }, [asked, setValue, textareaRef]);

  const leave = useCallback((always: boolean) => {
    if (!asked) return;
    if (always) addMyWord(asked.word);
    else ignored.current.add(asked.word);
    setAsked(null);
    void check(latest.current);
  }, [asked, check]);

  const toggle = useCallback(() => { setSpellingOn(!on); setOn(!on); setAsked(null); }, [on]);
  const close = useCallback(() => setAsked(null), []);

  // A mark from before the last key press may no longer sit on its word: it waits for the next check.
  const shown = available && on ? mistakes.filter((m) => value.slice(m.start, m.end) === m.word) : [];

  return { available, on, toggle, mistakes: shown, asked, close, pick, correct, leave };
}
