import JSZip from 'jszip';
import { AUDIO_RE, IMAGE_RE, PDF_RE, VIDEO_RE } from './artifactKinds';

/** How a file is shown. "unknown" is decided by looking inside: words are shown, anything else is explained. */
export type PreviewKind = 'image' | 'audio' | 'video' | 'pdf' | 'word' | 'opendocument' | 'table' | 'slides' | 'archive' | 'markdown' | 'unknown';

export function previewKind(path: string): PreviewKind {
  if (IMAGE_RE.test(path) || /\.(ico|avif)$/i.test(path)) return 'image';
  if (AUDIO_RE.test(path)) return 'audio';
  if (VIDEO_RE.test(path)) return 'video';
  if (PDF_RE.test(path)) return 'pdf';
  if (/\.docx$/i.test(path)) return 'word';
  if (/\.odt$/i.test(path)) return 'opendocument';
  if (/\.(xlsx|csv|tsv|ods)$/i.test(path)) return 'table';
  if (/\.(pptx|odp)$/i.test(path)) return 'slides';
  if (/\.(zip|jar|epub|apk)$/i.test(path)) return 'archive';
  if (/\.(md|markdown|mdx)$/i.test(path)) return 'markdown';
  return 'unknown';
}

const OLD_OFFICE: Record<string, string> = { doc: 'Word (.docx)', xls: 'Excel (.xlsx)', ppt: 'PowerPoint (.pptx)' };

/** Why a file is not shown, in words that say what to do. */
export function whyNotShown(path: string): string {
  const ext = /\.([^./]+)$/.exec(path.toLowerCase())?.[1] ?? '';
  if (OLD_OFFICE[ext]) return `This is an old Office file (.${ext}), which can not be shown here. Saved as ${OLD_OFFICE[ext]} it can.`;
  if (['heic', 'heif', 'tif', 'tiff', 'psd', 'raw'].includes(ext)) return `Pictures of the kind .${ext} can not be shown here. Download it to open it in another app.`;
  if (['rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz'].includes(ext)) return `What is inside a .${ext} file can not be shown here. Download it to unpack it.`;
  return 'This kind of file has no words or pictures to show. Download it to open it in another app.';
}

/** The words of a file, or null when it is not a text. Old text files are not always UTF-8. */
export function textOf(bytes: ArrayBuffer): string | null {
  const data = new Uint8Array(bytes);
  const [a, b] = data;
  if ((a === 0xff && b === 0xfe) || (a === 0xfe && b === 0xff)) return new TextDecoder(a === 0xff ? 'utf-16le' : 'utf-16be').decode(data);
  let odd = 0;
  const looked = Math.min(data.length, 65_536);
  for (let i = 0; i < looked; i += 1) {
    if (data[i] === 0) return null;
    if (data[i] < 9 || (data[i] > 13 && data[i] < 27)) odd += 1;
  }
  if (odd > looked / 50) return null;
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(data);
  } catch {
    let high = 0;
    for (let i = 0; i < looked; i += 1) if (data[i] > 126) high += 1;
    return high > looked / 5 ? null : new TextDecoder('windows-1252').decode(data);
  }
}

/** A text that is read and written back without a change. */
export function isPlainText(bytes: ArrayBuffer): boolean {
  if (new Uint8Array(bytes).includes(0)) return false;
  try {
    new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    return true;
  } catch {
    return false;
  }
}

const xml = (text: string) => new DOMParser().parseFromString(text, 'application/xml');
const named = (root: Document | Element, name: string) => [...root.getElementsByTagNameNS('*', name)];

/** The words on each slide of a PowerPoint or OpenDocument presentation. */
export async function slidesOf(bytes: ArrayBuffer): Promise<string[][]> {
  const zip = await JSZip.loadAsync(bytes);
  const content = zip.file('content.xml');
  if (content) {
    return named(xml(await content.async('string')), 'page').map((page) =>
      named(page, 'p').filter((p) => !p.closest('notes')).map((p) => p.textContent?.trim() ?? '').filter(Boolean));
  }
  // The order of the slides is in the presentation, not in the names of its files.
  const links = zip.file('ppt/_rels/presentation.xml.rels');
  const show = zip.file('ppt/presentation.xml');
  if (!links || !show) throw new Error('this is not a presentation');
  const target = new Map(named(xml(await links.async('string')), 'Relationship').map((one) => [one.getAttribute('Id'), one.getAttribute('Target') ?? '']));
  const order = named(xml(await show.async('string')), 'sldId')
    .map((one) => target.get(one.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id')) ?? '');
  return Promise.all(order.map(async (name) => {
    const slide = zip.file(name.startsWith('/') ? name.slice(1) : `ppt/${name}`);
    if (!slide) return [];
    return named(xml(await slide.async('string')), 'p')
      .map((p) => named(p, 't').map((t) => t.textContent ?? '').join('').trim()).filter(Boolean);
  }));
}

const MOST_COLUMNS = 200;

/** The tables of an OpenDocument spreadsheet. */
export async function openDocumentTables(content: string): Promise<{ name: string; rows: string[][] }[]> {
  const times = (el: Element, what: string) => Number(el.getAttributeNS('urn:oasis:names:tc:opendocument:xmlns:table:1.0', what)) || 1;
  return named(xml(content), 'table').map((table) => {
    const rows: string[][] = [];
    let empty = 0;
    for (const row of named(table, 'table-row')) {
      const cells: string[] = [];
      let blank = 0;
      for (const cell of [...row.children].filter((one) => /^(covered-)?table-cell$/.test(one.localName))) {
        const words = named(cell, 'p').map((p) => p.textContent ?? '').join('\n');
        // An empty rest of the sheet is written as one cell or row repeated a million times.
        if (!words) { blank += times(cell, 'number-columns-repeated'); continue; }
        while (blank > 0 && cells.length < MOST_COLUMNS) { cells.push(''); blank -= 1; }
        blank = 0;
        for (let n = times(cell, 'number-columns-repeated'); n > 0 && cells.length < MOST_COLUMNS; n -= 1) cells.push(words);
      }
      if (!cells.length) { empty += times(row, 'number-rows-repeated'); continue; }
      while (empty > 0 && rows.length < 5000) { rows.push([]); empty -= 1; }
      empty = 0;
      for (let n = times(row, 'number-rows-repeated'); n > 0 && rows.length < 5000; n -= 1) rows.push(cells);
    }
    const width = Math.max(0, ...rows.map((row) => row.length));
    return { name: table.getAttributeNS('urn:oasis:names:tc:opendocument:xmlns:table:1.0', 'name') ?? '', rows: rows.map((row) => [...row, ...Array<string>(width - row.length).fill('')]) };
  });
}

export interface PackedFile { name: string; size: number | null }

/** The names of the files in a ZIP. */
export async function filesInZip(bytes: ArrayBuffer): Promise<PackedFile[]> {
  const zip = await JSZip.loadAsync(bytes);
  return Object.values(zip.files).filter((one) => !one.dir).map((one) => ({
    name: one.name,
    size: (one as unknown as { _data?: { uncompressedSize?: number } })._data?.uncompressedSize ?? null,
  }));
}
