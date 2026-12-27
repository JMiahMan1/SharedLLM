import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { checkSpelling, myWords, setAutoCorrectOn, autoCorrectOn, type Mistake } from '.';
import { rangeOf, readEditor, place } from './editorText';

const PAUSE_MS = 500;

/** Terminals, code editors, fields and anything carrying data-no-writing-help
 *  never get auto-correction: prose only. */
const FORBIDDEN_TAGS = ['INPUT', 'TEXTAREA', 'SELECT'];

function forbidden(root: HTMLElement | null): boolean {
  if (!root) return true;
  if (FORBIDDEN_TAGS.includes(root.tagName)) return true;
  let el: HTMLElement | null = root;
  while (el) {
    if (el.closest('.xterm, .code-editor, .monaco-editor, .ace-editor')) return true;
    if (el.hasAttribute('data-no-writing-help')) return true;
    el = el.parentElement;
  }
  return false;
}

/** Real edit distance (Levenshtein). */
function editDistance(a: string, b: string): number {
  const m = a.length, n = b.length;
  const d: number[][] = [];
  for (let i = 0; i <= m; i++) d[i] = [i];
  for (let j = 0; j <= n; j++) d[0][j] = j;
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      d[i][j] = Math.min(
        d[i - 1][j] + 1,
        d[i][j - 1] + 1,
        d[i - 1][j - 1] + (a[i - 1] !== b[j - 1] ? 1 : 0),
      );
    }
  }
  return d[m][n];
}

/** Close enough: at most 1 edit for words up to 4 letters, 2 above. */
function closeEnough(mistake: string, correction: string): boolean {
  if (/^[A-Z]/.test(mistake) || /^[A-Z]/.test(correction)) return false;
  const limit = mistake.length <= 4 ? 1 : 2;
  return editDistance(mistake, correction) <= limit;
}

/** Correct plain spelling mistakes as the person types, each fix undoable.
 *  Never touches names, numbers, dates, links, quoted text, Bible quotes or code.
 *  Off until the person switches it on. Only prose writers: mail, note, document. */
