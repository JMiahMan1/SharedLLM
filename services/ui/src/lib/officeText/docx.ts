import type JSZip from 'jszip';
import {
  atomElement, fontName, lookChanges, lookCss, lookKey, putBlocks, readBlocks,
  type Align, type Block, type Look, type OpenedText, type Paragraph, type Piece, type Plain,
} from './surface';

const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const RELS = 'http://schemas.openxmlformats.org/package/2006/relationships';
const TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types';
const BODY = 'word/document.xml';
const HEADING_SIZES = [16, 14, 13, 12, 11, 11];

// Word refuses or repairs a file whose settings stand in another order than this.
const RUN_ORDER = 'rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof snapToGrid vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd fitText vertAlign rtl cs em lang eastAsianLayout specVanish oMath rPrChange'.split(' ');
const PARAGRAPH_ORDER = 'pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange'.split(' ');

const kids = (el: Element | null | undefined, local?: string): Element[] =>
  [...(el?.children ?? [])].filter((child) => child.namespaceURI === W && (!local || child.localName === local));
const kid = (el: Element | null | undefined, local: string): Element | undefined => kids(el, local)[0];
const val = (el: Element | undefined, name = 'val'): string | null => el?.getAttributeNS(W, name) ?? null;
const on = (el: Element | undefined): boolean | undefined => (el ? !['0', 'false', 'off', 'none'].includes(val(el) ?? '1') : undefined);
const all = (doc: Document | null, local: string): Element[] => [...(doc?.getElementsByTagNameNS(W, local) ?? [])];

function make(doc: Document, local: string, values: Record<string, string> = {}): Element {
  const el = doc.createElementNS(W, `w:${local}`);
  for (const [name, value] of Object.entries(values)) el.setAttributeNS(W, `w:${name}`, value);
  return el;
}

/** Put a setting at its place, in place of an older one. */
function set(parent: Element, order: string[], el: Element) {
  kids(parent, el.localName).forEach((old) => old.remove());
  const place = order.indexOf(el.localName);
  parent.insertBefore(el, kids(parent).find((other) => order.indexOf(other.localName) > place) ?? null);
}
const unset = (parent: Element, ...names: string[]) => names.forEach((name) => kids(parent, name).forEach((el) => el.remove()));

const read = async (zip: JSZip, name: string): Promise<Document | null> => {
  const text = await zip.file(name)?.async('string');
  return text ? new DOMParser().parseFromString(text, 'text/xml') : null;
};

function directLook(rPr: Element | undefined): Look {
  const look: Look = {};
  const put = <K extends keyof Look>(name: K, value: Look[K] | undefined) => { if (value !== undefined) look[name] = value; };
  put('bold', on(kid(rPr, 'b')));
  put('italic', on(kid(rPr, 'i')));
  put('strike', on(kid(rPr, 'strike')));
  put('underline', on(kid(rPr, 'u')));
  const size = Number(val(kid(rPr, 'sz')));
  if (size) look.size = size / 2;
  const color = val(kid(rPr, 'color'));
  if (color && /^[0-9a-f]{6}$/i.test(color)) look.color = color.toLowerCase();
  const font = val(kid(rPr, 'rFonts'), 'ascii');
  if (font) look.font = fontName(font);
  return look;
}

function writeLook(rPr: Element, changes: ReturnType<typeof lookChanges>) {
  const doc = rPr.ownerDocument;
  const put = (local: string, values: Record<string, string>) => set(rPr, RUN_ORDER, make(doc, local, values));
  for (const [name, local] of [['bold', 'b'], ['italic', 'i'], ['strike', 'strike']] as const) {
    if (typeof changes[name] === 'boolean') put(local, changes[name] ? {} : { val: '0' });
  }
  if (typeof changes.underline === 'boolean') put('u', { val: changes.underline ? 'single' : 'none' });
  if (changes.size) {
    put('sz', { val: String(Math.round(changes.size * 2)) });
    put('szCs', { val: String(Math.round(changes.size * 2)) });
  } else if (changes.size === null) unset(rPr, 'sz', 'szCs');
  if (changes.color) put('color', { val: changes.color.toUpperCase() });
  else if (changes.color === null) unset(rPr, 'color');
  if (changes.font) put('rFonts', { ascii: changes.font, hAnsi: changes.font, cs: changes.font });
  else if (changes.font === null) unset(rPr, 'rFonts');
}

