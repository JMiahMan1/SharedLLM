import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useHaptics } from '../../hooks/useHaptics';
import GameArtwork from './GameArtwork';

interface GamePlayerProps {
  slug?: string;
  title: string;
  /** Play page URL without the safe-area parameter; the player adds it. */
  src: string;
  frameRef: RefObject<HTMLIFrameElement | null>;
  onClose: () => void;
  emoji?: string;
  art?: { from?: string; to?: string } | null;
  /**
   * Ask before Back / Escape leaves the game. Defaults to true for Jubilee,
   * where a stray tap would end a long run, and false for every other game,
   * which keeps the one-tap exit they have always had.
   */
  confirmOnBack?: boolean;
}

/**
 * The phone's notch / home-bar insets in CSS px, measured once.
 *
 * On Android the WebView draws edge to edge but `env(safe-area-inset-*)` is
 * not reliable there (the Capacitor SystemBars plugin says as much), so with
 * `insetsHandling: 'css'` it injects the correct values as
 * `--safe-area-inset-*` CSS variables instead. Read both and keep the larger
 * per side: the variables carry Android, `env()` carries iOS (where they are
 * absent), and a side neither knows stays 0.
 */
function measureSafeArea(): string {
  const probe = document.createElement('div');
  probe.style.cssText =
    'position:fixed;visibility:hidden;pointer-events:none;' +
    'padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px)';
  document.body.appendChild(probe);
  const style = getComputedStyle(probe);
  const env = [style.paddingTop, style.paddingRight, style.paddingBottom, style.paddingLeft].map(
    (v) => Math.round(parseFloat(v) || 0),
  );
  probe.remove();
  const root = getComputedStyle(document.documentElement);
  const injected = (name: string): number => Math.round(parseFloat(root.getPropertyValue(name)) || 0);
  const sides = [
    Math.max(env[0], injected('--safe-area-inset-top')),
    Math.max(env[1], injected('--safe-area-inset-right')),
    Math.max(env[2], injected('--safe-area-inset-bottom')),
    Math.max(env[3], injected('--safe-area-inset-left')),
  ];
  return sides.join(',');
}

/**
 * Full-screen game, the way a native game runs.
 *
 * Edge to edge with no app chrome: the game draws behind the notch and the
 * home bar and keeps its own HUD clear of them (the insets are passed in,
 * because env() is 0 inside an iframe). A launch screen with the game's art
 * shows until the game says it is ready. Leaving is always one tap: the game
 * shows an ✕ in its top-left corner and Exit on its pause, title and result
 * cards; Android Back and Escape also close it. Jubilee asks first (see
 * `confirmOnBack`), so a stray Back tap cannot end a long run. The game's
 * haptics play through the native layer, and the page behind is locked so a
 * swipe in the game can never scroll it.
 */
