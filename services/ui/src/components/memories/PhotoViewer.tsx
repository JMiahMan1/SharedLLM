import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Download, EyeOff, Heart, Loader2, MessageCircle, MoreVertical, Pause, Play, Users, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import { useBackCloses } from '../../hooks/useBackCloses';
import { errorText } from '../../lib/errorText';
import { saveBlob } from '../../lib/saveFile';
import { api } from '../../services/api';
import type { MemoryAlbum, MemoryMarks, MemoryPhoto } from '../../types/api';
import { useReducedMotion } from '../gallery/useReducedMotion';
import MarksPanel from './MarksPanel';
import { photoDay } from './photoDates';
import SendToFrame from './SendToFrame';
import { usePhotoUrl } from './usePhotoUrl';

const SHOW_SECONDS = 5;
const SWIPE_PX = 50;
const TAP_PX = 10;
const ROUND = 'relative flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-black/50 text-white hover:bg-black/70 disabled:opacity-30';
const CHOICE = 'flex min-h-12 w-full items-center gap-3 rounded-xl bg-white/5 px-4 py-2 text-left text-sm font-medium text-white hover:bg-white/10 disabled:opacity-50';

function Count({ children }: { children: number }) {
  return <span className="absolute -right-1 -top-1 flex h-5 min-w-5 items-center justify-center rounded-full bg-rose-600 px-1 text-[11px] font-bold leading-none" aria-hidden>{children}</span>;
}

/**
 * One photo over the whole screen: swipe, arrow keys or buttons for the next, play them as a show,
 * give a heart, write something, or save it. A story plays by itself and is moved through by tapping.
 */
