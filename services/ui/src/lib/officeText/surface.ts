/**
 * What a person sees and types in a Word or OpenDocument text, read back from the page.
 *
 * The file itself stays the source: every paragraph, run, link, table cell and picture on the page carries the
 * number of the part of the file it shows (`data-src`, `data-run`, `data-wrap`, `data-atom`, ...). Saving compares
 * what is on the page with what was shown at first and writes only the differences, so whatever the page cannot
 * show or change stays in the file exactly as it was.
 */

/** How text looks. A missing entry means "as its paragraph". Sizes in points, colours as rrggbb. */
export interface Look {
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  strike?: boolean;
  size?: number;
  color?: string;
  font?: string;
}

/** The looks of plain text on the page. The browser writes them out when it joins paragraphs; they mean nothing. */
export type Plain = Pick<Look, 'size' | 'color' | 'font'>;

export interface Piece {
  /** Words, "\n" for a break in the line, or none for a thing that is not text. */
  text: string;
  atom?: number;
  run: number | null;
  wraps: number[];
  href?: string;
  look: Look;
}

export type Align = '' | 'left' | 'center' | 'right' | 'justify';

export interface Paragraph { type: 'paragraph'; src: number | null; level: number; align: Align; pieces: Piece[] }
export interface List { type: 'list'; src: number | null; ordered: boolean; items: { src: number | null; blocks: Block[] }[] }
export interface Table { type: 'table'; src: number; rows: { src: number; cells: { src: number; blocks: Block[] }[] }[] }
export interface Box { type: 'box'; src: number; blocks: Block[] }
export interface Thing { type: 'thing'; src: number }
export type Block = Paragraph | List | Table | Box | Thing;

const BLOCKS = 'p,div,h1,h2,h3,h4,h5,h6,ul,ol,li,table,blockquote,pre,section,article,header,footer,hr,[data-thing]';
const FONT_SIZES = [0, 7.5, 10, 12, 13.5, 18, 24, 36];

const number = (value: string | undefined): number | null => (value === undefined || value === '' ? null : Number(value));

