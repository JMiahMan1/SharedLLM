/** The text of a rich editor and the way back from a place in it to the page, without changing either. */
import type { Span } from './spelling';

export interface EditorText {
  text: string;
  nodes: { node: Text; start: number }[];
  /** Code, links and quoted parts. */
  protectedSpans: Span[];
}

const PROTECTED = new Set(['CODE', 'PRE', 'A', 'BLOCKQUOTE']);
const BLOCKS = new Set(['P', 'DIV', 'LI', 'UL', 'OL', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'BLOCKQUOTE', 'PRE', 'TABLE', 'TR', 'TD', 'TH', 'BR', 'HR']);

export function readEditor(root: HTMLElement): EditorText {
  let text = '';
  const nodes: EditorText['nodes'] = [];
  const protectedSpans: Span[] = [];
  const walk = (node: Node) => {
    if (node instanceof Text) {
      nodes.push({ node, start: text.length });
      text += node.data;
      return;
    }
    if (!(node instanceof HTMLElement)) return;
    const block = BLOCKS.has(node.tagName);
    // Two paragraphs are two lines: the last word of one is not joined to the first of the next.
    if (block && text && !text.endsWith('\n')) text += '\n';
    const start = text.length;
    node.childNodes.forEach(walk);
    if (PROTECTED.has(node.tagName)) protectedSpans.push({ start, end: text.length });
    if (block && !text.endsWith('\n')) text += '\n';
  };
  root.childNodes.forEach(walk);
  return { text, nodes, protectedSpans };
}

/** The text node and the place in it; `atEnd` prefers the end of a node to the start of the next. */
export function place({ nodes }: EditorText, at: number, atEnd: boolean): { node: Text; offset: number } | null {
  for (const { node, start } of nodes) {
    const offset = at - start;
    if (offset >= 0 && (atEnd ? offset <= node.length && offset > 0 : offset < node.length)) return { node, offset };
  }
  return null;
}

export function rangeOf(editor: EditorText, span: Span): Range | null {
  const from = place(editor, span.start, false);
  const to = place(editor, span.end, true);
  if (!from || !to) return null;
  const range = document.createRange();
  range.setStart(from.node, from.offset);
  range.setEnd(to.node, to.offset);
  return range;
}
