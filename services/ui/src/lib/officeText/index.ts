import JSZip from 'jszip';
import { announceNewParts, openDocx } from './docx';
import { openOdt } from './odt';
import type { OpenedText } from './surface';

export type OfficeFormat = 'docx' | 'odf';

/** A Word or OpenDocument file: its page, and a way to write the page back without touching the rest of the file. */
export async function openOfficeText(file: Blob | ArrayBuffer | Uint8Array, format: OfficeFormat): Promise<OpenedText & { write: (page: HTMLElement) => Promise<Blob> }> {
  const zip = await JSZip.loadAsync(file).catch(() => { throw new Error('the file is damaged or not a document'); });
  const opened = await (format === 'docx' ? openDocx(zip) : openOdt(zip));
  return {
    ...opened,
    write: async (page) => {
      const changed = await announceNewParts(zip, opened.save(page));
      const next = new JSZip();
      const names = Object.keys(zip.files).filter((name) => !zip.files[name].dir);
      // OpenDocument asks for its kind as the first entry, stored as it is.
      for (const name of [...names].sort((a, b) => Number(b === 'mimetype') - Number(a === 'mimetype'))) {
        next.file(name, changed[name] ?? await zip.files[name].async('uint8array'), { compression: name === 'mimetype' ? 'STORE' : 'DEFLATE', createFolders: false });
      }
      for (const name of Object.keys(changed).filter((one) => !zip.file(one))) next.file(name, changed[name], { compression: 'DEFLATE', createFolders: false });
      const type = (await zip.file('mimetype')?.async('string'))?.trim() || 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
      return next.generateAsync({ type: 'blob', mimeType: type });
    },
  };
}
