// @vitest-environment jsdom
import JSZip from 'jszip';
import { describe, expect, it, vi } from 'vitest';
import { openOfficeText } from './index';

URL.createObjectURL ??= vi.fn(() => 'blob:x');
URL.revokeObjectURL ??= vi.fn();

const W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"';
const p = (inner: string, pPr = '') => `<w:p>${pPr && `<w:pPr>${pPr}</w:pPr>`}${inner}</w:p>`;
const r = (text: string, rPr = '') => `<w:r>${rPr && `<w:rPr>${rPr}</w:rPr>`}<w:t xml:space="preserve">${text}</w:t></w:r>`;

async function word(body: string, more: Record<string, string> = {}) {
  const zip = new JSZip();
  zip.file('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>');
  zip.file('word/document.xml', `<w:document ${W}><w:body>${body}<w:sectPr><w:pgSz w:w="11906"/></w:sectPr></w:body></w:document>`);
  Object.entries(more).forEach(([name, text]) => zip.file(name, text));
  return openOfficeText(await zip.generateAsync({ type: 'uint8array' }), 'docx');
}

const ODF = ['office', 'text', 'style', 'table'].map((one) => `xmlns:${one}="urn:oasis:names:tc:opendocument:xmlns:${one}:1.0"`).join(' ')
  + ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"';
async function odt(body: string, styles = '') {
  const zip = new JSZip();
  zip.file('mimetype', 'application/vnd.oasis.opendocument.text');
  zip.file('content.xml', `<office:document-content ${ODF}><office:automatic-styles>${styles}</office:automatic-styles><office:body><office:text>${body}</office:text></office:body></office:document-content>`);
  return openOfficeText(await zip.generateAsync({ type: 'uint8array' }), 'odf');
}

const written = (file: Awaited<ReturnType<typeof word>>, name = 'word/document.xml') =>
  file.save(file.root)[name].replace(/ xmlns:\w+="[^"]*"/g, '');
const html = (text: string) => {
  const el = document.createElement('div');
  el.innerHTML = text;
  return [...el.childNodes];
};

describe('Word', () => {
  it('writes the same file when nothing was changed', async () => {
    const body = p(r('Garden', '<w:b/>'), '<w:pStyle w:val="Heading1"/>') + '<w:tbl><w:tblPr/><w:tr><w:tc><w:tcPr/><w:p/></w:tc></w:tr></w:tbl>'
      + '<w:bookmarkStart w:id="1" w:name="x"/>' + p('<w:proofErr w:type="spellStart"/>' + r('a  b')) + '<w:bookmarkEnd w:id="1"/>';
    expect(written(await word(body))).toContain(body);
  });

  it('changes the look of the marked words only, and keeps every other setting of theirs', async () => {
    const file = await word(p(r('one two', '<w:highlight w:val="yellow"/>')));
    file.root.querySelector('span')!.replaceChildren('one ', ...html('<b>two</b>'));
    expect(written(file)).toContain(`${r('one ', '<w:highlight w:val="yellow"/>')}<w:r><w:rPr><w:b/><w:highlight w:val="yellow"/></w:rPr><w:t>two</w:t></w:r>`);
  });

  it('can take bold away that comes from the style', async () => {
    const styles = `<w:styles ${W}><w:style w:type="paragraph" w:styleId="Strong"><w:rPr><w:b/></w:rPr></w:style></w:styles>`;
    const file = await word(p(r('loud'), '<w:pStyle w:val="Strong"/>'), { 'word/styles.xml': styles });
    expect(file.root.querySelector('p')!.style.fontWeight).toBe('bold');
    file.root.querySelector('span')!.style.fontWeight = 'normal';
    expect(written(file)).toContain('<w:b w:val="0"/>');
  });

  it('gives a file without lists its first list, and names the new part', async () => {
    const file = await word(p(r('milk')) + p(r('bread')));
    const [milk, bread] = [...file.root.children];
    const list = document.createElement('ol');
    for (const old of [milk, bread]) {
      const item = document.createElement('li');
      item.append(...old.childNodes);
      list.append(item);
    }
    file.root.replaceChildren(list);
    const saved = await JSZip.loadAsync(await (await file.write(file.root)).arrayBuffer());
    const text = await saved.file('word/document.xml')!.async('string');
    expect(text.match(/<w:numId w:val="1"\/>/g)).toHaveLength(2);
    expect(await saved.file('word/numbering.xml')!.async('string')).toContain('w:val="decimal"');
    expect(await saved.file('[Content_Types].xml')!.async('string')).toContain('/word/numbering.xml');
    expect(await saved.file('word/_rels/document.xml.rels')!.async('string')).toContain('numbering.xml');
  });

  it('never leaves half a field behind', async () => {
    const char = (type: string) => `<w:r><w:fldChar w:fldCharType="${type}"/></w:r>`;
    const file = await word(p(`${r('Page ')}${char('begin')}<w:r><w:instrText> PAGE </w:instrText></w:r>${char('separate')}${r('1')}${char('end')}`));
    [...file.root.querySelectorAll('[data-atom]')].at(-1)!.remove();
    const text = written(file);
    expect(text).not.toContain('fldChar');
    expect(text).not.toContain('instrText');
    expect(text).toContain('Page ');
  });

  it('keeps the end of a section once when its line is cut in two', async () => {
    const file = await word(p(r('one two'), '<w:sectPr><w:type w:val="nextPage"/></w:sectPr>'));
    const first = file.root.firstElementChild!;
    const second = first.cloneNode(true) as Element;
    first.querySelector('span')!.textContent = 'one';
    second.querySelector('span')!.textContent = 'two';
    first.after(second);
    expect(written(file).match(/nextPage/g)).toHaveLength(1);
  });

  it('takes pasted text without its page, and links with their address', async () => {
    const file = await word(p(r('x')));
    file.root.append(...html('<div><h2>News</h2><p>See <a href="https://example.com/a">this</a> <script>bad()</script>now</p></div><p><a href="javascript:bad()">no</a></p>'));
    const text = written(file);
    expect(text).toContain('HYPERLINK &quot;https://example.com/a&quot;');
    expect(text).toContain('<w:outlineLvl w:val="1"/>');
    expect(text).not.toContain('bad()');
  });

  it('says so when it is no document', async () => {
    await expect(openOfficeText(new Uint8Array([1, 2, 3]), 'docx')).rejects.toThrow('damaged');
  });
});

