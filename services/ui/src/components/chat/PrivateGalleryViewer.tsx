import { useCallback, useEffect, useRef, useState, type FormEvent, type PointerEvent as ReactPointerEvent, type WheelEvent as ReactWheelEvent } from 'react';
import { ChevronLeft, ChevronRight, Clapperboard, Download, Eye, Heart, ImageMinus, Loader2, Lock, MapPin, MessageSquare, Mic, Pencil, Play, SendHorizontal, Trash2, Undo2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { GalleryItemStats } from '../../lib/beloved/activity';
import type { PrivateVault } from '../../lib/privateChatCrypto';
import { downloadBlobUrl } from '../../lib/artifactKinds';
import { formatDuration, playVideoWithSoundFallback } from '../../lib/privateVideoMedia';
import { prepareMediaPlayback } from '../../plugins/mediaSession';
import { timeLabel } from './chatModel';
import { galleryDownloadFilename, itemBlobs, shownPicture, stampLabel, type GalleryItem } from './privateGalleryModel';
import { errorText } from './privateChatModel';
import { NoSoundBadge, TapForSoundButton } from './PrivateVideo';
import { usePrivateVideo } from './usePrivateVideo';
import { noSave, usePrivatePicture } from './usePrivatePicture';

const MAX_ZOOM = 4;
const SWIPE_PX = 60;
/** How long a download's own object URL is kept before it is revoked (long enough for the Android saver). */
const DOWNLOAD_REVOKE_MS = 30_000;

/** Decrypt a neighbour ahead of time (shared with its tile), so swiping to it is instant. */
function Preload({ token, vault, item }: { token: string; vault: PrivateVault; item?: GalleryItem }) {
  const shown = item ? shownPicture(item) : { blob: '', mime: 'image/jpeg' };
  usePrivatePicture(token, shown.blob, shown.mime, vault, Boolean(item));
  return null;
}

interface View {
  scale: number;
  x: number;
  y: number;
}

const FIT: View = { scale: 1, x: 0, y: 0 };

/**
 * Pinch, double-tap and wheel zoom with panning, and horizontal swipes when
 * not zoomed in. Pointer events only, so a mouse, a pen and fingers all work.
 */
function useZoomSwipe(onSwipe: (direction: 1 | -1) => void, resetKey: string) {
  const [view, setView] = useState<View>(FIT);
  const [drag, setDrag] = useState(0);
  const [lastKey, setLastKey] = useState(resetKey);
  if (lastKey !== resetKey) {
    setLastKey(resetKey);
    setView(FIT);
    setDrag(0);
  }
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const start = useRef<{ view: View; distance: number; mid: { x: number; y: number }; at: { x: number; y: number } } | null>(null);
  const lastTap = useRef(0);

  const zoomAt = useCallback((scale: number, cx = 0, cy = 0) => {
    setView((current) => {
      const next = Math.min(MAX_ZOOM, Math.max(1, scale));
      if (next === 1) return FIT;
      // Keep the point under the finger (cx, cy from the centre) where it is.
      const k = next / current.scale;
      return { scale: next, x: cx - (cx - current.x) * k, y: cy - (cy - current.y) * k };
    });
  }, []);

  const centre = (el: HTMLElement, x: number, y: number) => {
    const box = el.getBoundingClientRect();
    return { x: x - box.left - box.width / 2, y: y - box.top - box.height / 2 };
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    // A button (play, previous, next) or a playing clip's controls keep their own taps:
    // capturing the pointer would send the click to the stage instead.
    if ((event.target as Element | null)?.closest?.('button, video')) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const points = [...pointers.current.values()];
    if (points.length === 2) {
      const [a, b] = points;
      start.current = {
        view,
        distance: Math.hypot(a.x - b.x, a.y - b.y),
        mid: centre(event.currentTarget, (a.x + b.x) / 2, (a.y + b.y) / 2),
        at: { x: 0, y: 0 },
      };
    } else if (points.length === 1) {
      start.current = { view, distance: 0, mid: { x: 0, y: 0 }, at: { x: event.clientX, y: event.clientY } };
    }
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLElement>) => {
    if (!pointers.current.has(event.pointerId) || !start.current) return;
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const points = [...pointers.current.values()];
    const begun = start.current;
    if (points.length >= 2 && begun.distance > 0) {
      const [a, b] = points;
      const scale = Math.min(MAX_ZOOM, Math.max(1, begun.view.scale * (Math.hypot(a.x - b.x, a.y - b.y) / begun.distance)));
      const k = scale / begun.view.scale;
      setView(scale === 1 ? FIT : { scale, x: begun.mid.x - (begun.mid.x - begun.view.x) * k, y: begun.mid.y - (begun.mid.y - begun.view.y) * k });
      return;
    }
    const dx = event.clientX - begun.at.x;
    const dy = event.clientY - begun.at.y;
    if (begun.view.scale > 1) setView({ ...begun.view, x: begun.view.x + dx, y: begun.view.y + dy });
    else if (Math.abs(dx) > Math.abs(dy)) setDrag(dx);
  };

  const onPointerUp = (event: ReactPointerEvent<HTMLElement>) => {
    const begun = start.current;
    const wasPinch = pointers.current.size >= 2;
    pointers.current.delete(event.pointerId);
    if (pointers.current.size > 0) {
      // One finger of a pinch lifted: carry on panning with the other.
      const [rest] = [...pointers.current.values()];
      start.current = { view, distance: 0, mid: { x: 0, y: 0 }, at: rest };
      return;
    }
    start.current = null;
    if (!begun || wasPinch) return;
    const dx = event.clientX - begun.at.x;
    const dy = event.clientY - begun.at.y;
    setDrag(0);
    if (begun.view.scale === 1 && Math.abs(dx) > SWIPE_PX && Math.abs(dx) > Math.abs(dy)) {
      onSwipe(dx < 0 ? 1 : -1);
      return;
    }
    if (Math.abs(dx) < 8 && Math.abs(dy) < 8) {
      const now = Date.now();
      if (now - lastTap.current < 300) {
        lastTap.current = 0;
        const at = centre(event.currentTarget, event.clientX, event.clientY);
        if (view.scale > 1) setView(FIT);
        else zoomAt(2.5, at.x, at.y);
      } else {
        lastTap.current = now;
      }
    }
  };

  const onWheel = (event: ReactWheelEvent<HTMLElement>) => {
    if (!event.ctrlKey && view.scale === 1) return;
    const at = centre(event.currentTarget, event.clientX, event.clientY);
    zoomAt(view.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15), at.x, at.y);
  };

  return {
    view,
    drag,
    zoomed: view.scale > 1,
    reset: () => setView(FIT),
    zoomIn: () => zoomAt(view.scale > 1 ? 1 : 2.5),
    handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp, onWheel },
  };
}

