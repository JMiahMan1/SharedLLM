import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import * as pdfjs from 'pdfjs-dist/legacy/build/pdf.mjs';
import type { PDFDocumentProxy } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url';
import PasswordField from '../../ui/PasswordField';
import { NotShown } from './NotShown';
import { ZoomBar } from './ZoomBar';

// The "legacy" build is the same program for browsers that are a year or more old, like the one inside an Android app.
pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/** Letters for files that do not bring their own, tick marks and symbols among them. */
const FONTS = import.meta.glob<string>('/node_modules/pdfjs-dist/standard_fonts/*.{pfb,ttf}', { query: '?url', import: 'default' });

class FontFiles {
  async fetch({ filename }: { filename: string }): Promise<Uint8Array> {
    const load = FONTS[`/node_modules/pdfjs-dist/standard_fonts/${filename}`];
    if (!load) throw new Error(`no font ${filename}`);
    return new Uint8Array(await (await fetch(await load())).arrayBuffer());
  }
}

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 5;
/** Phones refuse to draw on anything larger. */
const MOST_PIXELS = 12_000_000;

interface PageProps {
  doc: PDFDocumentProxy;
  number: number;
  /** How wide the page is on the screen. */
  width: number;
  /** Height by width of the first page, until this one is known. */
  ratio: number;
}

/** One page. It is drawn when it comes near the screen and let go when it is far, so a book does not fill the memory. */
function PdfPage({ doc, number, width, ratio }: PageProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const [own, setOwn] = useState(ratio);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    const watch = new IntersectionObserver((seen) => setNear(seen[seen.length - 1].isIntersecting), { rootMargin: '800px 0px' });
    watch.observe(box);
    return () => watch.disconnect();
  }, []);

  useEffect(() => {
    const box = boxRef.current;
    if (!near || !box || width <= 0) return undefined;
    let gone = false;
    let stop = () => {};
    // While someone is zooming the old drawing is stretched; it is drawn again when they have settled.
    const wait = window.setTimeout(async () => {
      try {
        const page = await doc.getPage(number);
        if (gone) return;
        const plain = page.getViewport({ scale: 1 });
        setOwn(plain.height / plain.width);
        const height = width * (plain.height / plain.width);
        const sharp = Math.min(window.devicePixelRatio || 1, 3, Math.sqrt(MOST_PIXELS / (width * height)));
        const viewport = page.getViewport({ scale: (width / plain.width) * sharp });
        const canvas = document.createElement('canvas');
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.className = 'block h-full w-full';
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', `Page ${number}`);
        const task = page.render({ canvasContext: canvas.getContext('2d')!, viewport });
        stop = () => task.cancel();
        await task.promise;
        if (!gone) box.replaceChildren(canvas);
        page.cleanup();
      } catch (e: unknown) {
        if (!gone && (e as Error)?.name !== 'RenderingCancelledException') setFailed(true);
      }
    }, box.childElementCount ? 200 : 0);
    return () => { gone = true; window.clearTimeout(wait); stop(); };
  }, [doc, number, near, width]);

  useEffect(() => {
    if (!near) boxRef.current?.replaceChildren();
  }, [near]);

  return (
    <div className="relative mx-auto mb-3 bg-white shadow-lg" style={{ width, height: width * own }} data-pdf-page={number}>
      <div ref={boxRef} className="h-full w-full" />
      {failed && <p className="absolute inset-0 flex items-center justify-center p-4 text-center text-sm text-slate-700">Page {number} could not be drawn.</p>}
    </div>
  );
}

function why(error: unknown): string {
  const name = (error as Error)?.name;
  if (name === 'InvalidPDFException') return 'This file is damaged or is not a PDF.';
  return `This PDF could not be opened: ${(error as Error)?.message || 'unknown error'}`;
}

