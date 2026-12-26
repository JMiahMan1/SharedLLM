/** "Improve my text" over a rich editor: pick the marked text or the caret's
 * paragraph, and put only the changed words back in, so that bold, links and
 * lists stay and the editor's ordinary undo can take it back. */
import { place, readEditor, type EditorText } from './editorText';

export interface ImproveTarget {
  /** The text to improve, as it reads in the editor's whole text. */
  text: string;
  /** Where that text sits in the editor's whole text. */
  start: number;
  end: number;
}

/** Where a selection boundary sits in the editor's whole text, or null when
 * the boundary cannot be placed (e.g. outside the editor's text nodes). */
function boundaryOffset(editor: EditorText, container: Node | null, offset: number): number | null {
  if (!container) return null;
  if (container instanceof Text) {
    const found = editor.nodes.find((entry) => entry.node === container);
    return found ? found.start + Math.max(0, Math.min(offset, container.length)) : null;
  }
  if (!(container instanceof HTMLElement)) return null;
  const kids = container.childNodes;
  const index = Math.max(0, Math.min(offset, kids.length));
  // An element boundary sits between child nodes: the nearest text before it,
  // then the nearest text after it.
  for (let i = index - 1; i >= 0; i--) {
    let last: number | null = null;
    for (const entry of editor.nodes) {
      if (kids[i].contains(entry.node)) last = entry.start + entry.node.length;
    }
    if (last !== null) return last;
  }
  for (let i = index; i < kids.length; i++) {
    const found = editor.nodes.find((entry) => kids[i].contains(entry.node));
    if (found) return found.start;
  }
  return null;
}

/** The whole line (paragraph) the caret sits in, in editor coordinates. */
function caretParagraph(editor: EditorText, caret: number): ImproveTarget | null {
  const text = editor.text;
  const before = text.lastIndexOf('\n', Math.max(0, caret - 1));
  const start = before === -1 ? 0 : before + 1;
  let end = text.indexOf('\n', caret);
  if (end === -1) end = text.length;
  const paragraph = text.slice(start, end);
  if (!paragraph.trim()) return null;
  return { text: paragraph, start, end };
}

/** The text to improve: what the person marked, or else the paragraph the
 * caret sits in. Null when there is nothing with words to improve. */
export function improveTarget(root: HTMLElement): ImproveTarget | null {
  const editor = readEditor(root);
  const selection = window.getSelection();
  if (selection && selection.rangeCount > 0) {
    const range = selection.getRangeAt(0);
    if (root.contains(range.commonAncestorContainer) && !range.collapsed) {
      const start = boundaryOffset(editor, range.startContainer, range.startOffset);
      const end = boundaryOffset(editor, range.endContainer, range.endOffset);
      if (start !== null && end !== null && end > start) {
        const text = editor.text.slice(start, end);
        if (text.trim()) return { text, start, end };
      }
      return null;
    }
  }
  const caret = selection && selection.rangeCount > 0
    ? boundaryOffset(editor, selection.getRangeAt(0).startContainer, selection.getRangeAt(0).startOffset)
    : null;
  if (caret === null) return null;
  return caretParagraph(editor, caret);
}

/** The editor's text with ordinary spaces: browsers type a hard space at the edge of a word. */
export function plainText(root: HTMLElement): string {
  return readEditor(root).text.replace(/\u00a0/g, ' ');
}

export interface Splice {
  start: number;
  end: number;
  text: string;
}

/** The words that differ, as splices of `before`, first to last. */
function lineSplices(before: string, after: string, offset: number): Splice[] {
  const a = before.match(/\s+|\S+/g) ?? [];
  const b = after.match(/\s+|\S+/g) ?? [];
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head += 1;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1;
  const from = a.slice(head, a.length - tail);
  const to = b.slice(head, b.length - tail);
  // same[i][j]: how many words the rests from i and from j have in common.
  const same = Array.from({ length: from.length + 1 }, () => new Uint32Array(to.length + 1));
  for (let i = from.length - 1; i >= 0; i -= 1) {
    for (let j = to.length - 1; j >= 0; j -= 1) same[i][j] = from[i] === to[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
  }
  const found: Splice[] = [];
  let at = offset + a.slice(0, head).join('').length;
  let open: Splice | null = null;
  for (let i = 0, j = 0; i < from.length || j < to.length;) {
    if (i < from.length && j < to.length && from[i] === to[j]) {
      at += from[i].length;
      i += 1; j += 1;
      open = null;
      continue;
    }
    if (!open) found.push(open = { start: at, end: at, text: '' });
    if (j >= to.length || (i < from.length && same[i + 1][j] >= same[i][j + 1])) {
      at += from[i].length;
      open.end = at;
      i += 1;
    } else {
      open.text += to[j];
      j += 1;
    }
  }
  return found;
}

/** What has to change to get from one text to the other, line by line where the lines are the same ones. */
export function splices(before: string, after: string): Splice[] {
  const a = before.split('\n');
  const b = after.split('\n');
  if (a.length !== b.length) return lineSplices(before, after, 0);
  let at = 0;
  return a.flatMap((line, index) => {
    const found = lineSplices(line, b[index], at);
    at += line.length + 1;
    return found;
  });
}

/** Makes the editor read `next`, touching nothing but the words that differ. */
export function applyText(root: HTMLElement, next: string): void {
  const selection = window.getSelection();
  if (!selection) return;
  root.focus();
  // From the last to the first, so that the places of the others stay right.
  for (const { start, end, text } of splices(plainText(root), next).reverse()) {
    const editor = readEditor(root);
    const inside = start < end;
    const from = place(editor, start, !inside) ?? place(editor, start, inside);
    const to = inside ? place(editor, end, true) ?? place(editor, end, false) : from;
    if (!from || !to) continue;
    selection.setBaseAndExtent(from.node, from.offset, to.node, to.offset);
    if (!text) document.execCommand('delete', false);
    text.split('\n').forEach((line, index) => {
      if (index > 0) document.execCommand('insertParagraph', false);
      if (line) document.execCommand('insertText', false, line);
    });
  }
}
