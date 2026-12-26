import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { filesInZip, previewKind, slidesOf, textOf, whyNotShown, type PackedFile } from '../../../lib/filePreview';
import { openOfficeText, type OfficeFormat } from '../../../lib/officeText';
import { ImageViewer } from './ImageViewer';
import { MediaViewer } from './MediaViewer';
import { NotShown } from './NotShown';

const PdfViewer = lazy(() => import('./PdfViewer').then((m) => ({ default: m.PdfViewer })));
const ExcelViewer = lazy(() => import('./ExcelViewer').then((m) => ({ default: m.ExcelViewer })));
const MarkdownViewer = lazy(() => import('../../MarkdownViewer'));

/** So much of a long text at once: more makes a phone stand still. */
const PIECE = 100_000;

const Waiting = () => (
  <div role="status" className="flex h-full items-center justify-center text-sm text-slate-300"><Loader2 size={16} className="mr-2 animate-spin" /> Opening...</div>
);

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** Read the bytes behind an address once and make something of them. */
function useBytes<T>(url: string, make: (bytes: ArrayBuffer) => T | Promise<T>): { made?: T; error?: string } {
  const [state, setState] = useState<{ url: string; made?: T; error?: string }>({ url });
  const makeRef = useRef(make);
  useEffect(() => {
    let gone = false;
    (async () => {
      try {
        const made = await makeRef.current(await (await fetch(url)).arrayBuffer());
        if (!gone) setState({ url, made });
      } catch (e: unknown) {
        if (!gone) setState({ url, error: (e as Error)?.message || 'unknown error' });
      }
    })();
    return () => { gone = true; };
  }, [url]);
  return state.url === url ? state : {};
}

function Pages({ url, format }: { url: string; format: OfficeFormat }) {
  const pageRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [look, setLook] = useState<{ size?: number; font?: string } | null>(null);
  useEffect(() => {
    let gone = false;
    let close = () => {};
    (async () => {
      try {
        const file = await openOfficeText(await (await fetch(url)).arrayBuffer(), format);
        close = file.close;
        if (gone) { close(); return; }
        pageRef.current?.replaceChildren(...file.root.childNodes);
        setLook(file.plain);
      } catch (e: unknown) {
        if (!gone) setError(`This document could not be opened: ${(e as Error)?.message || 'unknown error'}`);
      }
    })();
    return () => { gone = true; close(); };
  }, [url, format]);
  if (error) return <NotShown>{error}</NotShown>;
  return (
    <div className="relative h-full overflow-auto bg-white p-2 sm:p-8">
      {!look && <div className="absolute inset-0 bg-slate-900"><Waiting /></div>}
      <div
        ref={pageRef}
        data-testid="document-pages"
        className="office-page mx-auto min-h-full max-w-3xl rounded-sm px-4 py-6 sm:px-10 sm:py-8"
        style={{ fontSize: `${look?.size ?? 11}pt`, fontFamily: `${look?.font ? `'${look.font}', ` : ''}Georgia, serif` }}
      />
    </div>
  );
}

function Slides({ url }: { url: string }) {
  const { made, error } = useBytes(url, slidesOf);
  if (error) return <NotShown>This presentation could not be opened: {error}</NotShown>;
  if (!made) return <Waiting />;
  return (
    <div className="h-full space-y-3 overflow-auto p-3 sm:p-6">
      <p className="text-sm text-slate-300">{made.length === 1 ? '1 slide' : `${made.length} slides`}, shown as words. Download it to see its design.</p>
      {made.map((lines, n) => (
        <section key={n} aria-label={`Slide ${n + 1}`} className="rounded-xl border border-white/10 bg-white/5 p-4">
          <h3 className="mb-2 text-xs font-semibold text-indigo-300">Slide {n + 1}</h3>
          {lines.length
            ? lines.map((line, i) => <p key={i} className={`[overflow-wrap:anywhere] ${i === 0 ? 'text-base font-semibold text-white' : 'mt-1 text-sm text-slate-200'}`}>{line}</p>)
            : <p className="text-sm text-slate-400">No words on this slide.</p>}
        </section>
      ))}
    </div>
  );
}

function Packed({ url }: { url: string }) {
  const { made, error } = useBytes<PackedFile[]>(url, filesInZip);
  if (error) return <NotShown>This archive is damaged and could not be opened.</NotShown>;
  if (!made) return <Waiting />;
  return (
    <div className="h-full overflow-auto p-3 sm:p-6">
      <p className="mb-3 text-sm text-slate-300">{made.length === 1 ? '1 file' : `${made.length} files`} inside</p>
      <ul className="divide-y divide-white/10 rounded-xl border border-white/10 bg-white/5">
        {made.slice(0, 2000).map((one) => (
          <li key={one.name} className="flex items-start justify-between gap-3 px-3 py-2 text-sm text-slate-200">
            <span className="min-w-0 [overflow-wrap:anywhere]">{one.name}</span>
            {one.size !== null && <span className="shrink-0 text-slate-400">{formatBytes(one.size)}</span>}
          </li>
        ))}
      </ul>
      {made.length > 2000 && <p className="mt-3 text-sm text-slate-300">These are the first 2000.</p>}
    </div>
  );
}

function Words({ url, name, markdown }: { url: string; name: string; markdown: boolean }) {
  const { made, error } = useBytes(url, textOf);
  const [shown, setShown] = useState(PIECE);
  if (error) return <NotShown>This file could not be opened: {error}</NotShown>;
  if (made === undefined) return <Waiting />;
  if (made === null) return <NotShown>{whyNotShown(name)}</NotShown>;
  if (!made.trim()) return <NotShown>This file is empty.</NotShown>;
  if (markdown && made.length <= PIECE) {
    return <div className="h-full overflow-auto p-4 [overflow-wrap:anywhere] sm:p-8"><div className="mx-auto max-w-3xl"><MarkdownViewer markdown={made} /></div></div>;
  }
  return (
    <div className="h-full overflow-auto p-3 sm:p-6">
      <pre className="whitespace-pre-wrap font-mono text-sm leading-relaxed text-slate-200 [overflow-wrap:anywhere]">{made.slice(0, shown)}</pre>
      {made.length > shown && (
        <button type="button" onClick={() => setShown(shown + PIECE)} className="mt-3 min-h-11 w-full rounded-lg border border-white/10 bg-white/5 px-4 text-sm text-slate-200 hover:bg-white/10">Show more</button>
      )}
    </div>
  );
}

/** Any file of a workspace, shown to look at. There is never an empty screen: what can not be shown says why. */
export function FilePreview({ url, name }: { url: string; name: string }) {
  const kind = previewKind(name);
  return (
    <Suspense fallback={<Waiting />}>
      {kind === 'image' ? <ImageViewer url={url} name={name} />
        : kind === 'audio' || kind === 'video' ? <MediaViewer url={url} name={name} video={kind === 'video'} />
        : kind === 'pdf' ? <PdfViewer url={url} />
        : kind === 'word' || kind === 'opendocument' ? <Pages url={url} format={kind === 'word' ? 'docx' : 'odf'} />
        : kind === 'table' ? <ExcelViewer url={url} name={name} />
        : kind === 'slides' ? <Slides url={url} />
        : kind === 'archive' ? <Packed url={url} />
        : <Words url={url} name={name} markdown={kind === 'markdown'} />}
    </Suspense>
  );
}