/** A PDF, drawn by the page itself: phones and the Android app have nothing built in that shows one inside a page. */
export function PdfViewer({ url }: { url: string }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [opened, setOpened] = useState<{ doc: PDFDocumentProxy; ratio: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ask, setAsk] = useState<{ again: boolean; answer: (word: string) => void } | null>(null);
  const [word, setWord] = useState('');
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState(1);

  useEffect(() => {
    if (!url) return undefined;
    let gone = false;
    let close = () => {};
    (async () => {
      try {
        const data = new Uint8Array(await (await fetch(url)).arrayBuffer());
        if (gone) return;
        const task = pdfjs.getDocument({ data, StandardFontDataFactory: FontFiles, useWorkerFetch: false });
        // Closing frees the document in the worker, where it would otherwise stay.
        close = () => { void task.destroy(); };
        task.onPassword = (answer: (word: string) => void, reason: number) => {
          if (!gone) setAsk({ again: reason === pdfjs.PasswordResponses.INCORRECT_PASSWORD, answer });
        };
        const doc = await task.promise;
        const first = (await doc.getPage(1)).getViewport({ scale: 1 });
        if (gone) return;
        setAsk(null);
        setOpened({ doc, ratio: first.height / first.width });
      } catch (e: unknown) {
        if (!gone) setError(why(e));
      }
    })();
    return () => { gone = true; close(); };
  }, [url]);

  useEffect(() => {
    const box = scrollRef.current;
    if (!box) return undefined;
    const measure = () => setWidth(Math.min(box.clientWidth - 16, 1000));
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(box);
    return () => watch.disconnect();
  }, []);

  /** Zoom around the middle of what is on the screen, not around the top of the document. */
  const zoomTo = useCallback((next: number) => {
    const box = scrollRef.current;
    if (!box) return;
    const middle = { x: (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth, y: (box.scrollTop + box.clientHeight / 2) / box.scrollHeight };
    setZoom(next);
    requestAnimationFrame(() => {
      box.scrollLeft = middle.x * box.scrollWidth - box.clientWidth / 2;
      box.scrollTop = middle.y * box.scrollHeight - box.clientHeight / 2;
    });
  }, []);

  const zoomNow = useRef(zoom);
  useEffect(() => { zoomNow.current = zoom; }, [zoom]);
  useEffect(() => {
    const box = scrollRef.current;
    if (!box) return undefined;
    let start: { apart: number; zoom: number } | null = null;
    const apart = (e: TouchEvent) => Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    const down = (e: TouchEvent) => { start = e.touches.length === 2 ? { apart: apart(e), zoom: zoomNow.current } : null; };
    const move = (e: TouchEvent) => {
      if (!start || e.touches.length !== 2) return;
      e.preventDefault();
      zoomTo(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, start.zoom * (apart(e) / start.apart))));
    };
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      zoomTo(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoomNow.current * (e.deltaY < 0 ? 1.1 : 0.9))));
    };
    box.addEventListener('touchstart', down, { passive: true });
    box.addEventListener('touchmove', move, { passive: false });
    box.addEventListener('wheel', wheel, { passive: false });
    return () => {
      box.removeEventListener('touchstart', down);
      box.removeEventListener('touchmove', move);
      box.removeEventListener('wheel', wheel);
    };
  }, [zoomTo]);

  const pages = opened?.doc.numPages ?? 0;
  return (
    <div className="relative h-full w-full bg-[#1a1f2e]">
      <div ref={scrollRef} className="h-full w-full overflow-auto custom-scrollbar p-2" style={{ scrollBehavior: 'auto' }} data-testid="pdf-pages">
        {error || !url ? (
          <NotShown>{error ?? 'This PDF could not be loaded. Close it and open it again.'}</NotShown>
        ) : ask ? (
          <form
            className="mx-auto flex h-full max-w-sm flex-col justify-center gap-3 p-4"
            onSubmit={(e) => { e.preventDefault(); ask.answer(word); setWord(''); }}
          >
            <label className="text-sm text-slate-200" htmlFor="pdf-password">
              {ask.again ? 'That was not the right password. Try again.' : 'This PDF is protected with a password.'}
            </label>
            <PasswordField id="pdf-password" autoComplete="off" value={word} onChange={(e) => setWord(e.target.value)} className="min-h-11 w-full rounded-lg border border-white/10 bg-black/40 px-3 text-base text-white outline-none focus:border-indigo-500" />
            <button type="submit" disabled={!word} className="min-h-11 rounded-lg bg-indigo-600 px-4 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-40">Open</button>
          </form>
        ) : !opened ? (
          <div role="status" className="flex h-full items-center justify-center text-sm text-slate-300"><Loader2 size={16} className="mr-2 animate-spin" /> Opening the PDF...</div>
        ) : (
          <>
            <p className="mb-2 text-center text-xs text-slate-300">{pages === 1 ? '1 page' : `${pages} pages`}</p>
            <div className="mx-auto pb-16" style={{ width: Math.max(width, width * zoom) }}>
              {Array.from({ length: pages }, (_, i) => (
                <PdfPage key={i} doc={opened.doc} number={i + 1} width={width * zoom} ratio={opened.ratio} />
              ))}
            </div>
          </>
        )}
      </div>
      {opened && <ZoomBar zoom={zoom} onZoom={zoomTo} min={MIN_ZOOM} max={MAX_ZOOM} />}
    </div>
  );
}