describe('OpenDocument', () => {
  it('writes the same text when nothing was changed', async () => {
    const body = '<text:p text:style-name="P1">a <text:s text:c="2"/>b<text:tab/>c</text:p><text:list><text:list-item><text:p>x</text:p></text:list-item></text:list>';
    const file = await odt(body);
    expect(file.root.querySelector('p')!.textContent).toBe('a   b\tc');
    expect(written(file, 'content.xml')).toContain(body);
  });

  it('shows and writes styles by their names', async () => {
    const file = await odt('<text:p><text:span text:style-name="T1">warm</text:span> bread</text:p>',
      '<style:style style:name="T1" style:family="text"><style:text-properties fo:font-weight="bold"/></style:style>');
    expect(file.root.querySelector('span')!.style.fontWeight).toBe('bold');
    file.root.querySelector('p')!.append(...html('  and <i>butter</i>'));
    const text = written(file, 'content.xml');
    expect(text).toContain('<text:span text:style-name="T1">warm</text:span> bread <text:s text:c="1"/>and ');
    expect(text).toMatch(/<text:span text:style-name="J1">butter<\/text:span>/);
    expect(text).toMatch(/style:name="J1"[^>]*>\s*<style:text-properties fo:font-style="italic"/);
  });

  it('takes equal cells apart when one of them is changed', async () => {
    const file = await odt('<table:table><table:table-row><table:table-cell table:number-columns-repeated="3"><text:p/></table:table-cell></table:table-row></table:table>');
    const cells = file.root.querySelectorAll('td');
    expect(cells).toHaveLength(3);
    cells[1].querySelector('p')!.textContent = 'two';
    const text = written(file, 'content.xml');
    expect(text.match(/<table:table-cell/g)).toHaveLength(3);
    expect(text).not.toContain('repeated');
    expect(text.match(/two/g)).toHaveLength(1);
  });

  it('makes a list where there was none', async () => {
    const file = await odt('<text:p>milk</text:p>');
    file.root.replaceChildren(...html('<ul><li>milk<ul><li>fresh</li></ul></li></ul>'));
    const text = written(file, 'content.xml');
    expect(text).toContain('<text:list-item><text:p>milk</text:p><text:list text:style-name="JPoints"><text:list-item><text:p>fresh</text:p></text:list-item></text:list></text:list-item>');
    expect(text.match(/<text:list-style /g)).toHaveLength(1);
  });
});
