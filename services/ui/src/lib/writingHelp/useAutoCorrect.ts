import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { checkSpelling, myWords, setAutoCorrectOn, autoCorrectOn, type Mistake } from '.';
import { rangeOf, readEditor } from './editorText';

const PAUSE_MS = 500;
/** Only prose-writing contexts may auto-correct: mail, notes and documents. */
type Purpose = 'mail' | 'note' | 'document';

/** Terminals, code editors, fields and anything carrying data-no-writing-help
 *  never get auto-correction: prose only. */
const FORBIDDEN_CLASSES = ['xterm', 'code-editor', 'monaco-editor', 'ace-editor'];
const FORBIDDEN_ATTRS = ['data-no-writing-help', 'autocorrect', 'autocapitalize', 'spellcheck'];
const FORBIDDEN_TAGS = ['INPUT', 'TEXTAREA', 'SELECT'];

function forbidden(root: HTMLElement): boolean {
  if (FORBIDDEN_TAGS.includes(root.tagName)) return true;
  let el: HTMLElement | null = root;
  while (el) {
    if (el.closest('.xterm, .code-editor, .monaco-editor, .ace-editor')) return true;
    if (el.hasAttribute('data-no-writing-help')) return true;
    el = el.parentElement;
  }
  return false;
}

/** One edit's worth of distance: the correction differs by at most two letters
 *  from the mistake, and neither starts with a capital. */
function closeEnough(mistake: string, correction: string): boolean {
  if (/^[A-Z]/.test(mistake) || /^[A-Z]/.test(correction)) return false;
  if (mistake.length === correction.length) {
    let diff = 0;
    for (let i = 0; i < mistake.length; i++) if (mistake[i] !== correction[i]) diff++;
    return diff <= 2;
  }
  return Math.abs(mistake.length - correction.length) <= 2;
}

/** Correct plain spelling mistakes as the person types, each fix undoable.
 *  Never touches names, numbers, dates, links, quoted text, Bible quotes or code.
 *  Off until the person switches it on. Only prose writers: mail, note, document. */
export function useAutoCorrect(editorRef: RefObject<HTMLElement | null>, purpose: Purpose, changed: () => void) {
  const available = Boolean(editorRef.current) && !forbidden(editorRef.current);
  const [on, setOn] = useState(autoCorrectOn());
  const timer = useRef<number | undefined>(undefined);
  const round = useRef(0);
  /** What the person took back with undo, so it is never corrected again this session. */
  const undone = useRef(new Set<string>());

  const clear = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  const checkAndCorrect = useCallback(async () => {
    const root = editorRef.current;
    if (!root || !available || !on || forbidden(root)) return;
    round.current += 1;
    const before = readEditor(root);
    let spelling: Mistake[];
    try {
      spelling = await checkSpelling(before.text, [...myWords()], before.protectedSpans);
    } catch {
      return; // No dictionary: try again next pause.
    }
    const sel = window.getSelection();
    const cursor = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
    const cursorNode = cursor?.startContainer;
    // Never touch the word the cursor is in or right beside.
    const cursorOffset = cursor && cursorNode instanceof Text ? cursor.startOffset : -1;
    const cursorText = cursorNode instanceof Text ? cursorNode.textContent ?? '' : '';

    // The first plain mistake: one clear suggestion, close by, not a capital word,
    // not the cursor's word, and not something the person undid.
    const mistake = spelling.find((m) => {
      if (!m.instead?.[0]) return false;
      if (undone.current.has(m.word)) return false;
      if (!closeEnough(m.word, m.instead[0])) return false;
      const range = rangeOf(before, { start: m.start, end: m.end });
      if (!range) return false;
      if (range.toString() !== m.word) return false;
      if (cursorOffset >= 0) {
        const beforeCursor = cursorText.slice(0, cursorOffset);
        if (beforeCursor.endsWith(m.word)) return false;
        const afterCursor = cursorText.slice(cursorOffset);
        if (afterCursor.startsWith(m.word)) return false;
      }
      return true;
    });
    if (!mistake) return;
    const correction = mistake.instead[0];
    if (undone.current.has(correction)) return;
    // Write as if typed: one undo brings the old word back.
    const range = rangeOf(before, { start: mistake.start, end: mistake.end });
    if (!range) return;
    sel?.removeAllRanges();
    sel?.addRange(range);
    document.execCommand('insertText', false, correction);
    // Put the cursor just after the corrected word so typing continues there.
    const after = range.endContainer;
    if (after instanceof Text) {
      const newSel = document.createRange();
      newSel.setStart(after, range.endOffset);
      newSel.setEnd(after, range.endOffset);
      sel?.removeAllRanges();
      sel?.addRange(newSel);
    }
    changed();
  }, [editorRef, available, on, changed, purpose]);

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

  /** Remember a word the person took back with undo: never correct it again. */
  const markUndone = useCallback((word: string) => {
    undone.current.add(word);
  }, []);

  return { available, on, toggle, markUndone };
}
