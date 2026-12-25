import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronLeft, ChevronRight, Download, Loader2, Pause, Play, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { useBackCloses } from '../../hooks/useBackCloses';
import { errorText } from '../../lib/errorText';
import { saveBlob } from '../../lib/saveFile';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';
import { photoDay } from './photoDates';
import { usePhotoUrl } from './usePhotoUrl';

const SHOW_SECONDS = 5;
const SWIPE_PX = 50;
const ROUND = 'flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-black/50 text-white hover:bg-black/70 disabled:opacity-30';

/** One photo over the whole screen: swipe, arrow keys or buttons for the next, play them as a show, or save one. */
export default function PhotoViewer({ photos, start, onClose, onNearEnd }: {
  photos: MemoryPhoto[];
  start: number;
  onClose: () => void;
  /** The last few are being shown: the page can fetch more. */
  onNearEnd?: () => void;
}) {
  const [at, setAt] = useState(start);
  const [playing, setPlaying] = useState(false);
  const [saving, setSaving] = useState(false);
  const from = useRef<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const photo = photos[Math.min(at, photos.length - 1)];
  const { url, failed, retry } = usePhotoUrl(photo, 2048);
  useBackCloses(onClose);

  const go = useCallback((by: number) => setAt((now) => Math.max(0, Math.min(photos.length - 1, now + by))), [photos.length]);
  const last = at >= photos.length - 1;

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    const scroll = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = scroll;
      before?.focus?.();
    };
  }, []);

  useEffect(() => {
    if (photos.length - at <= 5) onNearEnd?.();
  }, [at, photos.length, onNearEnd]);

  // The next one comes a while after this one is really on screen, not while it still loads.
  useEffect(() => {
    if (!playing || (!url && !failed)) return undefined;
    const timer = window.setTimeout(() => (last ? setPlaying(false) : go(1)), SHOW_SECONDS * 1000);
    return () => window.clearTimeout(timer);
  }, [playing, url, failed, last, go]);

  const save = async () => {
    setSaving(true);
    try {
      await saveBlob(await api.getMemoryPhoto(photo.source, photo.id, { original: true }), photo.name);
    } catch (error) {
      toast.error(errorText(error, 'The photo could not be saved'));
    } finally {
      setSaving(false);
    }
  };

  // On the page itself: inside a glass panel, "fixed" would mean that panel and not the screen.
  return createPortal(
    <div
      ref={box} role="dialog" aria-modal="true" aria-label="Family photo" tabIndex={-1} data-testid="photo-viewer"
      className="fixed inset-0 z-[100] flex flex-col bg-black outline-none"
      style={{ paddingTop: 'env(safe-area-inset-top)', paddingBottom: 'env(safe-area-inset-bottom)' }}
      onKeyDown={(event) => {
        if (event.key === 'ArrowRight') go(1);
        else if (event.key === 'ArrowLeft') go(-1);
        else if (event.key === 'Escape') onClose();
        else if (event.key === 'Tab') {
          const buttons = [...(box.current?.querySelectorAll<HTMLElement>('button:not(:disabled)') ?? [])];
          const edge = event.shiftKey ? buttons[0] : buttons[buttons.length - 1];
          if (document.activeElement === edge || document.activeElement === box.current) {
            event.preventDefault();
            (event.shiftKey ? buttons[buttons.length - 1] : buttons[0])?.focus();
          }
        }
      }}
    >
      <div className="flex items-start gap-2 p-3">
        <div className="min-w-0 flex-1 py-1 text-white">
          <p className="text-sm font-semibold" data-testid="photo-viewer-day">{photoDay(photo.taken)}</p>
          <p className="text-xs text-white/70">{photo.source === 'family' ? 'Family photos' : 'My photos'}</p>
        </div>
        <button type="button" onClick={() => void save()} disabled={saving} aria-label="Save this photo" className={ROUND}>
          {saving ? <Loader2 size={20} className="animate-spin" aria-hidden /> : <Download size={20} aria-hidden />}
        </button>
        <button type="button" onClick={onClose} aria-label="Close" className={ROUND}><X size={22} aria-hidden /></button>
      </div>
      <div
        className="flex min-h-0 flex-1 items-center justify-center overflow-hidden"
        onPointerDown={(event) => { from.current = event.clientX; }}
        onPointerUp={(event) => {
          const moved = from.current === null ? 0 : event.clientX - from.current;
          from.current = null;
          if (Math.abs(moved) > SWIPE_PX) go(moved < 0 ? 1 : -1);
        }}
        style={{ touchAction: 'pan-y pinch-zoom' }}
      >
        {url ? (
          <img src={url} alt={`Taken on ${photoDay(photo.taken)}`} draggable={false} className="max-h-full max-w-full select-none object-contain" />
        ) : failed ? (
          <div className="p-6 text-center text-sm text-white">
            <p>This photo could not be loaded.</p>
            <button type="button" onClick={retry} className="mt-3 min-h-11 rounded-xl bg-white/15 px-4 font-semibold">Try again</button>
          </div>
        ) : <Loader2 size={32} className="animate-spin text-white/70" aria-label="Loading the photo" />}
      </div>
      <div className="flex items-center justify-center gap-4 p-3">
        <button type="button" onClick={() => go(-1)} disabled={at === 0} aria-label="Previous photo" className={ROUND}><ChevronLeft size={24} aria-hidden /></button>
        <button type="button" onClick={() => setPlaying((on) => !on)} disabled={last && !playing} aria-label={playing ? 'Pause the slideshow' : 'Play as a slideshow'} className={ROUND}>
          {playing ? <Pause size={22} aria-hidden /> : <Play size={22} aria-hidden />}
        </button>
        <button type="button" onClick={() => go(1)} disabled={last} aria-label="Next photo" className={ROUND}><ChevronRight size={24} aria-hidden /></button>
      </div>
    </div>,
    document.body,
  );
}