/** A field, such as a page number, needs its begin and its end. Half of one makes Word report a broken file. */
function mendFields(body: Element) {
  const open: Element[][] = [];
  const lost: Element[] = [];
  for (const el of [...body.getElementsByTagNameNS(W, '*')]) {
    if (el.localName === 'instrText' && !open.length) lost.push(el);
    if (el.localName === 'instrText') open.at(-1)?.push(el);
    if (el.localName !== 'fldChar') continue;
    const type = val(el, 'fldCharType');
    if (type === 'begin') open.push([el]);
    else if (!open.length) lost.push(el);
    else if (type === 'end') open.pop();
    else open.at(-1)!.push(el);
  }
  [...lost, ...open.flat()].forEach((el) => el.remove());
}

export async function openDocx(zip: JSZip): Promise<OpenedText> {
  const original = await read(zip, BODY);
  const body = original?.getElementsByTagNameNS(W, 'body')[0];
  if (!original || !body) throw new Error('this is not a Word document');
  const [styles, numbering, relations] = await Promise.all([
    read(zip, 'word/styles.xml'), read(zip, 'word/numbering.xml'), read(zip, 'word/_rels/document.xml.rels')]);

  // --- What the styles say -------------------------------------------------
  const styleById = new Map(all(styles, 'style').map((style) => [val(style, 'styleId') ?? '', style]));
  const chain = (id: string | null): Element[] => {
    const found: Element[] = [];
    for (let style = styleById.get(id ?? ''); style && !found.includes(style); style = styleById.get(val(kid(style, 'basedOn')) ?? '')) found.unshift(style);
    return found;
  };
  const normal = all(styles, 'style').find((style) => val(style, 'type') === 'paragraph' && ['1', 'true'].includes(val(style, 'default') ?? ''));
  const normalId = val(normal, 'styleId');
  const styleLook = (id: string | null): Look => Object.assign({}, ...chain(id).map((style) => directLook(kid(style, 'rPr'))));
  const defaults = directLook(kid(kid(all(styles, 'docDefaults')[0], 'rPrDefault'), 'rPr'));
  const plainLook: Look = { size: 10, ...defaults, ...styleLook(normalId) };
  const plain: Plain = { size: plainLook.size, color: plainLook.color, font: plainLook.font };
  const styleOf = (p: Element) => val(kid(kid(p, 'pPr'), 'pStyle')) ?? normalId;
  const paragraphLook = (p: Element): Look => ({ ...plainLook, ...styleLook(styleOf(p)) });
  const levelOfStyle = (id: string | null): number => {
    for (const style of chain(id).reverse()) {
      const named = /^heading ([1-6])$/i.exec(val(kid(style, 'name')) ?? '');
      if (named) return Number(named[1]);
      const outline = val(kid(kid(style, 'pPr'), 'outlineLvl'));
      if (outline !== null) return Number(outline) < 6 ? Number(outline) + 1 : 0;
    }
    // A file without its styles still names them.
    return styles ? 0 : Number(/^Heading([1-6])$/.exec(id ?? '')?.[1] ?? 0);
  };
  const levelOf = (p: Element): number => {
    const outline = val(kid(kid(p, 'pPr'), 'outlineLvl'));
    return outline !== null ? (Number(outline) < 6 ? Number(outline) + 1 : 0) : levelOfStyle(styleOf(p));
  };
  const fromStyles = (p: Element, name: string): Element | undefined =>
    kid(kid(p, 'pPr'), name) ?? chain(styleOf(p)).reverse().map((style) => kid(kid(style, 'pPr'), name)).find(Boolean);
  const alignOf = (p: Element): Align => {
    const jc = val(fromStyles(p, 'jc'));
    return ({ center: 'center', right: 'right', end: 'right', both: 'justify', distribute: 'justify' } as Record<string, Align>)[jc ?? ''] ?? '';
  };

  // --- Lists ---------------------------------------------------------------
  const listOf = (p: Element): { id: string; depth: number; ordered: boolean } | null => {
    const numPr = fromStyles(p, 'numPr');
    const id = val(kid(numPr, 'numId'));
    if (!id || id === '0') return null;
    const depth = Number(val(kid(numPr, 'ilvl')) ?? 0);
    const num = all(numbering, 'num').find((one) => val(one, 'numId') === id);
    const kind = all(numbering, 'abstractNum').find((one) => val(one, 'abstractNumId') === val(kid(num, 'abstractNumId')));
    const format = val(kid(kids(kind, 'lvl').find((level) => Number(val(level, 'ilvl')) === depth), 'numFmt'));
    return { id, depth, ordered: format !== null && format !== 'bullet' && format !== 'none' };
  };

  // --- Pictures ------------------------------------------------------------
  const targets = new Map([...(relations?.getElementsByTagNameNS(RELS, 'Relationship') ?? [])]
    .map((one) => [one.getAttribute('Id') ?? '', { to: one.getAttribute('Target') ?? '', outside: one.getAttribute('TargetMode') === 'External' }]));
  const urls = new Map<string, string>();
  for (const blip of [...original.getElementsByTagName('*')].filter((el) => el.localName === 'blip')) {
    const id = blip.getAttributeNS(R, 'embed') ?? '';
    const target = targets.get(id);
    const file = target && !target.outside && zip.file(target.to.startsWith('/') ? target.to.slice(1) : `word/${target.to}`);
    const type = /\.(png|jpe?g|gif|webp|bmp)$/i.exec(target?.to ?? '')?.[1].toLowerCase().replace('jpg', 'jpeg');
    if (file && type && !urls.has(id)) urls.set(id, URL.createObjectURL(new Blob([await file.async('arraybuffer')], { type: `image/${type}` })));
  }

  // --- The page ------------------------------------------------------------
  const parts: Element[] = [];
  const atoms: { el: Element; inRun: boolean }[] = [];
  const keep = (el: Element) => parts.push(el) - 1;
  const paragraphOfRun = new Map<number, number>();
  const atom = (el: Element, inRun: boolean, label: string | null, picture?: { url: string; width?: number }) =>
    atomElement(atoms.push({ el, inRun }) - 1, label, picture);

  const showRun = (r: Element, around: Look): HTMLElement => {
    const span = document.createElement('span');
    span.dataset.run = String(keep(r));
    const rPr = kid(r, 'rPr');
    span.style.cssText = lookCss({ ...around, ...styleLook(val(kid(rPr, 'rStyle'))), ...directLook(rPr) }, { ...around, underline: false, strike: false });
    for (const child of [...r.children]) {
      const { localName: name } = child;
      if (name === 'rPr') continue;
      if (name === 't') span.append(child.textContent ?? '');
      else if (name === 'tab') span.append('\t');
      else if (name === 'noBreakHyphen') span.append('\u2011');
      else if (name === 'br' && !['page', 'column'].includes(val(child, 'type') ?? '')) span.append(document.createElement('br'));
      else if (name === 'cr') span.append(document.createElement('br'));
      else if (name === 'br') span.append(atom(child, true, 'Page break'));
      else if (name === 'drawing' || name === 'pict' || name === 'object' || name === 'AlternateContent') {
        const inner = [...child.getElementsByTagName('*')];
        const url = urls.get(inner.find((el) => el.localName === 'blip')?.getAttributeNS(R, 'embed') ?? '');
        const wide = Number(inner.find((el) => el.localName === 'extent')?.getAttribute('cx') ?? 0);
        span.append(atom(child, true, url ? 'Picture' : inner.some((el) => el.localName === 'txbxContent') ? 'Text box' : 'Picture',
          url ? { url, width: Math.round(wide / 9525) || undefined } : undefined));
      } else {
        const labels: Record<string, string> = { footnoteReference: 'Footnote', endnoteReference: 'Endnote', commentReference: 'Comment', sym: 'Symbol' };
        span.append(atom(child, true, labels[name] ?? null));
      }
    }
    return span;
  };

  const showInline = (parent: HTMLElement, from: Element, around: Look) => {
    for (const child of [...from.children]) {
      const { localName: name } = child;
      if (name === 'pPr' || name === 'sdtPr' || name === 'sdtEndPr') continue;
      if (child.namespaceURI === W && name === 'r') parent.append(showRun(child, around));
      else if (child.namespaceURI === W && ['hyperlink', 'ins', 'smartTag', 'fldSimple', 'sdt', 'moveTo'].includes(name)) {
        const wrap = document.createElement(name === 'hyperlink' ? 'a' : 'span');
        wrap.dataset.wrap = String(keep(child));
        const target = targets.get(child.getAttributeNS(R, 'id') ?? '');
        if (name === 'hyperlink' && target && /^(https?:|mailto:)/i.test(target.to)) wrap.setAttribute('href', target.to);
        showInline(wrap, name === 'sdt' ? kid(child, 'sdtContent') ?? child : child, around);
        parent.append(wrap);
      } else parent.append(atom(child, false, name === 'oMath' || name === 'oMathPara' ? 'Formula' : null));
    }
  };

  const showParagraph = (p: Element): HTMLElement => {
    const level = levelOf(p);
    const el = document.createElement(level ? `h${level}` : 'p');
    const src = keep(p);
    el.dataset.src = String(src);
    const look = paragraphLook(p);
    el.style.cssText = lookCss({ ...look, underline: false, strike: false }, level ? { bold: true, size: undefined } : plainLook);
    const align = alignOf(p);
    if (align) el.style.textAlign = align;
    const first = parts.length;
    showInline(el, p, look);
    for (let index = first; index < parts.length; index += 1) paragraphOfRun.set(index, src);
    // Keeps an empty line, or an empty last line, open to the cursor.
    const last = el.querySelectorAll('br');
    if (!el.textContent && !el.querySelector('img,[data-label]')) el.append(document.createElement('br'));
    else if (last.length && !last[last.length - 1].nextSibling && !last[last.length - 1].parentElement?.nextSibling) el.append(document.createElement('br'));
    return el;
  };

  const showBlocks = (into: HTMLElement, from: Element) => {
    // Lists in Word are only paragraphs with a number; those that follow each other are shown as one list.
    let lists: { el: HTMLElement; id: string }[] = [];
    for (const child of [...from.children]) {
      const { localName: name } = child;
      const list = name === 'p' && !levelOf(child) ? listOf(child) : null;
      if (list) {
        if (lists.length && lists[0].id !== list.id) lists = [];
        lists = lists.slice(0, list.depth + 1);
        while (lists.length <= list.depth) {
          const el = document.createElement(list.ordered ? 'ol' : 'ul');
          (lists.at(-1)?.el.lastElementChild ?? lists.at(-1)?.el ?? into).append(el);
          lists.push({ el, id: list.id });
          if (lists.length <= list.depth) el.append(document.createElement('li'));
        }
        const item = document.createElement('li');
        item.append(showParagraph(child));
        lists.at(-1)!.el.append(item);
        continue;
      }
      if (name === 'p' || name === 'tbl' || name === 'sdt' || name === 'altChunk') lists = [];
      if (name === 'p') into.append(showParagraph(child));
      else if (name === 'tbl') {
        const table = document.createElement('table');
        table.dataset.table = String(keep(child));
        for (const tr of kids(child, 'tr')) {
          const row = document.createElement('tr');
          row.dataset.row = String(keep(tr));
          for (const tc of kids(tr, 'tc')) {
            const cell = document.createElement('td');
            cell.dataset.box = String(keep(tc));
            cell.colSpan = Number(val(kid(kid(tc, 'tcPr'), 'gridSpan')) ?? 1) || 1;
            showBlocks(cell, tc);
            row.append(cell);
          }
          table.append(row);
        }
        into.append(table);
      } else if (name === 'sdt' && kid(child, 'sdtContent')) {
        const box = document.createElement('div');
        box.dataset.box = String(keep(kid(child, 'sdtContent')!));
        showBlocks(box, kid(child, 'sdtContent')!);
        into.append(box);
      }
    }
  };
  const root = document.createElement('div');
  showBlocks(root, body);

  // --- What was shown at first, to know later what changed -------------------
  const paragraphOf = (run: number) => paragraphOfRun.get(run);
  const looks = new Map<number | null, Look>([[null, {}]]);
  const first = new Map<number, Paragraph & { ordered: boolean | null }>();
  const remember = (blocks: Block[], ordered: boolean | null) => blocks.forEach((block) => {
    if (block.type === 'list') block.items.forEach((item) => remember(item.blocks, block.ordered));
    else if (block.type === 'table') block.rows.forEach((row) => row.cells.forEach((cell) => remember(cell.blocks, null)));
    else if (block.type === 'box') remember(block.blocks, null);
    else if (block.type === 'paragraph' && block.src !== null) {
      first.set(block.src, { ...block, ordered });
      block.pieces.forEach((piece) => { if (piece.run !== null && !looks.has(piece.run)) looks.set(piece.run, piece.look); });
    }
  });
  remember(readBlocks(root, plain, paragraphOf), null);

  const save = (page: HTMLElement): Record<string, string> => {
    const out = original.cloneNode(true) as Document;
    const from = [...original.getElementsByTagName('*')];
    const to = [...out.getElementsByTagName('*')];
    const twin = new Map(from.map((el, index) => [el, to[index]]));
    const part = (index: number) => twin.get(parts[index])!;
    const newStyles = styles?.cloneNode(true) as Document | undefined;
    let newNumbering = numbering?.cloneNode(true) as Document | undefined;
    const changed: Record<string, string> = {};
    const text = (doc: Document) => new XMLSerializer().serializeToString(doc);

    const headingStyle = (level: number): string | null => {
      if (!newStyles) return null;
      const found = all(newStyles, 'style').find((style) => (val(kid(style, 'name')) ?? '').toLowerCase() === `heading ${level}`);
      if (found) return val(found, 'styleId');
      const style = make(newStyles, 'style', { type: 'paragraph', styleId: `Heading${level}` });
      const pPr = make(newStyles, 'pPr');
      pPr.append(make(newStyles, 'keepNext'), make(newStyles, 'spacing', { before: '240', after: '60' }), make(newStyles, 'outlineLvl', { val: String(level - 1) }));
      const rPr = make(newStyles, 'rPr');
      rPr.append(make(newStyles, 'b'), make(newStyles, 'sz', { val: String(HEADING_SIZES[level - 1] * 2) }));
      style.append(make(newStyles, 'name', { val: `heading ${level}` }), ...(normalId ? [make(newStyles, 'basedOn', { val: normalId }), make(newStyles, 'next', { val: normalId })] : []),
        make(newStyles, 'qFormat'), pPr, rPr);
      newStyles.documentElement.append(style);
      changed['word/styles.xml'] = text(newStyles);
      return `Heading${level}`;
    };

    const made = new Map<boolean, string>();
    const newList = (ordered: boolean): string => {
      if (made.has(ordered)) return made.get(ordered)!;
      newNumbering ??= new DOMParser().parseFromString(`<w:numbering xmlns:w="${W}"/>`, 'text/xml');
      const doc = newNumbering;
      const free = (local: string, name: string) => String(Math.max(0, ...all(doc, local).map((one) => Number(val(one, name)))) + 1);
      const kind = free('abstractNum', 'abstractNumId');
      const id = free('num', 'numId');
      const abstract = make(doc, 'abstractNum', { abstractNumId: kind });
      abstract.append(make(doc, 'multiLevelType', { val: 'hybridMultilevel' }));
      for (let depth = 0; depth < 9; depth += 1) {
        const level = make(doc, 'lvl', { ilvl: String(depth) });
        const pPr = make(doc, 'pPr');
        pPr.append(make(doc, 'ind', { left: String(720 * (depth + 1)), hanging: '360' }));
        level.append(make(doc, 'start', { val: '1' }), make(doc, 'numFmt', { val: ordered ? 'decimal' : 'bullet' }),
          make(doc, 'lvlText', { val: ordered ? `%${depth + 1}.` : '\u2022' }), make(doc, 'lvlJc', { val: 'left' }), pPr);
        abstract.append(level);
      }
      doc.documentElement.insertBefore(abstract, all(doc, 'num')[0] ?? null);
      const num = make(doc, 'num', { numId: id });
      num.append(make(doc, 'abstractNumId', { val: kind }));
      doc.documentElement.insertBefore(num, all(doc, 'num').at(-1)?.nextSibling ?? null);
      changed['word/numbering.xml'] = text(doc);
      made.set(ordered, id);
      return id;
    };

    const writePieces = (p: Element, pieces: Piece[]) => {
      const mark = kid(kid(p, 'pPr'), 'rPr');
      kids(p).filter((el) => el.localName !== 'pPr').forEach((el) => el.remove());
      [...p.children].filter((el) => el.namespaceURI !== W).forEach((el) => el.remove());
      let open: { key: string; into: Element } = { key: '', into: p };
      let last = null as { key: string; run: Element } | null;
      for (const piece of pieces) {
        const key = JSON.stringify([piece.wraps, piece.href ?? '']);
        if (key !== open.key) {
          let into = p;
          for (const wrap of piece.wraps) {
            const copy = part(wrap).cloneNode(false) as Element;
            into.append(copy);
            into = copy;
            if (copy.localName === 'sdt') {
              kids(parts[wrap]).filter((el) => el.localName !== 'sdtContent').forEach((el) => copy.append(out.importNode(el, true)));
              into = make(out, 'sdtContent');
              copy.append(into);
            }
          }
          if (piece.href) {
            const link = make(out, 'fldSimple', { instr: ` HYPERLINK "${piece.href.replace(/["\\]/g, encodeURIComponent)}" ` });
            into.append(link);
            into = link;
          }
          open = { key, into };
          last = null;
        }
        const thing = piece.atom === undefined ? null : atoms[piece.atom];
        if (thing && !thing.inRun) {
          open.into.append(out.importNode(thing.el, true));
          last = null;
          continue;
        }
        const runKey = `${piece.run} ${lookKey(piece.look)}`;
        if (last?.key !== runKey) {
          const run = piece.run === null ? make(out, 'r') : part(piece.run).cloneNode(false) as Element;
          const own = piece.run === null ? mark : kid(parts[piece.run], 'rPr');
          const rPr = own ? out.importNode(own, true) : make(out, 'rPr');
          unset(rPr, 'ins', 'del', 'moveFrom', 'moveTo');
          writeLook(rPr, lookChanges(looks.get(piece.run) ?? {}, piece.look));
          if (rPr.children.length || (own && piece.run !== null)) run.append(rPr);
          open.into.append(run);
          last = { key: runKey, run };
        }
        if (thing) last.run.append(out.importNode(thing.el, true));
        else for (const bit of piece.text.split(/([\n\t])/)) {
          if (bit === '\n') last.run.append(make(out, 'br'));
          else if (bit === '\t') last.run.append(make(out, 'tab'));
          else if (bit) {
            const t = make(out, 't');
            // eslint-disable-next-line no-control-regex -- not allowed in XML
            t.textContent = bit.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '');
            if (bit.trim() !== bit) t.setAttribute('xml:space', 'preserve');
            last.run.append(t);
          }
        }
      }
    };

    const used = new Set<number>();
    const writeParagraph = (block: Paragraph, list: { ordered: boolean; depth: number; id: () => string } | null): Element => {
      const before = block.src === null ? undefined : first.get(block.src);
      const again = block.src === null || used.has(block.src);
      if (block.src !== null) used.add(block.src);
      const p = again ? make(out, 'p') : part(block.src!);
      if (again && block.src !== null) {
        const pPr = kid(parts[block.src], 'pPr');
        if (pPr) {
          p.append(out.importNode(pPr, true));
          unset(kid(p, 'pPr')!, 'sectPr');
        }
      }
      if (again || JSON.stringify(before!.pieces) !== JSON.stringify(block.pieces)) writePieces(p, block.pieces);

      const settings = () => {
        const pPr = kid(p, 'pPr') ?? make(out, 'pPr');
        if (!pPr.parentNode) p.prepend(pPr);
        return pPr;
      };
      // A line typed after a heading is not one more heading.
      if ((before?.level ?? 0) !== block.level) {
        unset(settings(), 'outlineLvl', 'pStyle');
        const style = block.level ? headingStyle(block.level) : null;
        if (style) set(settings(), PARAGRAPH_ORDER, make(out, 'pStyle', { val: style }));
        else if (block.level) set(settings(), PARAGRAPH_ORDER, make(out, 'outlineLvl', { val: String(block.level - 1) }));
      }
      if ((before?.align ?? '') !== block.align) {
        const names: Record<string, string> = { center: 'center', right: 'right', justify: 'both' };
        set(settings(), PARAGRAPH_ORDER, make(out, 'jc', { val: names[block.align] ?? 'left' }));
      }
      if ((before?.ordered ?? null) !== (list?.ordered ?? null)) {
        if (list || (before && fromStyles(parts[block.src!], 'numPr') !== undefined)) {
          const numPr = make(out, 'numPr');
          numPr.append(make(out, 'ilvl', { val: String(list?.depth ?? 0) }), make(out, 'numId', { val: list ? list.id() : '0' }));
          set(settings(), PARAGRAPH_ORDER, numPr);
        }
      }
      return p;
    };

    const isShown = (el: Element) => el.namespaceURI === W && (['p', 'tbl'].includes(el.localName) || (el.localName === 'sdt' && Boolean(kid(el, 'sdtContent'))));
    const isLast = (el: Element) => el.localName === 'sectPr';
    const fill = (container: Element, blocks: Block[]) => putBlocks(container, write(blocks, null, 0), isShown, isLast);
    const write = (blocks: Block[], list: { ordered: boolean; id: () => string } | null, depth: number): Element[] => blocks.flatMap((block): Element[] => {
      if (block.type === 'paragraph') return [writeParagraph(block, list && { ...list, depth: depth - 1 })];
      if (block.type === 'list') {
        // New points join the list they stand in.
        const inside = (items: typeof block.items): Paragraph[] => items.flatMap((item) => item.blocks.filter((one): one is Paragraph => one.type === 'paragraph'));
        const near = inside(block.items).map((one) => one.src !== null && first.get(one.src)?.ordered === block.ordered ? listOf(parts[one.src])?.id : undefined).find(Boolean);
        const id = () => near ?? (list?.ordered === block.ordered ? list.id() : newList(block.ordered));
        return block.items.flatMap((item) => write(item.blocks, { ordered: block.ordered, id }, depth + 1));
      }
      if (block.type === 'table') {
        const table = part(block.src);
        const rows = new Map(block.rows.map((row) => [part(row.src), row]));
        for (const tr of kids(table, 'tr')) {
          const row = rows.get(tr);
          if (!row) tr.remove();
          else row.cells.forEach((cell) => {
            const tc = part(cell.src);
            fill(tc, cell.blocks);
            // Word wants every cell to end with a paragraph.
            if (kids(tc).at(-1)?.localName !== 'p') tc.append(make(out, 'p'));
          });
        }
        return block.rows.length ? [table] : [];
      }
      if (block.type === 'box') {
        fill(part(block.src), block.blocks);
        return [part(block.src).parentElement!];
      }
      return [];
    });
    const newBody = out.getElementsByTagNameNS(W, 'body')[0];
    fill(newBody, readBlocks(page, plain, paragraphOf));
    mendFields(newBody);
    changed[BODY] = text(out);
    return changed;
  };

  return { root, editable: true, kind: 'Word document', plain, save, close: () => urls.forEach((url) => URL.revokeObjectURL(url)) };
}

/** A part that the file did not have before must also be named in its two lists. */
export async function announceNewParts(zip: JSZip, changed: Record<string, string>): Promise<Record<string, string>> {
  if (!changed['word/numbering.xml'] || zip.file('word/numbering.xml')) return changed;
  const types = await read(zip, '[Content_Types].xml');
  const relations = await read(zip, 'word/_rels/document.xml.rels')
    ?? new DOMParser().parseFromString(`<Relationships xmlns="${RELS}"/>`, 'text/xml');
  if (!types) return changed;
  const named = types.createElementNS(TYPES, 'Override');
  named.setAttribute('PartName', '/word/numbering.xml');
  named.setAttribute('ContentType', 'application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml');
  types.documentElement.append(named);
  const relation = relations.createElementNS(RELS, 'Relationship');
  relation.setAttribute('Id', 'rIdLists');
  relation.setAttribute('Type', `${R}/numbering`);
  relation.setAttribute('Target', 'numbering.xml');
  relations.documentElement.append(relation);
  const text = (doc: Document) => new XMLSerializer().serializeToString(doc);
  return { ...changed, '[Content_Types].xml': text(types), 'word/_rels/document.xml.rels': text(relations) };
}
