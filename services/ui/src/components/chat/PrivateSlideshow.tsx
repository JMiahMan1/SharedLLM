import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ChevronLeft, ChevronRight, Loader2, Lock, Maximize, Minimize, Pause, Play, Repeat, RotateCcw, Settings2, Volume2, VolumeX, X } from 'lucide-react';
import type { PrivateVault } from '../../lib/privateChatCrypto';
import type { GalleryItemStats } from '../../lib/beloved/activity';
import { playVideoWithSoundFallback } from '../../lib/privateVideoMedia';
import { prepareMediaPlayback } from '../../plugins/mediaSession';
import { kenBurns, seededRandom, shownPicture, stampLabel, stepSlideshow, type GalleryItem } from './privateGalleryModel';
import { useBackCloses } from '../../hooks/useBackCloses';
import { orderPictures, surpriseTransition } from '../gallery/slideshowModel';
import { SLIDESHOW_ORDERS, SLIDESHOW_TRANSITIONS, SLEEP_TIMER_OPTIONS, type SlideshowOrder, type SlideshowSettings } from '../gallery/types';
import { useReducedMotion } from '../gallery/useReducedMotion';
import { TapForSoundButton } from './PrivateVideo';
import { usePrivateVideo } from './usePrivateVideo';
import { noSave, usePrivatePicture } from './usePrivatePicture';

const HIDE_CONTROLS_MS = 2600;
const FADE_MS = 900;
/** How long a clip that cannot play keeps its note on screen before the show moves on. */
const FAILED_VIDEO_NOTE_MS = 3500;
const SWIPE_PX = 50;
/** How long a press and hold on the picture pauses the show. */
const HOLD_PAUSE_MS = 450;

/** Keep the screen on while the slideshow plays, where the browser can (Wake Lock API). */
function useWakeLock(active: boolean): void {
  useEffect(() => {
    const wake = (navigator as Navigator & { wakeLock?: { request: (type: 'screen') => Promise<{ release: () => Promise<void> }> } }).wakeLock;
    if (!active || !wake) return undefined;
    let lock: { release: () => Promise<void> } | null = null;
    let live = true;
    const take = () => {
      if (document.visibilityState !== 'visible') return;
      void wake
        .request('screen')
        .then((made) => {
          if (live) lock = made;
          else void made.release().catch(() => {});
        })
        .catch(() => {});
    };
    take();
    // The browser drops the lock when the page is hidden; take it again on return.
    document.addEventListener('visibilitychange', take);
    return () => {
      live = false;
      document.removeEventListener('visibilitychange', take);
      void lock?.release().catch(() => {});
    };
  }, [active]);
}

/** The look one slide enters and leaves with, once reduced motion and "surprise me" are settled. */
function effectiveTransition(transition: SlideshowSettings['transition'], blob: string, reduced: boolean): SlideshowSettings['transition'] {
  if (reduced) return 'fade';
  if (transition === 'surprise') return surpriseTransition(blob);
  return transition;
}

/**
 * One slide: the picture (shared with its tile, decrypted in memory), or a clip
 * decrypted when its turn comes and played through to the end or a chosen stop.
 */