/**
 * One picture or clip full screen: swipe or use the arrows (keys or buttons)
 * to move through the gallery, pinch or double-tap to zoom, and comment on it.
 * Neighbours are decrypted ahead so moving to them is instant.
 */
export default function PrivateGalleryViewer({
  token,
  vault,
  items,
  index,
  onIndex,
  onClose,
  onChanged,
  onDelete,
  onRemoveEntry,
  onRemoveFromGallery,
  onSlideshow,
  onAnimate,
  onEdit,
  onRevert,
  editing = '',
  editorOpen = false,
  stats,
  myUser = '',
  onViewed,
  onToggleFavourite,
  previewAll = false,
  revealed = false,
  onReveal,
  onToggleEyesOnly,
}: {
  token: string;
  vault: PrivateVault;
  /** What the viewer moves through (the gallery as filtered). */
  items: GalleryItem[];
  index: number;
  onIndex: (index: number) => void;
  onClose: () => void;
  onChanged: () => void;
  onDelete: (messageId: number, blobs?: string[]) => Promise<void>;
  onRemoveEntry: (item: GalleryItem) => void;
  /** Take a picture sent in the chat out of the gallery (it stays in the chat). */
  onRemoveFromGallery?: (item: GalleryItem) => void;
  onSlideshow: (item: GalleryItem) => void;
  /** Create a scene or memory from this photo. */
  onAnimate?: (item: GalleryItem) => void;
  /** Edit a photo (always from its original): the edit is saved beside it, the original kept. */
  onEdit?: (item: GalleryItem) => void;
  /** Show an edited photo's original again. */
  onRevert?: (item: GalleryItem) => void;
  /** The blob of the photo whose edit is being opened or saved. */
  editing?: string;
  /** The editor is open over the viewer: its keys are its own. */
  editorOpen?: boolean;
  stats?: GalleryItemStats;
  myUser?: string;
  onViewed?: (itemId: string) => void;
  onToggleFavourite?: (itemId: string, nextFavourite: boolean) => void;
  /** Device-local "Preview ALL photos": show "our eyes only" items without blur. */
  previewAll?: boolean;
  /** Whether this item was already revealed in the gallery. */
  revealed?: boolean;
  /** Reveal this item after a tap/click on its blurred stage. */
  onReveal?: (item: GalleryItem) => void;
  /** Tag or untag this photo/clip "our eyes only" (a sealed gallery record). */
  onToggleEyesOnly?: (item: GalleryItem, next: boolean) => Promise<void> | void;
}) {
  const item = items[index];
  const lastViewedBlob = useRef('');
  useEffect(() => {
    if (!item?.blob || !onViewed || lastViewedBlob.current === item.blob) return;
    lastViewedBlob.current = item.blob;
    onViewed(item.blob);
  }, [item?.blob, onViewed]);
  const prev = index > 0 ? items[index - 1] : undefined;
  const next = index < items.length - 1 ? items[index + 1] : undefined;
  const [entering, setEntering] = useState<1 | -1 | 0>(0);
  const go = useCallback(
    (direction: 1 | -1) => {
      const target = index + direction;
      if (target < 0 || target >= items.length) return;
      setEntering(direction);
      onIndex(target);
    },
    [index, items.length, onIndex],
  );
  const zoom = useZoomSwipe(go, item?.blob ?? '');
  const shown = item ? shownPicture(item) : { blob: '', mime: 'image/jpeg' };
  const { url, failed } = usePrivatePicture(token, shown.blob, shown.mime, vault, Boolean(item));
  // A clip is decrypted only once its play button is pressed, and dropped when the viewer leaves it.
  const [playingBlob, setPlayingBlob] = useState('');
  const [localReveal, setLocalReveal] = useState('');
  const [downloadBusy, setDownloadBusy] = useState(false);
  const [confirmDownloadBlob, setConfirmDownloadBlob] = useState('');
  const [tagBusy, setTagBusy] = useState(false);
  const hidden = Boolean(item && item.eyesOnly && !previewAll && !revealed && localReveal !== item.blob && !item.audio);
  const confirmDownload = Boolean(item && confirmDownloadBlob === item.blob);
  const playing = Boolean(item?.video) && playingBlob === item?.blob && !hidden;
  const clip = usePrivateVideo(token, playing && item?.video ? item.video : null, vault);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [needsSoundTap, setNeedsSoundTap] = useState(false);
  const kind = item?.video ? 'video' : item?.audio ? 'voice note' : 'photo';

  useEffect(() => {
    const el = videoRef.current;
    if (!clip.url || !el) return;
    void prepareMediaPlayback();
    void playVideoWithSoundFallback(el, {
      startMuted: item?.video?.hasAudio === false,
      onMutedFallback: () => setNeedsSoundTap(true),
    });
  }, [clip.url, item?.video?.hasAudio]);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [showComments, setShowComments] = useState(true);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (editorOpen) return;
      const target = event.target as HTMLElement | null;
      const inField = target?.tagName === 'INPUT' || target?.tagName === 'TEXTAREA';
      if (event.key === 'Escape') {
        event.preventDefault();
        if (confirmDownload) {
          setConfirmDownloadBlob('');
          return;
        }
        onClose();
      }
      else if (inField) return;
      else if (event.key === 'ArrowRight') go(1);
      else if (event.key === 'ArrowLeft') go(-1);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose, go, editorOpen, confirmDownload]);

  if (!item) return null;

  const downloadCurrent = async () => {
    if (downloadBusy) return;
    setDownloadBusy(true);
    let objectUrl = '';
    const picture = shownPicture(item);
    const filename = galleryDownloadFilename(item, item.video ? item.video.mime : picture.mime);
    try {
      if (item.video) {
        objectUrl = await vault.videoUrl(item.video, (id) => api.getPrivateBlob(token, id));
      } else {
        const bytes = await api.getPrivateBlob(token, picture.blob);
        objectUrl = await vault.pictureUrl(bytes, picture.mime);
      }
      const url = objectUrl;
      objectUrl = '';
      downloadBlobUrl(url, filename);
      window.setTimeout(() => vault.revoke(url), DOWNLOAD_REVOKE_MS);
    } catch (error) {
      if (objectUrl) vault.revoke(objectUrl);
      toast.error(errorText(error, `Could not download this ${kind}.`));
    } finally {
      setDownloadBusy(false);
    }
  };

  const revealCurrent = () => {
    setLocalReveal(item.blob);
    onReveal?.(item);
  };

  const toggleEyesOnly = () => {
    if (!onToggleEyesOnly || tagBusy) return;
    setTagBusy(true);
    void Promise.resolve(onToggleEyesOnly(item, !item.eyesOnly)).finally(() => setTagBusy(false));
  };

  const comment = async (event: FormEvent) => {
    event.preventDefault();
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    try {
      const message = await vault.seal({ t: 'comment', blob: item.blob, text: body, sent_at: Math.floor(Date.now() / 1000) });
      const res = await api.sendPrivateMessage(token, message);
      if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || 'The comment was not sent');
      setText('');
      onChanged();
    } catch (error) {
      toast.error(errorText(error, 'The comment was not sent'));
    } finally {
      setSending(false);
    }
  };

  const transform = `translate3d(${zoom.view.x + zoom.drag}px, ${zoom.view.y}px, 0) scale(${zoom.view.scale})`;
  const moving = zoom.drag !== 0;

  const totalViews = stats?.total_views ?? 0;
  const anyFavourited = Boolean(stats?.favourited);
  const myFavourite = myUser ? Boolean(stats?.favourites?.[myUser]) : anyFavourited;

  return (
    <div
      className="fixed inset-0 z-[90] flex flex-col bg-[var(--ht-bg)]"
      role="dialog"
      aria-modal="true"
      aria-label={item.video ? 'Video' : item.audio ? 'Voice note' : 'Photo'}
      data-testid="private-gallery-viewer"
      {...noSave}
    >
      <Preload token={token} vault={vault} item={prev} />
      <Preload token={token} vault={vault} item={next} />
      <div className="flex flex-wrap shrink-0 items-start gap-2 px-2 pb-2 pt-[max(0.5rem,var(--safe-top))]">
        <div className="flex items-center gap-2 min-w-0 flex-1 basis-[200px]">
          <button type="button" onClick={onClose} aria-label="Back to the gallery" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20">
            <ChevronLeft size={20} />
          </button>
          <div className="min-w-0 flex-1">
            <p className="break-words text-sm font-semibold text-white">
              {item.own ? 'You' : item.actorName || 'Your partner'}
              <span className="ml-2 text-xs font-normal tabular-nums text-slate-400" data-testid="private-gallery-position">
                {index + 1} of {items.length}
              </span>
              {totalViews > 0 && (
                <span className="ml-2 text-xs font-normal tabular-nums text-slate-300" data-testid="private-gallery-views">
                  | Viewed {totalViews}×
                </span>
              )}
            </p>
            {item.entryId ? (
              <>
                <p className="break-words text-xs text-slate-300" data-testid="private-gallery-stamp">
                  {item.takenAt ? `Taken ${stampLabel(item.takenAt)}` : `Added ${stampLabel(item.at)}`}
                </p>
                <p className="break-words text-xs text-slate-400" data-testid="private-gallery-details">
                  {[
                    item.details?.source === 'between' ? 'From Between' : 'Added to the gallery',
                    item.name,
                    item.details?.camera,
                    item.details?.width && item.details?.height ? `${item.details.width}×${item.details.height}` : undefined,
                  ]
                    .filter(Boolean)
                    .join(' | ')}
                </p>
                {item.details?.gps && (
                  <p className="flex items-center gap-1 break-words text-xs text-slate-400" data-testid="private-gallery-place">
                    <MapPin size={11} aria-hidden /> {item.details.gps.lat.toFixed(4)}, {item.details.gps.lon.toFixed(4)}
                  </p>
                )}
              </>
            ) : (
              <>
                <p className="break-words text-xs text-slate-300" data-testid="private-gallery-stamp">
                  Sent {stampLabel(item.at)}
                </p>
                {item.takenAt && Math.abs(item.takenAt - item.at) > 60 && <p className="break-words text-xs text-slate-400">Taken {stampLabel(item.takenAt)}</p>}
              </>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 basis-auto">
          {onToggleFavourite && (
            <button
              type="button"
              onClick={() => onToggleFavourite(item.blob, !myFavourite)}
              aria-pressed={myFavourite}
              aria-label={myFavourite ? 'Remove from favourites' : 'Add to favourites'}
              title={myFavourite ? 'Favourited' : 'Favourite'}
              data-testid="private-gallery-favourite"
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition ${
                anyFavourited ? 'bg-rose-500/25 text-rose-300 hover:bg-rose-500/35' : 'bg-white/10 text-white hover:bg-white/20'
              }`}
            >
              <Heart size={18} className={anyFavourited ? 'fill-rose-400 text-rose-300' : ''} />
            </button>
          )}
          {!item.audio && onToggleEyesOnly && (
            <button
              type="button"
              onClick={toggleEyesOnly}
              disabled={tagBusy}
              aria-pressed={Boolean(item.eyesOnly)}
              aria-label={item.eyesOnly ? "Remove 'our eyes only' tag" : "Tag as 'our eyes only'"}
              title={item.eyesOnly ? "Our eyes only (tap to remove)" : 'Tag as our eyes only'}
              data-testid="private-gallery-eyes-only"
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition disabled:opacity-50 ${
                item.eyesOnly ? 'bg-amber-500/25 text-amber-100 ring-1 ring-amber-400/40 hover:bg-amber-500/35' : 'bg-white/10 text-white hover:bg-white/20'
              }`}
            >
              {tagBusy ? <Loader2 size={17} className="animate-spin" /> : item.eyesOnly ? <Lock size={17} /> : <Eye size={17} />}
            </button>
          )}
          {!item.audio && (
            <button
              type="button"
              onClick={() => {
                if (downloadBusy) return;
                if (item.eyesOnly) setConfirmDownloadBlob(item.blob);
                else void downloadCurrent();
              }}
              disabled={downloadBusy}
              aria-label={`Download this ${kind}`}
              title={item.eyesOnly ? 'Download (our eyes only)' : 'Download'}
              data-testid="private-gallery-download"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20 disabled:opacity-50"
            >
              {downloadBusy ? <Loader2 size={17} className="animate-spin" /> : <Download size={17} />}
            </button>
          )}
          <button
            type="button"
            onClick={() => onSlideshow(item)}
            aria-label="Slideshow from this one"
            title="Slideshow from this one"
            data-testid="private-gallery-viewer-slideshow"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20"
          >
            <Play size={17} className="ml-0.5" />
          </button>
          {!item.video && !item.audio && onAnimate && (
            <button
              type="button"
              onClick={() => onAnimate(item)}
              aria-label="Create a scene from this photo"
              title="Create a scene from this photo"
              data-testid="private-gallery-viewer-animate"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20"
            >
              <Clapperboard size={17} />
            </button>
          )}
          {!item.video && !item.audio && onEdit && (
            <button
              type="button"
              onClick={() => onEdit(item)}
              disabled={Boolean(editing)}
              aria-label={item.edit ? 'Edit again, from the original' : 'Edit this photo'}
              title={item.edit ? 'Edit again' : 'Edit'}
              data-testid="private-gallery-edit"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20 disabled:opacity-50"
            >
              {editing === item.blob ? <Loader2 size={17} className="animate-spin" /> : <Pencil size={17} />}
            </button>
          )}
          {!item.entryId && onRemoveFromGallery && (
            <button
              type="button"
              onClick={() => onRemoveFromGallery(item)}
              aria-label={`Remove this ${kind} from the gallery (it stays in the chat)`}
              title="Remove from gallery"
              data-testid="private-gallery-remove"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20"
            >
              <ImageMinus size={17} />
            </button>
          )}
          {(item.own || item.generated) && (
            <button
              type="button"
              onClick={() => (item.entryId ? onRemoveEntry(item) : void onDelete(item.messageId, itemBlobs(item)))}
              aria-label={`Delete this ${kind} for both of you`}
              data-testid="private-gallery-delete"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-rose-500/20 text-rose-100 hover:bg-rose-500/30"
            >
              <Trash2 size={17} />
            </button>
          )}
        </div>
      </div>

      <div
        className="relative flex min-h-0 flex-1 touch-none items-center justify-center overflow-hidden px-2 select-none"
        data-testid="private-gallery-stage"
        data-eyes-only={item.eyesOnly ? 'true' : undefined}
        data-hidden={hidden ? 'true' : undefined}
        {...(item.video && playing ? {} : zoom.handlers)}
      >
        <div
          key={`${item.blob}:${shown.blob}`}
          className={`flex h-full w-full items-center justify-center ${
            entering === 1 ? 'motion-safe:animate-[pg-in-right_220ms_ease-out]' : entering === -1 ? 'motion-safe:animate-[pg-in-left_220ms_ease-out]' : 'motion-safe:animate-[pg-fade_200ms_ease-out]'
          }`}
        >
          {item.video && clip.url ? (
            <div className="relative flex h-full w-full items-center justify-center">
              <video
                ref={videoRef}
                src={clip.url}
                poster={url || undefined}
                controls={!hidden}
                autoPlay={!hidden}
                playsInline
                aria-hidden={hidden || undefined}
                onVolumeChange={(event) => {
                  const el = event.currentTarget;
                  if (!el.muted && el.volume > 0) setNeedsSoundTap(false);
                }}
                controlsList="nodownload noremoteplayback"
                disablePictureInPicture
                disableRemotePlayback
                {...noSave}
                className={`h-full w-full select-none object-contain ${hidden ? 'pointer-events-none blur-2xl brightness-75' : ''}`}
                data-testid="private-gallery-video-playing"
              />
              {item.video.hasAudio === false && (
                <NoSoundBadge className="absolute left-3 top-3" testId="private-gallery-video-no-sound" />
              )}
              {needsSoundTap && item.video.hasAudio !== false && (
                <TapForSoundButton
                  onTap={() => {
                    const el = videoRef.current;
                    if (el) {
                      el.muted = false;
                      el.volume = 1;
                      void el.play().catch(() => {});
                    }
                    void prepareMediaPlayback();
                    setNeedsSoundTap(false);
                  }}
                  testId="private-gallery-video-unmute"
                  className="absolute bottom-16 left-1/2 z-10 -translate-x-1/2"
                />
              )}
            </div>
          ) : item.video && url ? (
            <button
              type="button"
              onClick={() => setPlayingBlob(item.blob)}
              disabled={playing}
              aria-label={item.video.duration ? `Play video, ${formatDuration(item.video.duration)}` : 'Play video'}
              className="relative flex max-h-full max-w-full items-center justify-center"
              data-testid="private-gallery-video-play"
            >
              <img
                src={url}
                alt=""
                {...noSave}
                aria-hidden={hidden || undefined}
                className={`pointer-events-none max-h-full max-w-full select-none object-contain [-webkit-touch-callout:none] ${hidden ? 'blur-2xl brightness-75' : ''}`}
              />
              {!hidden && (
                <span className="pointer-events-none absolute inset-0 flex items-center justify-center" aria-hidden>
                  <span className="flex h-16 w-16 items-center justify-center rounded-full bg-black/55 text-white ring-1 ring-white/30 backdrop-blur">
                    {playing ? <Loader2 size={24} className="animate-spin" /> : <Play size={28} className="ml-1 fill-white" />}
                  </span>
                </span>
              )}
              {playing && !hidden && (
                <span className="absolute inset-x-0 bottom-2 text-center text-xs text-white" role={clip.failed ? 'alert' : 'status'}>
                  {clip.failed || (clip.progress.count > 1 ? `Decrypting ${clip.progress.done} of ${clip.progress.count}` : 'Decrypting')}
                </span>
              )}
            </button>
          ) : item.audio && url ? (
            // A voice note plays here, decrypted in memory: no download, no picture to show.
            <div className="flex w-full max-w-md flex-col items-center gap-3 px-3" data-testid="private-gallery-audio">
              <span className="flex h-20 w-20 items-center justify-center rounded-full bg-white/10 text-white ring-1 ring-white/20" aria-hidden>
                <Mic size={30} />
              </span>
              <audio
                src={url}
                controls
                preload="metadata"
                controlsList="nodownload noplaybackrate"
                aria-label="Voice note"
                data-testid="private-gallery-audio-player"
                className="w-full"
                {...noSave}
              />
              {(item.audio.duration ?? 0) > 0 && (
                <p className="text-xs tabular-nums text-slate-400" data-testid="private-gallery-audio-duration">
                  {formatDuration(item.audio.duration ?? 0)}
                </p>
              )}
              {item.caption && <p className="text-center text-sm text-slate-200">{item.caption}</p>}
            </div>
          ) : url ? (
            <img
              src={url}
              alt={hidden ? '' : item.caption || 'Photo'}
              {...noSave}
              aria-hidden={hidden || undefined}
              data-testid="private-gallery-photo"
              style={{ transform, transition: moving ? 'none' : 'transform 180ms ease-out' }}
              className={`pointer-events-none max-h-full max-w-full select-none object-contain will-change-transform [-webkit-touch-callout:none] ${
                hidden ? 'blur-2xl brightness-75' : ''
              }`}
            />
          ) : failed ? (
            <p className="text-sm text-slate-400">This picture could not be opened.</p>
          ) : (
            <Loader2 size={24} className="animate-spin text-white/70" />
          )}
        </div>
        {hidden && (
          <button
            type="button"
            onClick={revealCurrent}
            aria-label="Our eyes only. Tap to reveal"
            data-testid="private-gallery-reveal"
            className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-slate-950/45 p-4 text-center text-white backdrop-blur-md"
          >
            <span className="flex h-14 w-14 items-center justify-center rounded-full bg-black/55 ring-1 ring-white/20" aria-hidden>
              <Lock size={24} />
            </span>
            <span className="text-sm font-semibold">Our eyes only</span>
            <span className="text-xs text-slate-300">Tap to reveal</span>
          </button>
        )}
        {prev && !zoom.zoomed && (
          <button
            type="button"
            onClick={() => go(-1)}
            aria-label="Previous"
            className="absolute left-2 top-1/2 z-20 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-black/40 text-white ring-1 ring-white/15 backdrop-blur transition hover:bg-black/60 sm:flex"
          >
            <ChevronLeft size={22} />
          </button>
        )}
        {next && !zoom.zoomed && (
          <button
            type="button"
            onClick={() => go(1)}
            aria-label="Next"
            className="absolute right-2 top-1/2 z-20 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-black/40 text-white ring-1 ring-white/15 backdrop-blur transition hover:bg-black/60 sm:flex"
          >
            <ChevronRight size={22} />
          </button>
        )}
        {zoom.zoomed && (
          <button
            type="button"
            onClick={zoom.reset}
            className="absolute bottom-3 left-1/2 z-20 flex min-h-11 -translate-x-1/2 items-center rounded-full bg-black/60 px-4 text-xs font-semibold text-white ring-1 ring-white/20 backdrop-blur"
            data-testid="private-gallery-zoom-reset"
          >
            {Math.round(zoom.view.scale * 100)}% | Fit
          </button>
        )}
      </div>

      <div className="shrink-0 border-t border-white/10 bg-slate-950/95">
        {item.edit && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-white/10 px-3 py-1.5" data-testid="private-gallery-edited">
            <p className="min-w-0 flex-1 text-xs text-slate-300">
              Edited{item.edit.own ? ' by you' : item.edit.byName ? ` by ${item.edit.byName}` : ''}. The original is kept.
            </p>
            {!item.audio && onEdit && (
              <button
                type="button"
                onClick={() => onEdit(item)}
                disabled={Boolean(editing)}
                data-testid="private-gallery-edit-again"
                className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold text-rose-100 hover:bg-white/10 disabled:opacity-50"
              >
                <Pencil size={13} aria-hidden /> Edit again
              </button>
            )}
            {onRevert && (
              <button
                type="button"
                onClick={() => onRevert(item)}
                disabled={Boolean(editing)}
                data-testid="private-gallery-revert"
                className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold text-rose-100 hover:bg-white/10 disabled:opacity-50"
              >
                <Undo2 size={13} aria-hidden /> Revert to original
              </button>
            )}
          </div>
        )}
        <button
          type="button"
          onClick={() => setShowComments((v) => !v)}
          aria-expanded={showComments}
          className="flex min-h-11 w-full items-center gap-2 px-3 text-left text-xs font-semibold text-slate-300 hover:bg-white/5"
        >
          <MessageSquare size={14} aria-hidden />
          {item.comments.length ? `${item.comments.length} comment${item.comments.length === 1 ? '' : 's'}` : 'Comments'}
          <span className="ml-auto text-slate-500">{showComments ? 'Hide' : 'Show'}</span>
        </button>
        {showComments && (
          <div className="max-h-[30vh] overflow-y-auto px-3 pb-2" data-testid="private-gallery-comments">
            {item.comments.length === 0 && <p className="py-1 text-xs text-slate-500">No comments yet.</p>}
            {item.comments.map((c) => (
              <div key={c.messageId} className="flex items-start gap-2 py-1" data-testid="private-gallery-comment">
                <p className="min-w-0 flex-1 break-words text-sm text-slate-100">
                  <span className="font-semibold text-rose-200">{c.own ? 'You' : c.actorName || 'Your partner'}</span> {c.text}
                  <span className="ml-1.5 text-xs text-slate-500">{timeLabel(c.at)}</span>
                </p>
                {c.own && (
                  <button
                    type="button"
                    onClick={() => void onDelete(c.messageId)}
                    aria-label="Delete this comment"
                    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10"
                  >
                    <Trash2 size={14} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        <form onSubmit={(event) => void comment(event)} className="flex items-center gap-2 px-2 pb-[max(0.5rem,var(--safe-bottom))] pt-1">
          <input
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder={`Comment on this ${kind}`}
            aria-label={`Comment on this ${kind}`}
            data-testid="private-gallery-comment-input"
            className="glass-input min-h-11 min-w-0 flex-1 text-base sm:text-sm"
          />
          <button
            type="submit"
            disabled={sending || !text.trim()}
            aria-label="Send comment"
            data-testid="private-gallery-comment-send"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-rose-600 text-white disabled:opacity-50"
          >
            {sending ? <Loader2 size={17} className="animate-spin" /> : <SendHorizontal size={17} />}
          </button>
        </form>
      </div>
      {confirmDownload && (
        <div
          className="fixed inset-0 z-[110] flex items-end justify-center bg-black/70 p-3 backdrop-blur-sm sm:items-center"
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="private-gallery-download-warning-title"
          aria-describedby="private-gallery-download-warning-body"
          data-testid="private-gallery-download-warning"
        >
          <div className="w-full max-w-sm rounded-3xl border border-amber-400/20 bg-slate-900 p-5 shadow-2xl">
            <p id="private-gallery-download-warning-title" className="flex items-center gap-2 text-base font-bold text-white">
              <Lock size={18} className="text-amber-300" aria-hidden />
              Download &ldquo;our eyes only&rdquo; {kind}?
            </p>
            <p id="private-gallery-download-warning-body" className="mt-2 text-sm text-slate-300">
              This {kind} is tagged &ldquo;our eyes only.&rdquo; Downloading saves an unprotected copy{' '}
              <strong className="font-semibold text-amber-100">outside Beloved</strong>, where other apps and anyone with access to this device may be able to see it.
            </p>
            <div className="mt-4 flex gap-2">
              <button
                type="button"
                onClick={() => setConfirmDownloadBlob('')}
                disabled={downloadBusy}
                data-testid="private-gallery-download-cancel"
                className="min-h-11 flex-1 rounded-2xl bg-white/10 font-semibold text-slate-100 hover:bg-white/15 disabled:opacity-60"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmDownloadBlob('');
                  void downloadCurrent();
                }}
                disabled={downloadBusy}
                data-testid="private-gallery-download-confirm"
                className="min-h-11 flex-1 rounded-2xl bg-amber-600 font-semibold text-white hover:bg-amber-500 disabled:opacity-60"
              >
                Download anyway
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