export default function PhotoViewer({ photos, start, onClose, onNearEnd, story }: {
  photos: MemoryPhoto[];
  start: number;
  onClose: () => void;
  /** The last few are being shown: the page can fetch more. */
  onNearEnd?: () => void;
  story?: { title: string; subtitle: string };
}) {
  const { user } = useAuth();
  const parent = Boolean(user?.is_admin || user?.family_role === 'father' || user?.family_role === 'mother');
  const cache = useQueryClient();
  const [at, setAt] = useState(start);
  const [playing, setPlaying] = useState(Boolean(story));
  const [saving, setSaving] = useState(false);
  const [panel, setPanel] = useState<'words' | 'more' | null>(null);
  const [showAlbumPicker, setShowAlbumPicker] = useState(false);
  const albumsQuery = useQuery({ queryKey: ['memory-albums'], queryFn: () => api.getMemoryAlbums(), enabled: panel === 'more' && showAlbumPicker });
  const [everyone, setEveryone] = useState(false);
  const [busy, setBusy] = useState(false);
  /** What changed while this was open; the page's own list is older. */
  const [marked, setMarked] = useState<Record<string, MemoryMarks>>({});
  const changed = useRef(false);
  const from = useRef<{ x: number; y: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const picture = useRef<HTMLImageElement>(null);
  const calm = useReducedMotion();
  const photo = photos[Math.min(at, photos.length - 1)];
  const key = `${photo.source}:${photo.id}`;
  const { url, failed, retry } = usePhotoUrl(photo, 2048);
  usePhotoUrl(photos[Math.min(at + 1, photos.length - 1)], 2048, Boolean(url)); // the browser keeps the next one ready
  useBackCloses(onClose);

  const asked = useQuery({ queryKey: ['memory-marks', photo.source, photo.id], queryFn: () => api.getMemoryMarks(photo), enabled: panel === 'words', gcTime: 0 });
  const marks = marked[key] ?? asked.data;
  const hearted = marks ? marks.hearted : Boolean(photo.hearted);
  const hearts = marks ? marks.hearts.length : photo.hearts ?? 0;
  const words = marks ? marks.words.length : photo.words ?? 0;

  const go = useCallback((by: number) => {
    setPanel(null);
    setAt((now) => Math.max(0, Math.min(photos.length - 1, now + by)));
  }, [photos.length]);
  const last = at >= photos.length - 1;
  const play = () => {
    if (!playing && last) setAt(0);
    setPlaying((on) => !on);
  };

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    const scroll = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = scroll;
      before?.focus?.();
      if (changed.current) {
        void cache.invalidateQueries({ queryKey: ['memories-photos'] });
        void cache.invalidateQueries({ queryKey: ['memories-stories'] });
      }
    };
  }, [cache]);

  useEffect(() => {
    if (photos.length - at <= 5) onNearEnd?.();
  }, [at, photos.length, onNearEnd]);

  // The next one comes a while after this one is really on screen, not while it still loads or somebody writes.
  const running = playing && !panel && !busy;
  useEffect(() => {
    if (!running || (!url && !failed)) return undefined;
    const timer = window.setTimeout(() => (last ? setPlaying(false) : go(1)), SHOW_SECONDS * 1000);
    return () => window.clearTimeout(timer);
  }, [running, url, failed, last, go]);

  // A story breathes: every picture comes in softly and moves a little, in turns closer and further away.
  useEffect(() => {
    if (!url || !story || calm) return undefined;
    const closer = at % 2 === 0;
    const move = picture.current?.animate?.(
      [{ transform: `scale(${closer ? 1 : 1.07})`, opacity: 0 }, { opacity: 1, offset: 0.12 }, { transform: `scale(${closer ? 1.07 : 1})`, opacity: 1 }],
      { duration: (SHOW_SECONDS + 1) * 1000, easing: 'linear', fill: 'both' },
    );
    return () => move?.cancel();
  }, [url, story, calm, at]);

  const change = async (doing: () => Promise<MemoryMarks>, sorry: string): Promise<boolean> => {
    setBusy(true);
    try {
      const now = await doing();
      changed.current = true;
      setMarked((all) => ({ ...all, [key]: now }));
      return true;
    } catch (error) {
      toast.error(errorText(error, sorry));
      return false;
    } finally {
      setBusy(false);
    }
  };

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

  const share = async () => {
    setBusy(true);
    try {
      const { new: added } = await api.shareMemoryPhoto(photo.id);
      changed.current = true;
      toast.success(added ? 'The family has a copy now' : 'The family has this photo already');
      setPanel(null);
    } catch (error) {
      toast.error(errorText(error, 'The photo could not be shared'));
    } finally {
      setBusy(false);
    }
  };

  const hide = async (what: 'photo' | 'day') => {
    setBusy(true);
    try {
      await api.hideMemory(photo, what, everyone);
      changed.current = true;
      toast.success(what === 'day' ? 'That day will not come up as a memory' : 'This photo will not come up as a memory');
      if (last) setPanel(null);
      else go(1);
    } catch (error) {
      toast.error(errorText(error, 'That could not be kept'));
    } finally {
      setBusy(false);
    }
  };

  const onPointerUp = (event: React.PointerEvent) => {
    const began = from.current;
    from.current = null;
    if (!began) return;
    const moved = event.clientX - began.x;
    if (Math.abs(moved) > SWIPE_PX) go(moved < 0 ? 1 : -1);
    else if (panel) setPanel(null);
    else if (story && Math.abs(moved) < TAP_PX && Math.abs(event.clientY - began.y) < TAP_PX) {
      const part = event.clientX / window.innerWidth;
      if (part < 1 / 3) go(-1);
      else if (part > 2 / 3) go(1);
      else play();
    }
  };

  // Heard on the whole page: a button that switches off takes the focus with it, and the keys must still work.
  const onKey = (event: KeyboardEvent) => {
    const writing = event.target instanceof HTMLTextAreaElement;
    if (event.key === 'ArrowRight' && !writing) go(1);
    else if (event.key === 'ArrowLeft' && !writing) go(-1);
    else if (event.key === 'Escape') (panel ? () => setPanel(null) : onClose)();
    else if (event.key === 'Tab') {
      const stops = [...(box.current?.querySelectorAll<HTMLElement>('button:not(:disabled), textarea, input') ?? [])];
      const edge = event.shiftKey ? stops[0] : stops[stops.length - 1];
      if (document.activeElement === edge || !box.current?.contains(document.activeElement) || document.activeElement === box.current) {
        event.preventDefault();
        (event.shiftKey ? stops[stops.length - 1] : stops[0])?.focus();
      }
    }
  };
  const latestKey = useRef(onKey);
  useEffect(() => {
    latestKey.current = onKey;
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => latestKey.current(event);
    window.addEventListener('keydown', listen);
    return () => window.removeEventListener('keydown', listen);
  }, []);

  // On the page itself: inside a glass panel, "fixed" would mean that panel and not the screen.
  return createPortal(
    <div
      ref={box} role="dialog" aria-modal="true" aria-label={story ? `${story.title}, ${story.subtitle}` : 'Family photo'} tabIndex={-1} data-testid="photo-viewer"
      className="fixed inset-0 isolate z-[100] flex flex-col overflow-hidden bg-black outline-none"
      style={{ paddingTop: 'env(safe-area-inset-top)', paddingBottom: 'env(safe-area-inset-bottom)' }}
    >
      {story && url && <img src={url} alt="" aria-hidden data-testid="story-backdrop" className="pointer-events-none absolute inset-0 -z-10 h-full w-full scale-110 object-cover opacity-50 blur-2xl" />}
      {story && (
        <div className="flex gap-1 px-3 pt-3" aria-hidden data-testid="story-progress">
          {photos.map((one, index) => (
            <span key={`${one.source}:${one.id}`} className={`h-1 min-w-0 flex-1 rounded-full ${index <= at ? 'bg-white' : 'bg-white/30'}`} />
          ))}
        </div>
      )}
      <div className="flex items-start gap-2 p-3">
        <div className="min-w-0 flex-1 py-1 text-white">
          {story && <p className="break-words text-base font-bold leading-tight" data-testid="story-title">{story.title}</p>}
          <p className={`text-sm ${story ? 'text-white/90' : 'font-semibold'}`} data-testid="photo-viewer-day">{photoDay(photo.taken)}</p>
          <p className="text-xs text-white/70">{photo.source === 'family' ? 'Family photos' : 'My photos'}</p>
        </div>
        <button type="button" onClick={() => setPanel(panel === 'more' ? null : 'more')} aria-label="More" aria-expanded={panel === 'more'} className={ROUND}><MoreVertical size={20} aria-hidden /></button>
        <button type="button" onClick={onClose} aria-label="Close" className={ROUND}><X size={22} aria-hidden /></button>
      </div>
      <div
        className="flex min-h-0 flex-1 items-center justify-center overflow-hidden"
        onPointerDown={(event) => { from.current = { x: event.clientX, y: event.clientY }; }}
        onPointerUp={onPointerUp}
        style={{ touchAction: 'pan-y pinch-zoom' }}
      >
        {url ? (
          <img ref={picture} src={url} alt={`Taken on ${photoDay(photo.taken)}`} draggable={false} className="max-h-full max-w-full select-none object-contain" />
        ) : failed ? (
          <div className="p-6 text-center text-sm text-white">
            <p>This photo could not be loaded.</p>
            <button type="button" onClick={retry} className="mt-3 min-h-11 rounded-xl bg-white/15 px-4 font-semibold">Try again</button>
          </div>
        ) : <Loader2 size={32} className="animate-spin text-white/70" aria-label="Loading the photo" />}
      </div>
      {panel && (
        <div className="max-h-[60%] shrink-0 overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/10 bg-slate-950 p-4" data-testid="photo-viewer-panel">
          {panel === 'words' ? (
            <MarksPanel
              key={key} marks={marks} failed={asked.isError} own={photo.source === 'mine'} busy={busy} onRetry={() => void asked.refetch()}
              onWrite={(text) => change(() => api.writeOnMemory(photo, text), 'That could not be added')}
              onErase={(id) => void change(() => api.eraseFromMemory(photo, id), 'That could not be taken back')}
            />
          ) : (
            <div className="space-y-2">
              <button type="button" onClick={() => void save()} disabled={saving} className={CHOICE}>
                {saving ? <Loader2 size={18} className="shrink-0 animate-spin" aria-hidden /> : <Download size={18} className="shrink-0" aria-hidden />} Save this photo
              </button>
              {photo.source === 'mine' && (
                <button type="button" onClick={() => void share()} disabled={busy} className={CHOICE}>
                  <Users size={18} className="shrink-0" aria-hidden />
                  <span>Share with the family<span className="block text-xs font-normal text-slate-400">Puts a copy in the family photos. Your own stays yours.</span></span>
                </button>
              )}
              <button type="button" onClick={() => setShowAlbumPicker((v) => !v)} className={CHOICE}>
                <span className="shrink-0 text-lg leading-none" aria-hidden>+</span>
                <span>Add to an album<span className="block text-xs font-normal text-slate-400">Keep this photo in a family album.</span></span>
              </button>
              {showAlbumPicker && (
                <div className="rounded-xl border border-white/10 bg-slate-900/80 p-3">
                  <p className="mb-2 text-sm font-medium text-white">Choose an album</p>
                  {(albumsQuery.data?.albums ?? []).length === 0 && <p className="text-sm text-slate-400">No albums yet. Make one from the Memories page.</p>}
                  <div className="space-y-1">
                    {(albumsQuery.data?.albums ?? []).map((a: MemoryAlbum) => (
                      <button
                        key={a.id}
                        type="button"
                        className="flex min-h-11 w-full items-center rounded-lg px-3 py-2 text-left text-sm text-slate-200 hover:bg-white/10"
                        onClick={async () => {
                          try {
                            if (photo.source === 'mine') {
                              const shared = await api.shareMemoryPhoto(photo.id);
                              if (shared.family_id) {
                                await api.addPhotoToMemoryAlbum(a.id, { photo_id: shared.family_id, source: 'family' });
                                toast.success('Shared and added to album');
                              } else {
                                toast('Shared to family. Open Family photos to add the shared copy to an album.', { icon: 'i' });
                              }
                              await cache.invalidateQueries({ queryKey: ['memory-albums'] });
                              await cache.invalidateQueries({ queryKey: ['memory-album-photos', a.id] });
                              setShowAlbumPicker(false);
                              return;
                            }
                            await api.addPhotoToMemoryAlbum(a.id, { photo_id: photo.id, source: photo.source });
                            toast.success('Added to album');
                            await cache.invalidateQueries({ queryKey: ['memory-albums'] });
                            await cache.invalidateQueries({ queryKey: ['memory-album-photos', a.id] });
                            setShowAlbumPicker(false);
                          } catch (e: any) {
                            const msg = String(e?.response?.data?.detail || e?.message || '');
                            toast.error(msg || errorText(e, 'Could not add to album'));
                          }
                        }}
                      >
                        <span className="truncate">{a.title}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <SendToFrame photo={photo} className={CHOICE} />
              <button type="button" onClick={() => void hide('photo')} disabled={busy} className={CHOICE}><EyeOff size={18} className="shrink-0" aria-hidden /> Do not show this photo as a memory</button>
              <button type="button" onClick={() => void hide('day')} disabled={busy} className={CHOICE}><EyeOff size={18} className="shrink-0" aria-hidden /> Do not show this day as a memory</button>
              {parent && (
                <label className="flex min-h-11 items-center gap-3 px-4 text-sm text-slate-200">
                  <input type="checkbox" checked={everyone} onChange={(event) => setEveryone(event.target.checked)} className="h-5 w-5 shrink-0" /> Hide it for everyone in the family
                </label>
              )}
              <p className="px-4 text-xs text-slate-400">Hidden photos stay in the gallery and can be brought back below the stories.</p>
            </div>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center justify-center gap-3 p-3">
        <button
          type="button" aria-label={hearted ? 'Take the heart back' : 'Give a heart'} aria-pressed={hearted} disabled={busy} className={ROUND}
          onClick={() => void change(() => api.heartMemory(photo, !hearted), 'The heart could not be kept')}
        >
          <Heart size={22} className={hearted ? 'fill-rose-500 text-rose-500' : ''} aria-hidden />{hearts > 0 && <Count>{hearts}</Count>}
        </button>
        <button type="button" onClick={() => go(-1)} disabled={at === 0} aria-label="Previous photo" className={ROUND}><ChevronLeft size={24} aria-hidden /></button>
        <button type="button" onClick={play} disabled={photos.length < 2} aria-label={playing ? 'Pause the slideshow' : 'Play as a slideshow'} className={ROUND}>
          {playing ? <Pause size={22} aria-hidden /> : <Play size={22} aria-hidden />}
        </button>
        <button type="button" onClick={() => go(1)} disabled={last} aria-label="Next photo" className={ROUND}><ChevronRight size={24} aria-hidden /></button>
        <button type="button" onClick={() => setPanel(panel === 'words' ? null : 'words')} aria-label={words ? `What was written (${words})` : 'Write something'} aria-expanded={panel === 'words'} className={ROUND}>
          <MessageCircle size={22} aria-hidden />{words > 0 && <Count>{words}</Count>}
        </button>
      </div>
    </div>,
    document.body,
  );
}
