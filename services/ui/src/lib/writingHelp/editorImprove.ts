/** "Improve my text" over a rich editor: pick the marked text or the caret's
 * paragraph, and splice an improved text back in without losing the
 * paragraph's own formatting, so the editor's ordinary undo can take it back. */
import { readEditor, rangeOf, type EditorText } from './editorText';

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
    // Collapsed selection (caret only): fall through to paragraph detection.
  }
  const caret = selection && selection.rangeCount > 0
    ? boundaryOffset(editor, selection.getRangeAt(0).startContainer, selection.getRangeAt(0).startOffset)
    : null;
  if (caret === null) return null;
  return caretParagraph(editor, caret);
}

/** Replace editor text [start, end) with `text` in place. The paragraph keeps
 * its own headings, lists, bold and links, and the editor's ordinary undo
 * (Ctrl+Z) can take the change back. Lines after the first become real
 * paragraphs, so a multi-paragraph splice survives saving. False when the
 * range cannot be placed. */
export function replaceEditorRange(root: HTMLElement, start: number, end: number, text: string): boolean {
  const editor = readEditor(root);
  const range = rangeOf(editor, { start, end });
  const selection = window.getSelection();
  if (!range || !selection) return false;
  selection.removeAllRanges();
  selection.addRange(range);
  // Never splice over text that moved since it was measured.
  if (selection.toString() !== editor.text.slice(start, end)) return false;
  const lines = text.split('\n');
  lines.forEach((line, index) => {
    if (index > 0) document.execCommand('insertParagraph', false);
    if (line) document.execCommand('insertText', false, line);
  });
  return true;
}