export default function GamePlayer({ slug, title, src, frameRef, onClose, emoji, art, confirmOnBack }: GamePlayerProps) {
  const { trigger } = useHaptics();
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);
  const [ready, setReady] = useState(false);
  const [exitConfirmOpen, setExitConfirmOpen] = useState(false);
  // Set when the player has confirmed the exit, so the popstate guard below
  // lets that last history.back() through instead of asking again.
  const exitConfirmedRef = useRef(false);
  // Jubilee is the long story game: ask before Back / Escape ends it. Every
  // other game keeps the one-tap exit, so this defaults to false for them.
  const confirmBack =
    confirmOnBack ?? ((slug ?? '').toLowerCase().includes('jubilee') || title.toLowerCase().includes('jubilee'));
  // The history and key handlers below register once, so they read the two
  // values that change over time through refs instead of re-registering.
  // They are kept in step with a layout effect, which runs with the commit:
  // a Back that arrives the moment the game says it is ready must not be
  // judged by the previous render's values.
  const confirmBackRef = useRef(confirmBack);
  const readyRef = useRef(ready);
  useLayoutEffect(() => {
    confirmBackRef.current = confirmBack;
    readyRef.current = ready;
  }, [confirmBack, ready]);
  const frameSrc = useMemo(() => {
    const url = new URL(src, window.location.href);
    url.searchParams.set('safe', measureSafeArea());
    return url.toString();
  }, [src]);
  const origin = useMemo(() => new URL(src, window.location.href).origin, [src]);

  useEffect(() => {
    const { body } = document;
    const previous = { overflow: body.style.overflow, overscroll: body.style.overscrollBehavior };
    body.style.overflow = 'hidden';
    body.style.overscrollBehavior = 'none';
    return () => {
      body.style.overflow = previous.overflow;
      body.style.overscrollBehavior = previous.overscroll;
    };
  }, []);

  // Back closes the game instead of leaving the Family page: the player owns
  // one history entry, and every way of closing goes through history.back(),
  // so the popstate below is the single place the game actually closes.
  // (Pushing and popping in mount/cleanup broke under StrictMode's double
  // mount: the cleanup's back() closed the game the moment it opened.)
  // A game that asks first (Jubilee) gets its entry back and the confirmation
  // dialog instead, so a stray Back tap cannot end a long run; once the exit
  // is confirmed the guard stays out of the way and the game closes.
  useEffect(() => {
    if (!window.history.state?.familyGame) window.history.pushState({ familyGame: true }, '');
    const onPop = () => {
      if (window.history.state?.familyGame) return;
      if (confirmBackRef.current && readyRef.current && !exitConfirmedRef.current) {
        window.history.pushState({ familyGame: true }, '');
        setExitConfirmOpen(true);
        return;
      }
      closeRef.current();
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  useEffect(() => {
    const close = () => {
      if (window.history.state?.familyGame) window.history.back();
      else closeRef.current();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (confirmBackRef.current && readyRef.current) {
        // Ask first: Escape opens the confirmation, and a second Escape
        // dismisses it and keeps the game running.
        setExitConfirmOpen((open) => !open);
        return;
      }
      close();
    };
    // The game's Exit, its haptics and its "ready" signal arrive relayed by
    // the arcade page. The game's own Exit has already been confirmed on the
    // game's card, so it closes directly and marks the exit as confirmed:
    // the popstate guard must not ask a second time.
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== origin) return;
      const message = event.data as { source?: string; type?: string; ms?: number } | null;
      if (message?.source !== 'arcade-relay') return;
      if (message.type === 'ready') setReady(true);
      else if (message.type === 'exit') {
        exitConfirmedRef.current = true;
        close();
      } else if (message.type === 'haptic') void trigger((message.ms ?? 0) >= 30 ? 'medium' : 'light');
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('message', onMessage);
    // A game that never says ready (an older page) is still shown.
    const fallback = window.setTimeout(() => setReady(true), 6000);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('message', onMessage);
      window.clearTimeout(fallback);
    };
  }, [origin, trigger]);

  const from = art?.from || '#7c5cff';
  const to = art?.to || '#ff7ab6';

  return createPortal(
    <div
      className="fixed inset-0 z-[1000] bg-black"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      data-testid="family-player"
      style={{ touchAction: 'none', overscrollBehavior: 'none' }}
    >
      <iframe
        ref={frameRef}
        src={frameSrc}
        title={`${title} game`}
        data-testid="family-player-frame"
        className="absolute inset-0 block h-full w-full border-0"
        allow="autoplay; fullscreen; gamepad; screen-wake-lock; web-share; clipboard-write"
        allowFullScreen
      />
      <div
        className={`absolute inset-0 flex flex-col items-center justify-center gap-4 transition-opacity duration-300 ${
          ready ? 'pointer-events-none opacity-0' : 'opacity-100'
        }`}
        style={{ backgroundImage: `radial-gradient(circle at 50% 35%, rgba(255,255,255,0.18), transparent 60%), linear-gradient(160deg, ${from}, ${to})` }}
        data-testid="family-player-splash"
        aria-hidden={ready}
      >
        <GameArtwork
          slug={slug || title}
          emoji={emoji || '🎮'}
          art={art}
          variant="splash"
          className="h-36 w-36 rounded-3xl border border-white/25 shadow-2xl"
        />
        <span className="text-2xl font-black tracking-tight text-white drop-shadow">{title}</span>
        <span className="text-xs font-medium uppercase tracking-widest text-white/75">Loading arcade cabinet...</span>
        <span className="mt-1 h-2 w-32 overflow-hidden rounded-full bg-black/30 p-0.5">
          <span className="block h-full w-1/2 animate-pulse rounded-full bg-white/95" />
        </span>
        {/* While loading the game's own ✕ is not there yet. It works before
            the game is ready and marks the exit as confirmed, so the popstate
            guard never traps the player on the loading splash. */}
        <button
          type="button"
          onClick={() => {
            exitConfirmedRef.current = true;
            if (window.history.state?.familyGame) window.history.back();
            else closeRef.current();
          }}
          aria-label="Close game"
          className="absolute left-[calc(10px+var(--safe-left))] top-[calc(8px+var(--safe-top))] flex h-11 w-11 items-center justify-center rounded-2xl border border-white/20 bg-black/35 text-xl text-white backdrop-blur"
          data-testid="family-player-close"
        >
          ✕
        </button>
      </div>
      {exitConfirmOpen && (
        <div
          className="fixed inset-0 z-[1001] flex items-end justify-center bg-black/70 p-3 sm:items-center"
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="family-player-exit-confirm-title"
          data-testid="family-player-exit-confirm"
          onClick={() => setExitConfirmOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-white/10 bg-slate-900 p-5 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <p id="family-player-exit-confirm-title" className="text-base font-bold text-white">
              Leave {title}?
            </p>
            <p className="mt-1 text-sm text-slate-400">Your progress in this game is not saved.</p>
            <div className="mt-4 flex flex-col gap-2 sm:flex-row">
              <button
                type="button"
                autoFocus
                onClick={() => setExitConfirmOpen(false)}
                className="min-h-11 flex-1 rounded-2xl bg-white/10 px-4 font-semibold text-slate-100 hover:bg-white/15"
                data-testid="family-player-exit-confirm-keep"
              >
                Keep playing
              </button>
              <button
                type="button"
                onClick={() => {
                  exitConfirmedRef.current = true;
                  setExitConfirmOpen(false);
                  if (window.history.state?.familyGame) window.history.back();
                  else closeRef.current();
                }}
                className="min-h-11 flex-1 rounded-2xl bg-rose-600 px-4 font-semibold text-white hover:bg-rose-500"
                data-testid="family-player-exit-confirm-exit"
              >
                Exit game
              </button>
            </div>
          </div>
        </div>
      )}
    </div>,
    document.body,
  );
}
