import type JSZip from 'jszip';
import {
  atomElement, fontName, lookChanges, lookCss, lookKey, putBlocks, readBlocks,
  type Align, type Block, type Look, type OpenedText, type Paragraph, type Piece, type Plain,
} from './surface';

const NS = {
  office: 'urn:oasis:names:tc:opendocument:xmlns:office:1.0',
  text: 'urn:oasis:names:tc:opendocument:xmlns:text:1.0',
  style: 'urn:oasis:names:tc:opendocument:xmlns:style:1.0',
  fo: 'urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0',
  table: 'urn:oasis:names:tc:opendocument:xmlns:table:1.0',
  draw: 'urn:oasis:names:tc:opendocument:xmlns:drawing:1.0',
  svg: 'urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0',
  xlink: 'http://www.w3.org/1999/xlink',
} as const;
type Space = keyof typeof NS;
const HEADING_SIZES = [18, 16, 14, 13, 12, 12];

const is = (el: Element, space: Space, ...locals: string[]) => el.namespaceURI === NS[space] && locals.includes(el.localName);
const get = (el: Element | null | undefined, space: Space, name: string): string | null => el?.getAttributeNS(NS[space], name) || null;
const all = (doc: Document | null, space: Space, local: string): Element[] => [...(doc?.getElementsByTagNameNS(NS[space], local) ?? [])];
const kid = (el: Element | undefined, space: Space, local: string) => [...(el?.children ?? [])].find((child) => is(child, space, local));

function make(doc: Document, space: Space, local: string, values: [Space, string, string][] = []): Element {
  const el = doc.createElementNS(NS[space], `${space}:${local}`);
  values.forEach(([ns, name, value]) => el.setAttributeNS(NS[ns], `${ns}:${name}`, value));
  return el;
}

const read = async (zip: JSZip, name: string): Promise<Document | null> => {
  const text = await zip.file(name)?.async('string');
  return text ? new DOMParser().parseFromString(text, 'text/xml') : null;
};

function millimetres(value: string | null): number | undefined {
  const size = /^([\d.]+)(cm|mm|in|pt)$/.exec(value ?? '');
  return size ? Number(size[1]) * { cm: 10, mm: 1, in: 25.4, pt: 25.4 / 72 }[size[2] as 'cm'] : undefined;
}