export function useAutoCorrect(editorRef: RefObject<HTMLElement | null>, active: boolean, changed: () => void) {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    if (editorRef.current) {
      setAvailable(active && !forbidden(editorRef.current));
    }
  }, [editorRef, active]);

  const [on, setOn] = useState(autoCorrectOn());
  const timer = useRef<number | undefined>(undefined);
  const round = useRef(0);
  /** The text the editor held when we last started a check, to detect racing typing. */
  const lastText = useRef<string>('');
  /** What the person took back with undo, so it is never corrected again this session. */
  const undone = useRef(new Set<string>());
  /** The last word we corrected, so undo can remember it. */
  const lastCorrected = useRef<string>('');

  const clear = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  const checkAndCorrect = useCallback(async () => {
    const root = editorRef.current;
    if (!root || !available || !on || forbidden(root)) return;
    round.current += 1;
    const before = readEditor(root);
    lastText.current = before.text;
    let spelling: Mistake[];
    try {
      spelling = await checkSpelling(before.text, [...myWords()], before.protectedSpans);
    } catch {
      return; // No dictionary: try again next pause.
    }
    // If the person kept typing while we checked, stop: the next pause handles it.
    const now = readEditor(root);
    if (now.text !== before.text) return;

    const sel = window.getSelection();
    // Only correct when the selection is collapsed inside the editor.
    if (!sel || sel.rangeCount !== 1) return;
    const range = sel.getRangeAt(0);
    if (!range.collapsed) return;
    if (!root.contains(range.startContainer)) return;

    // Derive caret position from selection using readEditor node map.
    // This handles both Text-node and Element-node caret positions.
    const cursorChar = (() => {
      const { startContainer, startOffset } = range;
      if (startContainer instanceof Text) {
        const found = before.nodes.find((n) => n.node === startContainer);
        if (!found) return null;
        return found.start + startOffset;
      }
      if (startContainer instanceof Element) {
        const child = startContainer.childNodes[startOffset];
        if (child instanceof Text) {
          const found = before.nodes.find((n) => n.node === child);
          if (found) return found.start;
        }
        if (startOffset > 0) {
          const prev = startContainer.childNodes[startOffset - 1];
          if (prev instanceof Text) {
            const found = before.nodes.find((n) => n.node === prev);
            if (found) return found.start + prev.length;
          }
          const walker = document.createTreeWalker(prev, NodeFilter.SHOW_TEXT);
          let last: Text | null = null;
          while (walker.nextNode()) last = walker.currentNode as Text;
          if (last) {
            const found = before.nodes.find((n) => n.node === last);
            if (found) return found.start + last.length;
          }
        }
        if (startOffset === 0) {
          const walker = document.createTreeWalker(startContainer, NodeFilter.SHOW_TEXT);
          const first = walker.nextNode() as Text | null;
          if (first) {
            const found = before.nodes.find((n) => n.node === first);
            if (found) return found.start;
          }
          if (before.nodes.length === 0) return 0;
        }
      }
      return null;
    })();
    if (cursorChar === null) return;

    // The first plain mistake: one clear suggestion, close by, not a capital word,
    // not the cursor's word, and not something the person undid.
    const mistake = spelling.find((m) => {
      if (!m.instead || m.instead.length !== 1) return false;
      if (undone.current.has(m.word)) return false;
      if (!closeEnough(m.word, m.instead[0]!)) return false;
      const wordRange = rangeOf(before, { start: m.start, end: m.end });
      if (!wordRange || wordRange.toString() !== m.word) return false;
      // Not the cursor's word: word doesn't touch the cursor position.
      if (cursorChar >= m.start && cursorChar <= m.end) return false;
      return true;
    });
    if (!mistake) return;
    const correction = mistake.instead?.[0];
    if (!correction) return;
    if (undone.current.has(correction)) return;
    // Write as if typed: one undo brings the old word back.
    const wordRange = rangeOf(before, { start: mistake.start, end: mistake.end });
    if (!wordRange) return;
    sel.removeAllRanges();
    sel.addRange(wordRange);
    document.execCommand('insertText', false, correction);
    // Restore the cursor: character offset before, plus delta when the word lay before it.
    const delta = correction.length - mistake.word.length;
    const newCursor = cursorChar < mistake.start ? cursorChar : cursorChar + delta;
    const placed = place(before, newCursor, false);
    if (placed) {
      const newSel = document.createRange();
      newSel.setStart(placed.node, placed.offset);
      newSel.setEnd(placed.node, placed.offset);
      sel.removeAllRanges();
      sel.addRange(newSel);
    }
    lastCorrected.current = mistake.word;
    changed();
  }, [editorRef, available, on, changed]);

  const soon = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    if (available && on) timer.current = window.setTimeout(() => void checkAndCorrect(), PAUSE_MS);
  }, [available, on, checkAndCorrect]);

  useEffect(() => {
    const root = editorRef.current;
    if (!root || !available) return undefined;
    soon();
    const watch = new MutationObserver(soon);
    watch.observe(root, { childList: true, characterData: true, subtree: true });
    return () => {
      watch.disconnect();
      if (timer.current) window.clearTimeout(timer.current);
    };
  }, [editorRef, available, soon]);

  // Remember a word the person took back with undo: never correct it again.
  useEffect(() => {
    const root = editorRef.current;
    if (!root || !available) return undefined;
    const onUndo = (e: Event) => {
      const ie = e as InputEvent;
      if (ie.inputType === 'historyUndo' && lastCorrected.current) {
        undone.current.add(lastCorrected.current);
        lastCorrected.current = '';
      }
    };
    root.addEventListener('beforeinput', onUndo);
    return () => root.removeEventListener('beforeinput', onUndo);
  }, [editorRef, available]);

  useEffect(() => clear, [clear]);

  const toggle = useCallback(() => {
    const next = !on;
    setAutoCorrectOn(next);
    setOn(next);
  }, [on]);

  return { available, on, toggle };
}