function Slide({
  token,
  vault,
  item,
  current,
  transition,
  direction,
  interval,
  videoMaxSeconds,
  reduced,
  playing,
  muted,
  hidden,
  onReveal,
  onReady,
  onVideoEnd,
  onVideoProgress,
  onVideoFailed,
  onMutedFallback,
}: {
  token: string;
  vault: PrivateVault;
  item: GalleryItem;
  current: boolean;
  transition: SlideshowSettings['transition'];
  /** Which way the show moved into this slide, for the slide and page turn looks. */
  direction: number;
  interval: number;
  /** Seconds a clip stops after; 0 plays it to the end. */
  videoMaxSeconds: number;
  reduced: boolean;
  playing: boolean;
  muted: boolean;
  /** Tagged "our eyes only" and not revealed: blurred, held still until a tap. */
  hidden: boolean;
  onReveal?: () => void;
  onReady: () => void;
  onVideoEnd: () => void;
  onVideoProgress: (fraction: number) => void;
  /** A clip that cannot play (not decrypted, refused, unplayable): why, so the show can say so and move on. */
  onVideoFailed: (reason: string) => void;
  /** Called when unmuted autoplay is refused and playback falls back to muted. */
  onMutedFallback: () => void;
}) {
  const shown = shownPicture(item);
  const { url, failed } = usePrivatePicture(token, shown.blob, shown.mime, vault);
  // A hidden clip is not decrypted or played until revealed, so nothing of it is heard first.
  const clip = usePrivateVideo(token, current && !hidden && item.video ? item.video : null, vault);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const mutedRef = useRef(muted);
  const [loaded, setLoaded] = useState(false);
  const [playError, setPlayError] = useState('');
  const ready = Boolean(item.video ? clip.url : loaded) || failed || Boolean(clip.failed);
  const videoProblem = !item.video
    ? ''
    : clip.failed
      ? `This video could not be decrypted (${clip.failed}).`
      : playError;
  const look = effectiveTransition(transition, item.blob, reduced);

  useEffect(() => {
    if (current && videoProblem) onVideoFailed(videoProblem);
  }, [current, videoProblem, onVideoFailed]);

  useEffect(() => {
    if (current && ready) onReady();
  }, [current, ready, onReady]);

  useEffect(() => {
    mutedRef.current = muted;
    const video = videoRef.current;
    if (video) {
      video.muted = muted;
      if (!muted) video.volume = 1;
    }
  }, [muted, clip.url]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !current) return;
    if (playing) {
      void prepareMediaPlayback();
      void playVideoWithSoundFallback(video, {
        startMuted: mutedRef.current,
        onMutedFallback,
        onFailed: (why) => setPlayError(`This video would not play (${why}).`),
      });
    } else {
      video.pause();
    }
  }, [playing, current, clip.url, onMutedFallback]);

  const move = kenBurns(item.blob);
  // A leaving slide holds where its drift ended while the next one fades in over it.
  const kenStyle: CSSProperties | undefined =
    look === 'kenburns' && !item.video && !current
      ? { transform: `translate3d(${move.toX}%, ${move.toY}%, 0) scale(${move.toScale})` }
      : look === 'kenburns' && !item.video && loaded
        ? ({
            '--kb-fx': `${move.fromX}%`,
            '--kb-fy': `${move.fromY}%`,
            '--kb-tx': `${move.toX}%`,
            '--kb-ty': `${move.toY}%`,
            '--kb-fs': move.fromScale,
            '--kb-ts': move.toScale,
            animation: `pg-kenburns ${interval + FADE_MS / 1000}s ease-in-out forwards`,
            animationPlayState: playing ? 'running' : 'paused',
          } as CSSProperties)
        : undefined;

  const enter =
    look === 'slide'
      ? direction >= 0
        ? `pg-slide-in-right ${FADE_MS}ms ease-out both`
        : `pg-slide-in-left ${FADE_MS}ms ease-out both`
      : look === 'page-turn'
        ? direction >= 0
          ? `pg-page-turn-in ${FADE_MS}ms ease-out both`
          : `pg-page-turn-in-left ${FADE_MS}ms ease-out both`
        : `pg-slide-in ${FADE_MS}ms ease-in-out both`;
  const leave =
    look === 'slide'
      ? direction >= 0
        ? `pg-slide-out-left ${FADE_MS}ms ease-in both`
        : `pg-slide-out-right ${FADE_MS}ms ease-in both`
      : look === 'page-turn'
        ? direction >= 0
          ? `pg-page-turn-out ${FADE_MS}ms ease-in both`
          : `pg-page-turn-out-right ${FADE_MS}ms ease-in both`
        : undefined;

  return (
    <div
      className="absolute inset-0 flex items-center justify-center overflow-hidden"
      style={{ animation: current ? enter : leave }}
      data-testid={current ? 'private-slideshow-current' : 'private-slideshow-leaving'}
      data-blob={item.blob}
      data-eyes-only={item.eyesOnly ? 'true' : undefined}
      data-hidden={hidden ? 'true' : undefined}
      aria-hidden={!current}
    >
      {url && (
        // The same picture, blurred, fills the bars around a picture of another shape.
        <img
          src={url}
          alt=""
          aria-hidden
          {...noSave}
          className={`pointer-events-none absolute inset-0 h-full w-full scale-110 select-none object-cover opacity-40 blur-2xl ${hidden ? 'brightness-50' : ''}`}
        />
      )}
      {item.video && clip.url ? (
        <video
          ref={videoRef}
          src={clip.url}
          poster={url || undefined}
          playsInline
          autoPlay={playing}
          controlsList="nodownload noremoteplayback"
          disablePictureInPicture
          disableRemotePlayback
          {...noSave}
          onEnded={onVideoEnd}
          onError={(event) => {
            const code = event.currentTarget.error?.code;
            setPlayError(`This video could not be played${code ? ` (media error ${code})` : ''}.`);
          }}
          onTimeUpdate={(event) => {
            const v = event.currentTarget;
            if (v.duration > 0) onVideoProgress(v.currentTime / v.duration);
            if (videoMaxSeconds > 0 && v.currentTime >= videoMaxSeconds) onVideoEnd();
          }}
          className={`relative max-h-full max-w-full select-none object-contain ${hidden ? 'pointer-events-none blur-2xl brightness-75' : ''}`}
          data-testid="private-slideshow-video"
        />
      ) : url ? (
        <img
          src={url}
          alt={hidden ? '' : item.caption || (item.video ? 'Video' : 'Photo')}
          {...noSave}
          aria-hidden={hidden || undefined}
          onLoad={() => setLoaded(true)}
          style={kenStyle}
          // Fills the screen at its own shape, small pictures scaled up like any slideshow.
          className={`pointer-events-none relative h-full w-full select-none object-contain [-webkit-touch-callout:none] ${hidden ? 'blur-2xl brightness-75' : ''}`}
          data-testid="private-slideshow-photo"
        />
      ) : failed ? (
        <p className="relative text-sm text-slate-400">This picture could not be opened.</p>
      ) : (
        <Loader2 size={28} className="relative animate-spin text-white/70" />
      )}
      {hidden && current && (
        <button
          type="button"
          onPointerDown={(event) => event.stopPropagation()}
          onClick={(event) => {
            event.stopPropagation();
            onReveal?.();
          }}
          aria-label="Our eyes only. Tap to reveal"
          data-testid="private-slideshow-reveal"
          className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-slate-950/45 p-4 text-center text-white backdrop-blur-md"
        >
          <span className="flex h-16 w-16 items-center justify-center rounded-full bg-black/55 ring-1 ring-white/20" aria-hidden>
            <Lock size={26} />
          </span>
          <span className="text-sm font-semibold">Our eyes only</span>
          <span className="text-xs text-slate-300">Tap to reveal</span>
        </button>
      )}
      {current && videoProblem && (
        <p
          className="absolute bottom-40 max-w-[90%] rounded-2xl bg-black/70 px-3 py-2 text-center text-sm text-white"
          role="alert"
          data-testid="private-slideshow-video-failed"
        >
          {videoProblem}
          {playing ? ' Skipping to the next one.' : ''}
        </p>
      )}
      {item.video && current && !clip.url && !clip.failed && url && (
        <span className="absolute bottom-40 rounded-full bg-black/60 px-3 py-1 text-xs text-white" role="status">
          {clip.progress.count > 1 ? `Decrypting ${clip.progress.done} of ${clip.progress.count}` : 'Decrypting video'}
        </span>
      )}
    </div>
  );
}

