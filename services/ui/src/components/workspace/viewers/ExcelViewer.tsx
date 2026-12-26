import { useEffect, useState } from 'react';
import ExcelJS from 'exceljs';
import JSZip from 'jszip';
import { openDocumentTables } from '../../../lib/filePreview';

/** So many rows of a long table at once: more makes a phone stand still. */
const PIECE = 500;

interface ExcelViewerProps {
  url: string;
  name?: string;
}

type Sheet = { name: string; rows: string[][] };

/** What a cell shows: the result of a formula, the words of a link, a day without its clock. */
function shown(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return value.toISOString().replace(/T00:00:00.*$/, '').replace('T', ' ').replace(/(:00)?\.\d+Z$/, '');
  if (typeof value === 'object') {
    const cell = value as { richText?: { text: string }[]; text?: unknown; result?: unknown; error?: string };
    if (cell.richText) return cell.richText.map((part) => part.text).join('');
    if ('text' in cell) return shown(cell.text);
    if ('result' in cell) return shown(cell.result);
    return cell.error ?? '';
  }
  return String(value);
}

function parseCsv(text: string, between = ','): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQuotes) {
      if (c === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += c;
      }
    } else if (c === '"') {
      inQuotes = true;
    } else if (c === between) {
      row.push(field);
      field = '';
    } else if (c === '\n') {
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else if (c === '\r') {
      // skip CR
    } else {
      field += c;
    }
  }
  if (field !== '' || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  // drop a single trailing empty row
  if (rows.length > 1 && rows[rows.length - 1].length === 1 && rows[rows.length - 1][0] === '') {
    rows.pop();
  }
  return rows;
}

/** The sheets of an Excel, OpenDocument, CSV or TSV file, one table under the other. */
export function ExcelViewer({ url, name = '' }: ExcelViewerProps) {
  const [rowsShown, setRowsShown] = useState(PIECE);
  const [sheets, setSheets] = useState<Sheet[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const buf = await fetch(url).then((r) => r.arrayBuffer());
        if (cancelled) return;
        const bytes = new Uint8Array(buf);
        let out: Sheet[] = [];
        if (bytes.length >= 2 && bytes[0] === 0x50 && bytes[1] === 0x4b) {
          const content = (await JSZip.loadAsync(buf)).file('content.xml');
          if (content) {
            out = await openDocumentTables(await content.async('string'));
            if (!cancelled) setSheets(out);
            return;
          }
          const workbook = new ExcelJS.Workbook();
          await workbook.xlsx.load(buf);
          out = workbook.worksheets.map((ws) => {
            const rows: string[][] = [];
            ws.eachRow({ includeEmpty: true }, (row) => {
              rows.push(Array.from({ length: ws.columnCount }, (_, i) => shown(row.getCell(i + 1).value)));
            });
            return { name: ws.name, rows };
          });
        } else if (bytes.length >= 4 && bytes[0] === 0xd0 && bytes[1] === 0xcf && bytes[2] === 0x11 && bytes[3] === 0xe0) {
          throw new Error('it is an old Excel file (.xls). Saved as .xlsx it can be shown.');
        } else {
          const text = new TextDecoder().decode(buf);
          out = [{ name: '', rows: parseCsv(text, /\.tsv$/i.test(name) ? '\t' : ',') }];
        }
        if (!cancelled) setSheets(out);
      } catch (e: unknown) {
        if (!cancelled) setError(e instanceof Error ? e.message : 'Failed to read spreadsheet');
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [url]);

  return (
    <div className="h-full w-full overflow-auto custom-scrollbar p-4 text-slate-200">
      {loading && <div className="p-4 text-sm text-slate-400">Loading the table...</div>}
      {error && <div role="alert" className="p-4 text-sm text-red-400">The table could not be read: {error}</div>}
      {sheets.map((sheet, n) => (
        <section key={n} className="mb-6">
          {sheet.name && <h3 className="mb-2 text-sm font-semibold text-slate-300">{sheet.name}</h3>}
          {sheet.rows.length === 0 ? (
            <p className="text-sm text-slate-400">Nothing in this table yet.</p>
          ) : (
            <div className="max-w-full overflow-auto rounded-lg border border-white/10">
              <table className="border-collapse text-sm">
                <tbody>
                  {sheet.rows.slice(0, rowsShown).map((row, r) => (
                    <tr key={r} className={r === 0 ? 'bg-white/10 font-semibold text-white' : 'even:bg-white/5'}>
                      <th scope="row" className="border-r border-white/10 px-2 py-1.5 text-right text-xs font-normal text-slate-500">{r + 1}</th>
                      {row.map((cell, c) => (
                        <td key={c} className="max-w-xs border border-white/10 px-3 py-1.5 align-top break-words">{cell}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {sheet.rows.length > rowsShown && (
            <button type="button" onClick={() => setRowsShown(rowsShown + PIECE)} className="mt-3 min-h-11 w-full rounded-lg border border-white/10 bg-white/5 px-4 text-sm text-slate-200 hover:bg-white/10">
              Show more ({sheet.rows.length - rowsShown} rows left)
            </button>
          )}
        </section>
      ))}
    </div>
  );
}