function colour(value: string): string | undefined {
  const hex = /^#([0-9a-f]{6})$/i.exec(value);
  if (hex) return hex[1].toLowerCase();
  const rgb = /^rgba?\((\d+)[, ]+(\d+)[, ]+(\d+)/.exec(value);
  return rgb ? rgb.slice(1, 4).map((part) => Number(part).toString(16).padStart(2, '0')).join('') : undefined;
}

function points(value: string): number | undefined {
  const size = /^([\d.]+)(pt|px)$/.exec(value);
  return size ? Math.round(Number(size[1]) * (size[2] === 'px' ? 0.75 : 1) * 2) / 2 : undefined;
}

export const fontName = (value: string): string => value.split(',')[0].trim().replace(/['"]/g, '');

function lookOf(el: HTMLElement, look: Look, plain: Plain): Look {
  const next = { ...look };
  const tag = el.tagName.toLowerCase();
  if (tag === 'b' || tag === 'strong') next.bold = true;
  if (tag === 'i' || tag === 'em') next.italic = true;
  if (tag === 'u' || tag === 'ins') next.underline = true;
  if (tag === 's' || tag === 'strike' || tag === 'del') next.strike = true;
  const { style } = el;
  if (style.fontWeight) next.bold = style.fontWeight === 'bold' || Number(style.fontWeight) >= 600;
  if (style.fontStyle) next.italic = style.fontStyle === 'italic';
  const line = `${style.textDecoration} ${style.textDecorationLine}`;
  if (line.includes('underline')) next.underline = true;
  if (line.includes('line-through')) next.strike = true;
  const size = tag === 'font' && el.getAttribute('size') ? FONT_SIZES[Number(el.getAttribute('size'))] : points(style.fontSize);
  if (size) next.size = size;
  const color = colour(tag === 'font' && el.getAttribute('color') ? el.getAttribute('color')! : style.color);
  if (color) next.color = color;
  const font = fontName(tag === 'font' && el.getAttribute('face') ? el.getAttribute('face')! : style.fontFamily);
  if (font) next.font = font;
  if (next.size === plain.size) delete next.size;
  if (next.color === plain.color) delete next.color;
  if (next.font === plain.font) delete next.font;
  return next;
}

const same = (a: Piece, b: Piece) => a.run === b.run && a.href === b.href && a.atom === undefined && b.atom === undefined
  && a.wraps.join() === b.wraps.join() && lookKey(a.look) === lookKey(b.look);

export const lookKey = ({ bold, italic, underline, strike, size, color, font }: Look): string =>
  JSON.stringify([bold ?? null, italic ?? null, underline ?? false, strike ?? false, size ?? null, color ?? null, font ?? null]);

/** The words of one paragraph with their looks. */
export function readPieces(nodes: Node[], plain: Plain): Piece[] {
  const pieces: Piece[] = [];
  const add = (piece: Piece) => {
    const last = pieces.at(-1);
    if (last && same(last, piece)) last.text += piece.text;
    else pieces.push(piece);
  };
  const walk = (node: Node, now: Omit<Piece, 'text'>) => {
    if (node.nodeType === Node.TEXT_NODE) {
      // A line end inside text nodes is only layout of pasted HTML; real breaks are elements.
      const text = (node.textContent ?? '').replace(/[\r\n]+/g, ' ').replace(/\u200b/g, '');
      if (text) add({ ...now, text });
      return;
    }
    if (!(node instanceof HTMLElement)) return;
    const { atom, run, wrap } = node.dataset;
    if (atom !== undefined) {
      pieces.push({ ...now, text: '', atom: Number(atom) });
      return;
    }
    const tag = node.tagName.toLowerCase();
    if (tag === 'br') {
      add({ ...now, text: '\n' });
      return;
    }
    if (tag === 'style' || tag === 'script' || tag === 'title') return;
    const next = { ...now, look: lookOf(node, now.look, plain) };
    if (run !== undefined) next.run = Number(run);
    if (wrap !== undefined) next.wraps = [...now.wraps, Number(wrap)];
    else if (tag === 'a' && /^(https?:|mailto:|tel:)/i.test(node.getAttribute('href') ?? '')) next.href = node.getAttribute('href')!;
    node.childNodes.forEach((child) => walk(child, next));
  };
  nodes.forEach((node) => walk(node, { run: null, wraps: [], look: {} }));
  // The browser keeps an empty line open with one last <br>; it is not part of the text.
  const last = pieces.at(-1);
  if (last?.text.endsWith('\n')) {
    last.text = last.text.slice(0, -1);
    if (!last.text) pieces.pop();
  }
  return pieces;
}

const isBlock = (node: Node): node is HTMLElement => node instanceof HTMLElement
  && node.dataset.atom === undefined && (node.matches(BLOCKS) || node.querySelector(BLOCKS) !== null);

/** Everything on the page, in order. `paragraphOf` finds the paragraph of a run, for when the browser made a new element. */
export function readBlocks(root: Node, plain: Plain, paragraphOf: (run: number) => number | undefined): Block[] {
  const blocks: Block[] = [];
  let loose: Node[] = [];
  const paragraph = (el: HTMLElement | null, nodes: Node[]) => {
    let src = number(el?.dataset.src);
    if (src === null) {
      const runs = nodes.flatMap((node) => (node instanceof HTMLElement ? [node, ...node.querySelectorAll<HTMLElement>('[data-run]')] : []));
      const first = runs.find((run) => run.dataset.run !== undefined);
      if (first) src = paragraphOf(Number(first.dataset.run)) ?? null;
    }
    const wanted = el?.style.textAlign || el?.getAttribute('align') || '';
    const align = (wanted === 'start' ? 'left' : wanted === 'end' ? 'right' : wanted) as Align;
    blocks.push({
      type: 'paragraph', src, align, level: Number(/^H([1-6])$/.exec(el?.tagName ?? '')?.[1] ?? 0), pieces: readPieces(nodes, plain),
    });
  };
  const flush = () => {
    if (loose.some((node) => node.nodeName === 'BR' || node.textContent?.trim() || (node instanceof HTMLElement && node.querySelector('[data-atom]')))) paragraph(null, loose);
    loose = [];
  };
  const inside = (el: Node) => readBlocks(el, plain, paragraphOf);
  root.childNodes.forEach((node) => {
    if (!isBlock(node)) {
      loose.push(node);
      return;
    }
    flush();
    const tag = node.tagName.toLowerCase();
    if (node.dataset.thing !== undefined) blocks.push({ type: 'thing', src: Number(node.dataset.thing) });
    else if (tag === 'table' && node.dataset.table !== undefined) {
      blocks.push({
        type: 'table', src: Number(node.dataset.table),
        rows: [...node.querySelectorAll<HTMLElement>('tr')].filter((row) => row.closest('table') === node && row.dataset.row !== undefined).map((row) => ({
          src: Number(row.dataset.row),
          cells: [...row.children].filter((cell) => (cell as HTMLElement).dataset.box !== undefined)
            .map((cell) => ({ src: Number((cell as HTMLElement).dataset.box), blocks: inside(cell) })),
        })),
      });
    } else if (tag === 'ul' || tag === 'ol') {
      const items: List['items'] = [];
      node.childNodes.forEach((item) => {
        // Some browsers put an inner list next to its item instead of into it.
        if (item.nodeName === 'LI') items.push({ src: number((item as HTMLElement).dataset.box), blocks: inside(item) });
        else if (isBlock(item)) {
          const holder = document.createElement('div');
          holder.append(item.cloneNode(true));
          const inner = inside(holder);
          if (items.length) items.at(-1)!.blocks.push(...inner);
          else items.push({ src: null, blocks: inner });
        }
      });
      blocks.push({ type: 'list', src: number(node.dataset.list), ordered: tag === 'ol', items });
    } else if (node.dataset.box !== undefined) blocks.push({ type: 'box', src: Number(node.dataset.box), blocks: inside(node) });
    else if ([...node.childNodes].some(isBlock)) blocks.push(...inside(node));
    else if (tag !== 'hr') paragraph(node, [...node.childNodes]);
  });
  flush();
  return blocks;
}

/** What changed between the look at first and now: a value to write, or null to take the text's own setting away. */
export function lookChanges(shown: Look, now: Look): { [K in keyof Look]?: Look[K] | null } {
  const changes: { [K in keyof Look]?: Look[K] | null } = {};
  for (const name of ['bold', 'italic', 'underline', 'strike'] as const) {
    if ((shown[name] ?? null) !== (now[name] ?? null)) changes[name] = now[name] ?? !shown[name];
  }
  if (shown.size !== now.size) changes.size = now.size ?? null;
  if (shown.color !== now.color) changes.color = now.color ?? null;
  if (shown.font !== now.font) changes.font = now.font ?? null;
  return changes;
}

/** Styles for a look, leaving out what is the same as around it. */
export function lookCss(look: Look, around: Look = {}): string {
  const css: string[] = [];
  if (Boolean(look.bold) !== Boolean(around.bold)) css.push(`font-weight: ${look.bold ? 'bold' : 'normal'}`);
  if (Boolean(look.italic) !== Boolean(around.italic)) css.push(`font-style: ${look.italic ? 'italic' : 'normal'}`);
  const lines = [look.underline && 'underline', look.strike && 'line-through'].filter(Boolean);
  if (lines.length) css.push(`text-decoration: ${lines.join(' ')}`);
  if (look.size && look.size !== around.size) css.push(`font-size: ${look.size}pt`);
  if (look.color && look.color !== around.color) css.push(`color: #${look.color}`);
  if (look.font && look.font !== around.font) css.push(`font-family: '${look.font.replace(/['"\\;]/g, '')}', serif`);
  return css.join('; ');
}

/** Take the parts back into a part of the file; anything the page did not show stays next to what it followed. */
export function putBlocks(container: Element, items: Element[], isShown: (el: Element) => boolean, isLast: (el: Element) => boolean) {
  const before: Node[] = [];
  const after = new Map<Element, Node[]>();
  const end: Node[] = [];
  let previous: Element | null = null;
  for (const child of [...container.childNodes]) {
    if (child.nodeType === Node.ELEMENT_NODE && isShown(child as Element)) previous = child as Element;
    else if (child.nodeType === Node.ELEMENT_NODE && isLast(child as Element)) end.push(child);
    else if (previous) after.set(previous, [...(after.get(previous) ?? []), child]);
    else before.push(child);
  }
  const kept = new Set(items);
  const orphans = [...after].filter(([el]) => !kept.has(el)).flatMap(([, nodes]) => nodes);
  container.replaceChildren(...before, ...items.flatMap((item) => [item as Node, ...(after.get(item) ?? [])]), ...orphans, ...end);
}

/** A thing in the text that is not words: shown by a label or picture, never by letters of its own. */
export function atomElement(index: number, label: string | null, picture?: { url: string; width?: number }): HTMLElement {
  const el = document.createElement('span');
  el.dataset.atom = String(index);
  el.contentEditable = 'false';
  if (picture) {
    const img = document.createElement('img');
    img.src = picture.url;
    img.alt = label ?? '';
    if (picture.width) img.style.width = `${picture.width}px`;
    el.append(img);
  } else if (label) el.dataset.label = label;
  else el.hidden = true;
  return el;
}

/** One opened file: the page to show and the way back into the file. */
export interface OpenedText {
  root: HTMLElement;
  editable: boolean;
  kind: string;
  plain: Plain;
  /** The changed parts of the file, by name. */
  save: (root: HTMLElement) => Record<string, string>;
  /** Give the memory of the pictures back. */
  close: () => void;
}