/**
 * The private gallery as a slideshow: full screen, the screen kept awake,
 * photos moving in the chosen way for a chosen time each, clips played through,
 * in the chosen order, looping or not. Swipe, arrow keys or the buttons skip;
 * Space pauses; Esc leaves. The controls fade away while it plays and come back
 * on any touch or movement. Everything shown is decrypted in memory for this
 * screen and let go when it closes.
 */
export default function PrivateSlideshow({
  token,
  vault,
  items,
  order = 'newest',
  anchorBlob,
  settings,
  onSettingsChange,
  onOrderChange,
  stats,
  previewAll = false,
  onClose,
}: {
  token: string;
  vault: PrivateVault;
  /** What to show: the pictures the start sheet chose. */
  items: GalleryItem[];
  /** Device-local "Preview ALL photos": show "our eyes only" items without blur. */
  previewAll?: boolean;
  /** The order the start sheet chose. */
  order?: SlideshowOrder;
  /** The picture to keep first when the order is "From this picture". */
  anchorBlob?: string;
  /** The choices, owned by the gallery so the start sheet and this show share them. */
  settings: SlideshowSettings;
  onSettingsChange: (settings: SlideshowSettings) => void;
  /** Changing the order mid-show hands the new order back to the gallery. */
  onOrderChange?: (order: SlideshowOrder) => void;
  /** Views and favourites per picture, for the orders that name them. */
  stats?: Record<string, GalleryItemStats>;
  /** Closed, on the picture last shown. */
  onClose: (last?: GalleryItem) => void;
}) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const reduced = useReducedMotion();
  const [seed, setSeed] = useState(() => Math.floor(Math.random() * 2 ** 31));
  const [playing, setPlaying] = useState(true);
  const [muted, setMuted] = useState(false);
  const [ended, setEnded] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [controls, setControls] = useState(true);
  const [fullscreen, setFullscreen] = useState(false);
  const [readyBlob, setReadyBlob] = useState('');
  const [videoProgress, setVideoProgress] = useState(0);
  const [direction, setDirection] = useState(1);
  // The clip on screen that cannot play: the show says why on the slide, then moves on.
  const [videoFailed, setVideoFailed] = useState<{ blob: string; reason: string } | null>(null);
  // "Our eyes only" slides stay blurred until tapped (or previewAll is on).
  const [revealed, setRevealed] = useState<Set<string>>(() => new Set());
  const reveal = useCallback((blob: string) => {
    setRevealed((current) => {
      if (current.has(blob)) return current;
      const next = new Set(current);
      next.add(blob);
      return next;
    });
    setControls(true);
  }, []);

  // The order, and where in it we are. Each entry keeps its gallery item beside
  // the few facts the order sorts on.
  const entries = useMemo(
    () =>
      items.map((item) => ({
        item,
        id: item.blob,
        takenAt: item.takenAt,
        addedAt: item.when,
        favourited: Boolean(stats?.[item.blob]?.favourited),
        viewCount: stats?.[item.blob]?.total_views ?? 0,
      })),
    [items, stats],
  );
  const orderList = useMemo(() => orderPictures(entries, order, anchorBlob, seededRandom(seed)), [entries, order, anchorBlob, seed]);
  const [position, setPosition] = useState(0);
  const [previous, setPrevious] = useState<GalleryItem | null>(null);
  const entry = orderList[position] ?? orderList[0];
  const item = entry?.item;
  const upcoming = orderList[stepSlideshow(position, orderList.length, 1, settings.loop) ?? position]?.item;
  const hidden = Boolean(item?.eyesOnly && !previewAll && !revealed.has(item.blob));

  const goTo = useCallback(
    (delta: number, fromUser = false) => {
      const next = stepSlideshow(position, orderList.length, delta, settings.loop);
      if (next === null) {
        if (!fromUser) {
          setEnded(true);
          setPlaying(false);
        }
        return;
      }
      setDirection(delta >= 0 ? 1 : -1);
      setPrevious(item ?? null);
      setPosition(next);
      setVideoProgress(0);
      setVideoFailed(null);
      setEnded(false);
    },
    [position, orderList.length, settings.loop, item],
  );

  // The leaving slide stays under the new one for the length of the move.
  useEffect(() => {
    if (!previous) return undefined;
    const timer = window.setTimeout(() => setPrevious(null), FADE_MS + 50);
    return () => window.clearTimeout(timer);
  }, [previous]);

  const ready = Boolean(item) && readyBlob === item?.blob;
  const markReady = useCallback(() => setReadyBlob(item?.blob ?? ''), [item?.blob]);
  const markVideoFailed = useCallback((reason: string) => setVideoFailed({ blob: item?.blob ?? '', reason }), [item?.blob]);
  const markMutedFallback = useCallback(() => setMuted(true), []);

  // A photo stays up for the chosen time once it is on screen; a clip advances when it ends.
  // A hidden "our eyes only" slide waits for a tap to reveal (or Next), so it is never rushed past.
  useEffect(() => {
    if (!playing || !ready || !item || item.video || hidden) return undefined;
    const timer = window.setTimeout(() => goTo(1), settings.interval * 1000);
    return () => window.clearTimeout(timer);
  }, [playing, ready, item, settings.interval, goTo, hidden]);

  // A clip that cannot play would hold the show forever (it never ends): leave its note up a moment, then go on.
  const failedHere = Boolean(item && videoFailed?.blob === item.blob);
  useEffect(() => {
    if (!playing || !failedHere) return undefined;
    const timer = window.setTimeout(() => goTo(1), FAILED_VIDEO_NOTE_MS);
    return () => window.clearTimeout(timer);
  }, [playing, failedHere, goTo]);

  // The sleep timer: when the chosen time comes, the show ends itself. The
  // latest picture and close live in a ref so a slide change never restarts
  // the countdown.
  const latest = useRef({ item, onClose });
  useEffect(() => {
    latest.current = { item, onClose };
  });
  useEffect(() => {
    if (!settings.sleepTimer || ended) return undefined;
    const timer = window.setTimeout(() => {
      const { item: current, onClose: close } = latest.current;
      close(current);
    }, settings.sleepTimer * 60_000);
    return () => window.clearTimeout(timer);
  }, [settings.sleepTimer, ended]);

  useWakeLock(playing && !ended);

  // Controls fade out while it plays, and come back on any movement or touch.
  const hideTimer = useRef<number | undefined>(undefined);
  const poke = useCallback(() => {
    setControls(true);
    window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => setControls(false), HIDE_CONTROLS_MS);
  }, []);
  useEffect(() => {
    window.clearTimeout(hideTimer.current);
    if (playing && !showSettings && !ended) hideTimer.current = window.setTimeout(() => setControls(false), HIDE_CONTROLS_MS);
    return () => window.clearTimeout(hideTimer.current);
  }, [playing, showSettings, ended]);
  const shown = controls || !playing || showSettings || ended;

  // Full screen where the browser allows it; the slideshow still fills the window where it does not.
  const toggleFullscreen = useCallback(() => {
    const doc = document as Document & { webkitFullscreenElement?: Element; webkitExitFullscreen?: () => Promise<void> };
    const el = rootRef.current as (HTMLDivElement & { webkitRequestFullscreen?: () => Promise<void> }) | null;
    if (document.fullscreenElement || doc.webkitFullscreenElement) {
      void (document.exitFullscreen?.() ?? doc.webkitExitFullscreen?.())?.catch?.(() => {});
    } else if (el) {
      void (el.requestFullscreen?.({ navigationUI: 'hide' }) ?? el.webkitRequestFullscreen?.())?.catch?.(() => {});
    }
  }, []);
  useEffect(() => {
    const onChange = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener('fullscreenchange', onChange);
    // Opened by a tap, so the browser lets it go full screen straight away.
    toggleFullscreen();
    return () => {
      document.removeEventListener('fullscreenchange', onChange);
      if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => {});
    };
  }, [toggleFullscreen]);

  const close = useCallback(() => onClose(item), [onClose, item]);

  // The phone's back button closes only the show, not the gallery under it.
  useBackCloses(close);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (showSettings) setShowSettings(false);
        else close();
      } else if (event.key === 'ArrowRight') {
        goTo(1, true);
        poke();
      } else if (event.key === 'ArrowLeft') {
        goTo(-1, true);
        poke();
      } else if (event.key === ' ' || event.key === 'k') {
        event.preventDefault();
        setPlaying((p) => !p);
        poke();
      } else if (event.key === 'f') {
        toggleFullscreen();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [close, goTo, poke, showSettings, toggleFullscreen]);

  // The chat locked under the slideshow: nothing decrypted may stay on screen.
  useEffect(() => vault.subscribe(() => !vault.unlocked && onClose()), [vault, onClose]);

  const swipe = useRef<{ x: number; y: number } | null>(null);
  const holdTimer = useRef<number | undefined>(undefined);
  const held = useRef(false);
  useEffect(() => () => window.clearTimeout(holdTimer.current), []);

  if (!item) return null;
  const restart = () => {
    setSeed(Math.floor(Math.random() * 2 ** 31));
    setPosition(0);
    setDirection(1);
    setEnded(false);
    setPlaying(true);
  };
  const progressKey = `${position}:${item.blob}:${settings.interval}:${ready}`;
  const chip = (selected: boolean) =>
    `min-h-11 rounded-xl px-2 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;
  const patch = (next: Partial<SlideshowSettings>) => onSettingsChange({ ...settings, ...next });
  const changeOrder = (next: SlideshowOrder) => {
    onOrderChange?.(next);
    // A new order deals the pictures anew; the show starts at its top.
    setPosition(0);
    setDirection(1);
    setPrevious(null);
    setVideoFailed(null);
  };
  const lastComment = item.comments.length ? item.comments[item.comments.length - 1] : null;

  return (
    <div
      ref={rootRef}
      className={`fixed inset-0 z-[95] overflow-hidden bg-[var(--ht-bg)] text-white ${shown ? '' : 'cursor-none'}`}
      role="dialog"
      aria-modal="true"
      aria-label="Slideshow"
      data-testid="private-slideshow"
      data-playing={playing ? 'true' : 'false'}
      data-fullscreen={fullscreen ? 'true' : 'false'}
      onPointerMove={(event) => event.pointerType === 'mouse' && poke()}
      {...noSave}
    >
      <div
        className="absolute inset-0 touch-none"
        data-testid="private-slideshow-stage"
        onPointerDown={(event) => {
          swipe.current = { x: event.clientX, y: event.clientY };
          // A press and hold pauses the show where it is; moving cancels it.
          held.current = false;
          window.clearTimeout(holdTimer.current);
          holdTimer.current = window.setTimeout(() => {
            held.current = true;
            setPlaying(false);
            poke();
          }, HOLD_PAUSE_MS);
        }}
        onPointerMove={(event) => {
          const from = swipe.current;
          if (from && (Math.abs(event.clientX - from.x) > 10 || Math.abs(event.clientY - from.y) > 10)) window.clearTimeout(holdTimer.current);
        }}
        onPointerUp={(event) => {
          window.clearTimeout(holdTimer.current);
          const from = swipe.current;
          swipe.current = null;
          if (!from) return;
          const dx = event.clientX - from.x;
          const dy = event.clientY - from.y;
          if (Math.abs(dx) > SWIPE_PX && Math.abs(dx) > Math.abs(dy)) {
            goTo(dx < 0 ? 1 : -1, true);
            poke();
          } else if (Math.abs(dx) < 10 && Math.abs(dy) < 10 && !held.current) {
            // A tap shows the controls, or hides them when they are up.
            if (shown && playing) setControls(false);
            else poke();
          }
        }}
      >
        {previous && previous.blob !== item.blob && (
          <Slide
            key={`leaving-${previous.blob}`}
            token={token}
            vault={vault}
            item={previous}
            current={false}
            transition={settings.transition}
            direction={direction}
            interval={settings.interval}
            videoMaxSeconds={settings.videoMaxSeconds}
            reduced={reduced}
            playing={false}
            muted={muted}
            hidden={Boolean(previous.eyesOnly && !previewAll && !revealed.has(previous.blob))}
            onReady={() => {}}
            onVideoEnd={() => {}}
            onVideoProgress={() => {}}
            onVideoFailed={() => {}}
            onMutedFallback={() => {}}
          />
        )}
        <Slide
          key={`${position}-${item.blob}`}
          token={token}
          vault={vault}
          item={item}
          current
          transition={settings.transition}
          direction={direction}
          interval={settings.interval}
          videoMaxSeconds={settings.videoMaxSeconds}
          reduced={reduced}
          playing={playing}
          muted={muted}
          hidden={hidden}
          onReveal={() => reveal(item.blob)}
          onReady={markReady}
          onVideoEnd={() => playing && goTo(1)}
          onVideoProgress={setVideoProgress}
          onVideoFailed={markVideoFailed}
          onMutedFallback={markMutedFallback}
        />
        {upcoming && upcoming.blob !== item.blob && <Upcoming token={token} vault={vault} item={upcoming} />}
      </div>

      {/* Progress through this slide, and through the show. */}
      <div className={`pointer-events-none absolute inset-x-0 top-0 z-10 transition-opacity duration-500 ${shown ? 'opacity-100' : 'opacity-60'}`}>
        <div className="h-1 w-full bg-white/15" data-testid="private-slideshow-progress">
          {item.video ? (
            <div className="h-full origin-left bg-white" style={{ transform: `scaleX(${videoProgress})` }} />
          ) : (
            <div
              key={progressKey}
              className="h-full origin-left bg-white"
              style={{
                transform: 'scaleX(0)',
                animation: ready ? `pg-progress ${settings.interval}s linear forwards` : undefined,
                animationPlayState: playing ? 'running' : 'paused',
              }}
            />
          )}
        </div>
      </div>

      {/* Top bar */}
      <div
        className={`absolute inset-x-0 top-0 z-10 flex items-center gap-2 bg-gradient-to-b from-black/70 to-transparent px-2 pb-8 pt-[max(0.75rem,var(--safe-top))] transition-opacity duration-500 ${
          shown ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
        data-testid="private-slideshow-top"
      >
        <button type="button" onClick={close} aria-label="Close slideshow" className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20">
          <X size={20} />
        </button>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{item.own ? 'You' : item.actorName || 'Your partner'}</p>
          <p className="truncate text-xs tabular-nums text-white/70" data-testid="private-slideshow-position">
            {position + 1} of {orderList.length}
            {order === 'shuffled' ? ' | shuffled' : ''}
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setMuted((m) => !m);
            poke();
          }}
          aria-label={muted ? 'Unmute sound' : 'Mute sound'}
          aria-pressed={!muted}
          data-testid="private-slideshow-mute"
          className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20"
        >
          {muted ? <VolumeX size={18} /> : <Volume2 size={18} />}
        </button>
        <button
          type="button"
          onClick={toggleFullscreen}
          aria-label={fullscreen ? 'Leave full screen' : 'Full screen'}
          aria-pressed={fullscreen}
          className="flex h-11 w-11 items-center justify-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20"
        >
          {fullscreen ? <Minimize size={18} /> : <Maximize size={18} />}
        </button>
      </div>

      {/* The date and the newest comment, when the show is asked to show them. */}
      <div className="pointer-events-none absolute bottom-24 left-3 z-10 flex max-w-[60%] flex-col items-start gap-1">
        {settings.showDate && (
          <span className="truncate rounded-full bg-black/60 px-3 py-1 text-xs text-white" data-testid="private-slideshow-date">
            {stampLabel(item.when)}
          </span>
        )}
        {settings.showComments && lastComment && (
          <span className="truncate rounded-full bg-black/60 px-3 py-1 text-xs text-white" data-testid="private-slideshow-comments">
            {lastComment.actorName || 'Partner'}: {lastComment.text}
          </span>
        )}
      </div>

      {item.video && muted && !failedHere && !ended && (
        <TapForSoundButton
          onTap={() => {
            setMuted(false);
            poke();
          }}
          testId="private-slideshow-unmute"
          className="absolute bottom-40 left-1/2 z-20 -translate-x-1/2"
        />
      )}

      {/* The end of a show that does not loop. */}
      {ended && (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-black/60 p-6 backdrop-blur-sm" data-testid="private-slideshow-end">
          <div className="w-full max-w-xs rounded-3xl border border-white/10 bg-slate-900/90 p-5 text-center shadow-2xl">
            <p className="text-lg font-bold">That was all {orderList.length}</p>
            <p className="mt-1 text-sm text-white/70">Play them again, or go back to the gallery.</p>
            <div className="mt-4 flex gap-2">
              <button type="button" onClick={restart} className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-2xl bg-rose-600 font-semibold hover:bg-rose-500">
                <RotateCcw size={16} aria-hidden /> Again
              </button>
              <button type="button" onClick={close} className="flex min-h-11 flex-1 items-center justify-center rounded-2xl bg-white/10 font-semibold hover:bg-white/20">
                Done
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Settings */}
      {showSettings && (
        <div
          className="absolute inset-x-2 bottom-[calc(5.5rem+var(--safe-bottom))] z-20 mx-auto max-h-[62dvh] max-w-sm overflow-y-auto rounded-3xl border border-white/10 bg-slate-900/95 p-4 shadow-2xl backdrop-blur"
          role="group"
          aria-label="Slideshow settings"
          data-testid="private-slideshow-settings"
        >
          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">Each photo for</p>
          <div className="mb-1 flex items-center gap-3">
            <input
              type="range"
              min={2}
              max={30}
              step={1}
              value={settings.interval}
              onChange={(event) => patch({ interval: Number(event.target.value) })}
              aria-label="Seconds each photo stays up"
              data-testid="private-slideshow-settings-interval"
              className="h-11 flex-1 accent-rose-500"
            />
            <span className="w-20 text-right text-sm font-semibold tabular-nums" data-testid="private-slideshow-settings-interval-label">
              {settings.interval} seconds
            </span>
          </div>
          <div className="mb-4 grid grid-cols-2 gap-1.5">
            <button type="button" aria-pressed={settings.videoMaxSeconds === 0} onClick={() => patch({ videoMaxSeconds: 0 })} data-testid="private-slideshow-settings-video-to-end" className={chip(settings.videoMaxSeconds === 0)}>
              Videos to the end
            </button>
            <button
              type="button"
              aria-pressed={settings.videoMaxSeconds > 0}
              onClick={() => patch({ videoMaxSeconds: settings.videoMaxSeconds > 0 ? settings.videoMaxSeconds : 15 })}
              data-testid="private-slideshow-settings-video-after"
              className={chip(settings.videoMaxSeconds > 0)}
            >
              Videos stop after
            </button>
          </div>
          {settings.videoMaxSeconds > 0 && (
            <div className="mb-4 flex items-center gap-3">
              <input
                type="range"
                min={5}
                max={120}
                step={5}
                value={settings.videoMaxSeconds}
                onChange={(event) => patch({ videoMaxSeconds: Number(event.target.value) })}
                aria-label="Seconds a video plays before the show moves on"
                data-testid="private-slideshow-settings-video-seconds"
                className="h-11 flex-1 accent-rose-500"
              />
              <span className="w-20 text-right text-sm font-semibold tabular-nums" data-testid="private-slideshow-settings-video-seconds-label">
                {settings.videoMaxSeconds} seconds
              </span>
            </div>
          )}

          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">Transition</p>
          <div className="mb-4 grid grid-cols-2 gap-1.5">
            {SLIDESHOW_TRANSITIONS.map((entry2) => (
              <button
                key={entry2.value}
                type="button"
                aria-pressed={settings.transition === entry2.value}
                disabled={reduced && entry2.value !== 'fade'}
                onClick={() => patch({ transition: entry2.value })}
                data-testid={`private-slideshow-settings-transition-${entry2.value}`}
                className={`${chip(settings.transition === entry2.value)} disabled:cursor-not-allowed disabled:opacity-40 ${entry2.value === 'surprise' ? 'col-span-2' : ''}`}
              >
                {entry2.label}
              </button>
            ))}
          </div>

          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">Order</p>
          <div className="mb-4 grid grid-cols-2 gap-1.5">
            {SLIDESHOW_ORDERS.map((entry2) => (
              <button
                key={entry2.value}
                type="button"
                aria-pressed={order === entry2.value}
                onClick={() => changeOrder(entry2.value)}
                data-testid={`private-slideshow-settings-order-${entry2.value}`}
                className={chip(order === entry2.value)}
              >
                {entry2.label}
              </button>
            ))}
          </div>

          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">Show over each picture</p>
          <div className="mb-4 grid grid-cols-3 gap-1.5">
            <button type="button" aria-pressed={settings.showDate} onClick={() => patch({ showDate: !settings.showDate })} data-testid="private-slideshow-settings-show-date" className={chip(settings.showDate)}>
              Date
            </button>
            <button type="button" aria-pressed={settings.showComments} onClick={() => patch({ showComments: !settings.showComments })} data-testid="private-slideshow-settings-show-comments" className={chip(settings.showComments)}>
              Comments
            </button>
            <button type="button" aria-pressed={settings.loop} onClick={() => patch({ loop: !settings.loop })} data-testid="private-slideshow-settings-loop" className={chip(settings.loop)}>
              <Repeat size={14} className="mr-1 inline" aria-hidden /> Repeat
            </button>
          </div>

          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">End the show after</p>
          <div className="grid grid-cols-4 gap-1.5">
            {SLEEP_TIMER_OPTIONS.map((minutes) => (
              <button
                key={minutes}
                type="button"
                aria-pressed={settings.sleepTimer === minutes}
                onClick={() => patch({ sleepTimer: minutes })}
                data-testid={`private-slideshow-settings-sleep-${minutes}`}
                className={chip(settings.sleepTimer === minutes)}
              >
                {minutes === 0 ? 'Off' : `${minutes} min`}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Bottom bar */}
      <div
        className={`absolute inset-x-0 bottom-0 z-10 flex items-center justify-center gap-3 bg-gradient-to-t from-black/75 to-transparent px-3 pb-[max(1rem,var(--safe-bottom))] pt-10 transition-opacity duration-500 ${
          shown ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
        data-testid="private-slideshow-controls"
      >
        <button
          type="button"
          onClick={() => {
            goTo(-1, true);
            poke();
          }}
          aria-label="Previous"
          className="flex h-12 w-12 items-center justify-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20"
        >
          <ChevronLeft size={22} />
        </button>
        <button
          type="button"
          onClick={() => {
            if (ended) restart();
            else setPlaying((p) => !p);
            poke();
          }}
          aria-label={playing ? 'Pause slideshow' : 'Play slideshow'}
          data-testid="private-slideshow-play"
          className="flex h-14 w-14 items-center justify-center rounded-full bg-white text-slate-900 shadow-xl transition hover:scale-105"
        >
          {playing ? <Pause size={24} className="fill-slate-900" /> : <Play size={24} className="ml-1 fill-slate-900" />}
        </button>
        <button
          type="button"
          onClick={() => {
            goTo(1, true);
            poke();
          }}
          aria-label="Next"
          className="flex h-12 w-12 items-center justify-center rounded-full bg-white/10 backdrop-blur hover:bg-white/20"
        >
          <ChevronRight size={22} />
        </button>
        <button
          type="button"
          onClick={() => setShowSettings((s) => !s)}
          aria-label="Slideshow settings"
          aria-expanded={showSettings}
          data-testid="private-slideshow-settings-open"
          className={`absolute right-3 flex h-11 w-11 items-center justify-center rounded-full backdrop-blur hover:bg-white/20 ${showSettings ? 'bg-white/25' : 'bg-white/10'}`}
        >
          <Settings2 size={18} />
        </button>
      </div>
    </div>
  );
}

/** Decrypt the next picture while this one is up, so the change is instant. */
function Upcoming({ token, vault, item }: { token: string; vault: PrivateVault; item: GalleryItem }) {
  const shown = shownPicture(item);
  usePrivatePicture(token, shown.blob, shown.mime, vault);
  return null;
}