export async function openOdt(zip: JSZip): Promise<OpenedText> {
  const original = await read(zip, 'content.xml');
  if (!original) throw new Error('this is not an OpenDocument file');
  const sheets = all(original, 'office', 'spreadsheet')[0];
  const slides = all(original, 'office', 'presentation')[0];
  const body = sheets ?? slides ?? all(original, 'office', 'text')[0];
  if (!body) throw new Error('the document has no text');
  const common = await read(zip, 'styles.xml');

  // --- What the styles say -------------------------------------------------
  const styles = new Map<string, Element>();
  for (const doc of [common, original]) {
    for (const style of all(doc, 'style', 'style')) styles.set(`${get(style, 'style', 'family')}/${get(style, 'style', 'name')}`, style);
  }
  const fonts = new Map([common, original].flatMap((doc) => all(doc, 'style', 'font-face'))
    .map((face) => [get(face, 'style', 'name') ?? '', fontName(get(face, 'svg', 'font-family') ?? '')]));
  const chain = (family: string, name: string | null): Element[] => {
    const found: Element[] = [];
    for (let style = styles.get(`${family}/${name}`); style && !found.includes(style); style = styles.get(`${family}/${get(style, 'style', 'parent-style-name')}`)) found.unshift(style);
    return found;
  };
  const lookOf = (style: Element | undefined): Look => {
    const props = kid(style, 'style', 'text-properties');
    const look: Look = {};
    const weight = get(props, 'fo', 'font-weight');
    if (weight) look.bold = weight === 'bold' || Number(weight) >= 600;
    const slant = get(props, 'fo', 'font-style');
    if (slant) look.italic = slant !== 'normal';
    const under = get(props, 'style', 'text-underline-style');
    if (under) look.underline = under !== 'none';
    const through = get(props, 'style', 'text-line-through-style') ?? get(props, 'style', 'text-line-through-type');
    if (through) look.strike = through !== 'none';
    const size = /^([\d.]+)pt$/.exec(get(props, 'fo', 'font-size') ?? '');
    if (size) look.size = Math.round(Number(size[1]) * 2) / 2;
    const color = /^#([0-9a-f]{6})$/i.exec(get(props, 'fo', 'color') ?? '');
    if (color) look.color = color[1].toLowerCase();
    const font = fontName(get(props, 'fo', 'font-family') ?? '') || fonts.get(get(props, 'style', 'font-name') ?? '');
    if (font) look.font = font;
    return look;
  };
  const chainLook = (family: string, name: string | null): Look => Object.assign({}, ...chain(family, name).map(lookOf));
  const plainLook: Look = {
    size: 12, ...lookOf(all(common, 'style', 'default-style').find((style) => get(style, 'style', 'family') === 'paragraph')), ...chainLook('paragraph', 'Standard'),
  };
  const plain: Plain = { size: plainLook.size, color: plainLook.color, font: plainLook.font };
  const alignOf = (p: Element): Align => {
    const found = chain('paragraph', get(p, 'text', 'style-name')).reverse()
      .map((style) => get(kid(style, 'style', 'paragraph-properties'), 'fo', 'text-align')).find(Boolean);
    return ({ center: 'center', end: 'right', right: 'right', justify: 'justify' } as Record<string, Align>)[found ?? ''] ?? '';
  };
  const isOrdered = (name: string | null, depth: number): boolean => {
    const style = [original, common].flatMap((doc) => all(doc, 'text', 'list-style')).find((one) => get(one, 'style', 'name') === name);
    const level = [...(style?.children ?? [])].find((one) => get(one, 'text', 'level') === String(depth + 1));
    return level !== undefined && is(level, 'text', 'list-level-style-number');
  };

  // --- Pictures ------------------------------------------------------------
  const urls = new Map<string, string>();
  for (const image of all(original, 'draw', 'image')) {
    const name = (get(image, 'xlink', 'href') ?? '').replace(/^\.\//, '');
    const type = /\.(png|jpe?g|gif|webp|bmp)$/i.exec(name)?.[1].toLowerCase().replace('jpg', 'jpeg');
    const file = type && zip.file(name);
    if (file && !urls.has(name)) urls.set(name, URL.createObjectURL(new Blob([await file.async('arraybuffer')], { type: `image/${type}` })));
  }

  // --- The page ------------------------------------------------------------
  const parts: Element[] = [];
  const atoms: Element[] = [];
  const keep = (el: Element) => parts.push(el) - 1;
  const paragraphOfRun = new Map<number, number>();
  const atom = (el: Element, label: string | null, picture?: { url: string; width?: number }) => atomElement(atoms.push(el) - 1, label, picture);

  // OpenDocument counts any number of plain spaces as one; more are written as elements.
  let spaced = true;
  const showInline = (parent: HTMLElement, from: Element, around: Look, base: Look) => {
    for (const child of [...from.childNodes]) {
      if (child.nodeType === Node.TEXT_NODE) {
        let words = (child.textContent ?? '').replace(/[ \t\r\n]+/g, ' ');
        if (spaced) words = words.replace(/^ /, '');
        if (words) spaced = words.endsWith(' ');
        parent.append(words);
        continue;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) continue;
      const el = child as Element;
      if (is(el, 'text', 's')) {
        parent.append(' '.repeat(Number(get(el, 'text', 'c') ?? 1) || 1));
        spaced = false;
      } else if (is(el, 'text', 'tab')) {
        parent.append('\t');
        spaced = false;
      } else if (is(el, 'text', 'line-break')) {
        parent.append(document.createElement('br'));
        spaced = true;
      } else if (is(el, 'text', 'span')) {
        const span = document.createElement('span');
        span.dataset.run = String(keep(el));
        const look = { ...around, ...chainLook('text', get(el, 'text', 'style-name')) };
        span.style.cssText = lookCss(look, { ...base, underline: false, strike: false });
        showInline(span, el, look, look);
        parent.append(span);
      } else if (is(el, 'text', 'a')) {
        const link = document.createElement('a');
        link.dataset.wrap = String(keep(el));
        const href = get(el, 'xlink', 'href') ?? '';
        if (/^(https?:|mailto:)/i.test(href)) link.setAttribute('href', href);
        showInline(link, el, around, base);
        parent.append(link);
      } else if (is(el, 'draw', 'frame')) {
        const url = urls.get((get(kid(el, 'draw', 'image'), 'xlink', 'href') ?? '').replace(/^\.\//, ''));
        const wide = millimetres(get(el, 'svg', 'width'));
        parent.append(atom(el, kid(el, 'draw', 'text-box') ? 'Text box' : 'Picture', url ? { url, width: wide && Math.round(wide / 25.4 * 96) } : undefined));
        spaced = false;
      } else if (is(el, 'text', 'note')) parent.append(atom(el, 'Footnote'));
      else if (is(el, 'office', 'annotation')) parent.append(atom(el, 'Comment'));
      else {
        // Page numbers, dates and other fields say what they show; marks for bookmarks show nothing.
        const words = is(el, 'text', 'soft-page-break') ? '' : (el.textContent ?? '').trim();
        parent.append(atom(el, words || (el.namespaceURI === NS.draw ? 'Drawing' : null)));
        if (words) spaced = false;
      }
    }
  };

  const showParagraph = (p: Element): HTMLElement => {
    const level = is(p, 'text', 'h') ? Math.min(6, Math.max(1, Number(get(p, 'text', 'outline-level') ?? 1) || 1)) : 0;
    const el = document.createElement(level ? `h${level}` : 'p');
    const src = keep(p);
    el.dataset.src = String(src);
    const look = { ...plainLook, ...chainLook('paragraph', get(p, 'text', 'style-name')) };
    el.style.cssText = lookCss(look, level ? { bold: true } : plainLook);
    const align = alignOf(p);
    if (align) el.style.textAlign = align;
    const first = parts.length;
    spaced = true;
    showInline(el, p, { ...look, underline: false, strike: false }, look);
    for (let index = first; index < parts.length; index += 1) paragraphOfRun.set(index, src);
    const breaks = el.querySelectorAll('br');
    const end = breaks[breaks.length - 1];
    if ((!el.textContent && !el.querySelector('img,[data-label]')) || (end && !end.nextSibling && (end.parentElement === el || !end.parentElement?.nextSibling))) el.append(document.createElement('br'));
    return el;
  };

  const rowsOf = (table: Element): Element[] => [...table.children].flatMap((child) => {
    if (is(child, 'table', 'table-row')) return [child];
    return is(child, 'table', 'table-header-rows', 'table-rows', 'table-row-group') ? rowsOf(child) : [];
  });
  const showTable = (from: Element): HTMLElement => {
    const table = document.createElement('table');
    table.dataset.table = String(keep(from));
    for (const tr of rowsOf(from)) {
      const row = document.createElement('tr');
      row.dataset.row = String(keep(tr));
      for (const tc of [...tr.children].filter((one) => is(one, 'table', 'table-cell'))) {
        // Sheets end with a thousand empty cells and rows, counted instead of written.
        const times = Math.min(Number(get(tc, 'table', 'number-columns-repeated') ?? 1) || 1, tc.children.length ? 50 : sheets ? 1 : 50);
        for (let time = 0; time < times; time += 1) {
          const cell = document.createElement('td');
          cell.dataset.box = String(keep(tc));
          cell.colSpan = Number(get(tc, 'table', 'number-columns-spanned') ?? 1) || 1;
          showBlocks(cell, tc, null, 0);
          row.append(cell);
        }
      }
      table.append(row);
    }
    return table;
  };
  const INDEXES = ['table-of-content', 'illustration-index', 'table-index', 'object-index', 'user-index', 'alphabetical-index', 'bibliography'];
  const showBlocks = (into: HTMLElement, from: Element, listStyle: string | null, depth: number) => {
    for (const child of [...from.children]) {
      if (is(child, 'text', 'p', 'h')) into.append(showParagraph(child));
      else if (is(child, 'text', 'list')) {
        const name = get(child, 'text', 'style-name') ?? listStyle;
        const list = document.createElement(isOrdered(name, depth) ? 'ol' : 'ul');
        list.dataset.list = String(keep(child));
        for (const item of [...child.children].filter((one) => is(one, 'text', 'list-item', 'list-header'))) {
          const li = document.createElement('li');
          li.dataset.box = String(keep(item));
          showBlocks(li, item, name, depth + 1);
          list.append(li);
        }
        into.append(list);
      } else if (is(child, 'table', 'table')) into.append(showTable(child));
      else if (is(child, 'text', 'section')) {
        const box = document.createElement('div');
        box.dataset.box = String(keep(child));
        showBlocks(box, child, null, 0);
        into.append(box);
      } else if (is(child, 'text', ...INDEXES) || child.namespaceURI === NS.draw) {
        const thing = document.createElement('div');
        thing.dataset.thing = String(keep(child));
        thing.contentEditable = 'false';
        thing.dataset.label = child.namespaceURI === NS.draw ? 'Picture' : 'Table of contents';
        into.append(thing);
      }
    }
  };

  const root = document.createElement('div');
  const caption = (text: string) => {
    const el = document.createElement('h3');
    el.textContent = text;
    root.append(el);
  };
  if (sheets) {
    for (const table of all(original, 'table', 'table')) {
      caption(get(table, 'table', 'name') ?? 'Sheet');
      root.append(showTable(table));
    }
  } else if (slides) {
    all(original, 'draw', 'page').forEach((page, index) => {
      caption(`Slide ${index + 1}`);
      for (const p of [...page.getElementsByTagNameNS(NS.text, 'p')]) root.append(showParagraph(p));
    });
  } else showBlocks(root, body, null, 0);

  // --- What was shown at first, to know later what changed -------------------
  const paragraphOf = (run: number) => paragraphOfRun.get(run);
  const looks = new Map<number | null, Look>([[null, {}]]);
  const first = new Map<number, Paragraph>();
  const orders = new Map<number, boolean>();
  const remember = (blocks: Block[]) => blocks.forEach((block) => {
    if (block.type === 'list') {
      if (block.src !== null) orders.set(block.src, block.ordered);
      block.items.forEach((item) => remember(item.blocks));
    } else if (block.type === 'table') block.rows.forEach((row) => row.cells.forEach((cell) => remember(cell.blocks)));
    else if (block.type === 'box') remember(block.blocks);
    else if (block.type === 'paragraph' && block.src !== null) {
      first.set(block.src, block);
      block.pieces.forEach((piece) => { if (piece.run !== null && !looks.has(piece.run)) looks.set(piece.run, piece.look); });
    }
  });
  if (!sheets && !slides) remember(readBlocks(root, plain, paragraphOf));

  const save = (page: HTMLElement): Record<string, string> => {
    const out = original.cloneNode(true) as Document;
    const from = [...original.getElementsByTagName('*')];
    const to = [...out.getElementsByTagName('*')];
    const twin = new Map(from.map((el, index) => [el, to[index]]));
    const part = (index: number) => twin.get(parts[index])!;
    const top = out.documentElement;
    let automatic = all(out, 'office', 'automatic-styles')[0];
    if (!automatic) {
      automatic = make(out, 'office', 'automatic-styles');
      top.insertBefore(automatic, all(out, 'office', 'body')[0]);
    }

    const made = new Map<string, string>();
    /** The name of an automatic style: like another one, with some settings different. */
    const styleWith = (family: 'text' | 'paragraph', like: string | null, props: [Space, string, string | null][]): string => {
      const key = JSON.stringify([family, like, props]);
      if (made.has(key)) return made.get(key)!;
      const names = new Set([...all(out, 'style', 'style'), ...all(common, 'style', 'style'), ...all(out, 'text', 'list-style')].map((style) => get(style, 'style', 'name')));
      let count = 1;
      while (names.has(`J${count}`)) count += 1;
      const base = [...automatic.children].find((style) => get(style, 'style', 'name') === like && get(style, 'style', 'family') === family);
      const style = (base?.cloneNode(true) as Element | undefined) ?? make(out, 'style', 'style', [['style', 'family', family], ...(like ? [['style', 'parent-style-name', like] as [Space, string, string]] : [])]);
      style.setAttributeNS(NS.style, 'style:name', `J${count}`);
      const local = family === 'text' ? 'text-properties' : 'paragraph-properties';
      let settings = kid(style, 'style', local);
      if (!settings) {
        settings = make(out, 'style', local);
        style.insertBefore(settings, family === 'paragraph' ? kid(style, 'style', 'text-properties') ?? null : null);
      }
      for (const [space, name, value] of props) {
        if (value === null) settings.removeAttributeNS(NS[space], name);
        else settings.setAttributeNS(NS[space], `${space}:${name}`, value);
      }
      automatic.append(style);
      made.set(key, `J${count}`);
      return `J${count}`;
    };
    const lookProps = (changes: ReturnType<typeof lookChanges>, base: Look): [Space, string, string][] => {
      const props: [Space, string, string][] = [];
      if (typeof changes.bold === 'boolean') props.push(['fo', 'font-weight', changes.bold ? 'bold' : 'normal']);
      if (typeof changes.italic === 'boolean') props.push(['fo', 'font-style', changes.italic ? 'italic' : 'normal']);
      if (typeof changes.underline === 'boolean') props.push(['style', 'text-underline-style', changes.underline ? 'solid' : 'none']);
      if (typeof changes.strike === 'boolean') props.push(['style', 'text-line-through-style', changes.strike ? 'solid' : 'none']);
      const size = changes.size === null ? base.size : changes.size;
      if (size) props.push(['fo', 'font-size', `${size}pt`]);
      const color = changes.color === null ? base.color ?? '000000' : changes.color;
      if (color) props.push(['fo', 'color', `#${color}`]);
      const font = changes.font === null ? base.font : changes.font;
      if (font) props.push(['fo', 'font-family', `'${font}'`]);
      return props;
    };

    const writePieces = (p: Element, pieces: Piece[], base: Look) => {
      p.replaceChildren();
      let open: { key: string; into: Element } = { key: '', into: p };
      let ended = true;
      for (const piece of pieces) {
        const changes = lookChanges(looks.get(piece.run) ?? {}, piece.look);
        const key = JSON.stringify([piece.wraps, piece.href ?? '', piece.run, lookKey(piece.look)]);
        if (key !== open.key) {
          let into = p;
          for (const wrap of piece.wraps) {
            const copy = part(wrap).cloneNode(false) as Element;
            into.append(copy);
            into = copy;
          }
          if (piece.href) {
            const link = make(out, 'text', 'a', [['xlink', 'type', 'simple'], ['xlink', 'href', piece.href]]);
            into.append(link);
            into = link;
          }
          const spans: Element[] = [];
          for (let el: Element | null = piece.run === null ? null : parts[piece.run]; el && !is(el, 'text', 'p', 'h'); el = el.parentElement) {
            if (is(el, 'text', 'span')) spans.unshift(el);
          }
          for (const span of spans) {
            const copy = out.importNode(span, false) as Element;
            into.append(copy);
            into = copy;
          }
          const props = lookProps(changes, base);
          if (props.length) {
            const span = make(out, 'text', 'span', [['text', 'style-name', styleWith('text', null, props)]]);
            into.append(span);
            into = span;
          }
          open = { key, into };
        }
        if (piece.atom !== undefined) {
          open.into.append(out.importNode(atoms[piece.atom], true));
          ended = false;
          continue;
        }
        for (const bit of piece.text.split(/([\n\t]| {2,})/)) {
          if (!bit) continue;
          if (bit === '\n') open.into.append(make(out, 'text', 'line-break'));
          else if (bit === '\t') open.into.append(make(out, 'text', 'tab'));
          else {
            // eslint-disable-next-line no-control-regex -- not allowed in XML
            const words = bit.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '');
            const spaces = /^ */.exec(words)![0].length;
            const written = spaces && !ended ? 1 : 0;
            if (spaces - written > 0) {
              if (written) open.into.append(' ');
              open.into.append(make(out, 'text', 's', [['text', 'c', String(spaces - written)]]));
              open.into.append(words.slice(spaces));
            } else open.into.append(words);
            ended = / $/.test(words);
            continue;
          }
          ended = true;
        }
      }
    };

    const used = new Set<number>();
    const writeParagraph = (block: Paragraph): Element => {
      const before = block.src === null ? undefined : first.get(block.src);
      const again = block.src === null || used.has(block.src);
      if (block.src !== null) used.add(block.src);
      const old = block.src === null ? null : parts[block.src];
      let style = get(old, 'text', 'style-name');
      let p = again ? null : part(block.src!);
      if (!p || (before?.level ?? 0) !== block.level) {
        const fresh = block.level ? make(out, 'text', 'h', [['text', 'outline-level', String(block.level)]]) : make(out, 'text', 'p');
        if ((before?.level ?? 0) !== block.level || !style) {
          const named = block.level ? `Heading_20_${block.level}` : 'Standard';
          style = styles.has(`paragraph/${named}`) ? named : null;
          if (block.level && !style) {
            style = styleWith('paragraph', 'Standard', []);
            const own = [...automatic.children].find((one) => get(one, 'style', 'name') === style)!;
            if (!kid(own, 'style', 'text-properties')) {
              own.append(make(out, 'style', 'text-properties', [['fo', 'font-weight', 'bold'], ['fo', 'font-size', `${HEADING_SIZES[block.level - 1]}pt`]]));
            }
          }
        }
        if (style) fresh.setAttributeNS(NS.text, 'text:style-name', style);
        if (p) fresh.append(...p.childNodes);
        p = fresh;
      }
      if (again || JSON.stringify(before!.pieces) !== JSON.stringify(block.pieces)) {
        writePieces(p, block.pieces, { ...plainLook, ...chainLook('paragraph', style) });
      }
      if ((before?.align ?? '') !== block.align) {
        const names: Record<string, string> = { center: 'center', right: 'end', justify: 'justify' };
        p.setAttributeNS(NS.text, 'text:style-name', styleWith('paragraph', style ?? 'Standard', [['fo', 'text-align', names[block.align] ?? 'start']]));
      }
      return p;
    };

    const listStyles = new Map<boolean, string>();
    const listStyle = (ordered: boolean): string => {
      if (listStyles.has(ordered)) return listStyles.get(ordered)!;
      const name = ordered ? 'JNumbers' : 'JPoints';
      const style = make(out, 'text', 'list-style', [['style', 'name', name]]);
      for (let level = 1; level <= 10; level += 1) {
        const one = ordered
          ? make(out, 'text', 'list-level-style-number', [['text', 'level', String(level)], ['style', 'num-suffix', '.'], ['style', 'num-format', '1']])
          : make(out, 'text', 'list-level-style-bullet', [['text', 'level', String(level)], ['text', 'bullet-char', '\u2022']]);
        const place = make(out, 'style', 'list-level-properties', [['text', 'list-level-position-and-space-mode', 'label-alignment']]);
        place.append(make(out, 'style', 'list-level-label-alignment', [
          ['text', 'label-followed-by', 'listtab'], ['fo', 'text-indent', '-0.635cm'], ['fo', 'margin-left', `${(level * 0.635 + 0.635).toFixed(3)}cm`]]));
        one.append(place);
        style.append(one);
      }
      if (![...automatic.children].some((one) => get(one, 'style', 'name') === name)) automatic.append(style);
      listStyles.set(ordered, name);
      return name;
    };

    const isShown = (el: Element) => is(el, 'text', 'p', 'h', 'list', 'section', 'list-item', 'list-header', ...INDEXES) || is(el, 'table', 'table') || el.namespaceURI === NS.draw;
    const never = () => false;
    const usedParts = new Set<number>();
    const own = (src: number | null): Element | null => {
      if (src === null || usedParts.has(src)) return null;
      usedParts.add(src);
      return part(src);
    };
    const fill = (container: Element, blocks: Block[]) => putBlocks(container, blocks.flatMap(write), isShown, never);
    const write = (block: Block): Element[] => {
      if (block.type === 'paragraph') return [writeParagraph(block)];
      if (block.type === 'thing') return [part(block.src)];
      if (block.type === 'box') {
        fill(part(block.src), block.blocks);
        return [part(block.src)];
      }
      if (block.type === 'list') {
        const keepIt = block.src !== null && orders.get(block.src) === block.ordered ? own(block.src) : null;
        const list = keepIt ?? make(out, 'text', 'list', [['text', 'style-name', listStyle(block.ordered)]]);
        const items = block.items.map((item) => {
          const li = own(item.src) ?? make(out, 'text', 'list-item');
          fill(li, item.blocks);
          return li;
        });
        putBlocks(list, items, isShown, never);
        return items.length ? [list] : [];
      }
      const table = part(block.src);
      const rows = new Map(block.rows.map((row) => [part(row.src), row]));
      for (const tr of rowsOf(table)) {
        const row = rows.get(tr);
        if (!row) {
          tr.remove();
          continue;
        }
        const cells = [...tr.children].filter((one) => is(one, 'table', 'table-cell'));
        for (const cell of cells) {
          const shown = row.cells.filter((one) => part(one.src) === cell);
          // Equal cells are written once with a number; they come apart when one of them is changed.
          const changed = shown.length > 1 && shown.some((one) => JSON.stringify(one.blocks) !== JSON.stringify(
            one.blocks.map((inner) => (inner.type === 'paragraph' && inner.src !== null ? first.get(inner.src) : inner))));
          if (shown.length === 1) fill(cell, shown[0].blocks);
          else if (changed) {
            cell.replaceWith(...shown.map((one) => {
              const single = cell.cloneNode(false) as Element;
              single.removeAttributeNS(NS.table, 'number-columns-repeated');
              single.append(...one.blocks.flatMap(write));
              return single;
            }));
          }
        }
      }
      return block.rows.length ? [table] : [];
    };
    fill(all(out, 'office', 'text')[0], readBlocks(page, plain, paragraphOf));
    return { 'content.xml': new XMLSerializer().serializeToString(out) };
  };

  return {
    root, editable: !sheets && !slides, plain, save,
    kind: sheets ? 'Spreadsheet, only to read' : slides ? 'Presentation, only to read' : 'OpenDocument text',
    close: () => urls.forEach((url) => URL.revokeObjectURL(url)),
  };
}
