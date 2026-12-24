import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Globe, Link2, Loader2, Music, Play, X } from 'lucide-react';
import { hostOf, playerUrl, type LinkPreview } from '../../lib/privateLinkPreview';
import { animationChoice, isGifClip, linkClipKey, setAnimationChoice, subscribeAnimationChoices } from '../../lib/animatedImage';
import AnimationToggle from './AnimationToggle';
import type { ConversationLook } from './looks';

/** Keeps a tap or a key inside the card from also opening the message's sheet. */
const stop = (event: { stopPropagation: () => void }) => event.stopPropagation();

function Words({ preview, ids, compact = false }: { preview: LinkPreview; ids: string; compact?: boolean }) {
  // The page's real host is always shown: og:site_name is only what the page chose to call itself.
  const host = hostOf(preview.url);
  const site = preview.site_name && preview.site_name.toLowerCase() !== host.toLowerCase() ? preview.site_name : '';
  const media = preview.embed?.provider === 'file' ? hostOf(preview.embed.src) : '';
  return (
    <span className={`block min-w-0 ${compact ? '' : 'px-3 py-2'}`}>
      {preview.title && <span className={`font-semibold leading-snug ${compact ? 'line-clamp-1 text-sm' : 'line-clamp-2 text-sm'}`}>{preview.title}</span>}
      {preview.description && !compact && <span className="mt-0.5 line-clamp-2 text-xs leading-snug opacity-80">{preview.description}</span>}
      {host && (
        <span className="mt-0.5 flex min-w-0 items-center gap-1 text-xs opacity-70">
          <Globe size={11} className="shrink-0" aria-hidden />
          <span className="max-w-full shrink-0 truncate font-medium" data-testid={`${ids}-host`}>{host}</span>
          {site && <span className="min-w-0 truncate" data-testid={`${ids}-site`}>{site}</span>}
        </span>
      )}
      {media && (
        <span className="mt-0.5 block truncate text-xs opacity-70" data-testid={`${ids}-media-host`}>
          Plays from {media}
        </span>
      )}
    </span>
  );
}

/** The page itself, opened in the browser like a link in the text (LinkText). */
function OpenLink({ preview, children, testId }: { preview: LinkPreview; children: ReactNode; testId: string }) {
  return (
    <a href={preview.url} target="_blank" rel="noopener noreferrer" onClick={stop} className="block min-h-11 no-underline" data-testid={testId}>
      {children}
    </a>
  );
}

/**
 * A GIPHY or Tenor link: tap to play (the site hears nothing before then), then
 * it loops silently like the GIF it is, with the same pause control as a GIF.
 * Paused freezes the frame; the choice lasts the session, so coming back to a
 * paused one shows its still card and a playing one plays again.
 */
function GifClip({ preview, label, shell, ids }: { preview: LinkPreview; label: string; shell: string; ids: string }) {
  const key = linkClipKey(preview.url);
  const choice = useSyncExternalStore(subscribeAnimationChoices, () => animationChoice(key), () => null);
  // Only a clip someone played this session is put on the page by itself.
  const [mounted, setMounted] = useState(choice === 'playing');
  const video = useRef<HTMLVideoElement | null>(null);
  const paused = choice !== 'playing';
  const src = preview.embed?.provider === 'file' ? preview.embed.src : '';

  useEffect(() => {
    const clip = video.current;
    if (!clip) return;
    if (paused) clip.pause();
    else void clip.play().catch(() => {});
  }, [paused, mounted]);

  return (
    <span className={shell} onClick={stop} onKeyDown={stop} data-testid={`${ids}-card`} data-kind="gif">
      {mounted ? (
        <span className="relative block" data-animated={paused ? 'paused' : 'playing'}>
          <video
            ref={video}
            src={src}
            autoPlay={!paused}
            loop
            muted
            playsInline
            disablePictureInPicture
            preload="auto"
            aria-label={label}
            className="block aspect-video w-full bg-[var(--ht-bg)] object-contain"
            data-testid={`${ids}-player`}
          />
          <AnimationToggle paused={paused} onToggle={() => setAnimationChoice(key, paused ? 'playing' : 'paused')} />
        </span>
      ) : (
        <button
          type="button"
          onClick={() => {
            setAnimationChoice(key, 'playing');
            setMounted(true);
          }}
          aria-label={`Play GIF: ${label}`}
          data-testid={`${ids}-play`}
          className="relative block aspect-video w-full overflow-hidden bg-gradient-to-br from-slate-700 to-slate-900"
        >
          {preview.image && <img src={preview.image} alt="" draggable={false} className="h-full w-full object-cover" />}
          <span className="absolute inset-0 flex items-center justify-center">
            <span className="flex h-12 items-center gap-1.5 rounded-full bg-black/60 px-4 text-white shadow-lg ring-1 ring-white/30">
              <Play size={18} fill="currentColor" aria-hidden />
              <span className="text-sm font-bold tracking-wide">GIF</span>
            </span>
          </span>
        </button>
      )}
      <OpenLink preview={preview} testId={`${ids}-open`}>
        <Words ids={ids} preview={preview} />
      </OpenLink>
    </span>
  );
}

/**
 * A received (or sent) message's link preview, drawn only from what came with the
 * message. `ids` starts the test ids, so each chat's cards can be told apart. A video or audio player is not on the page until it is
 * tapped, so the site that hosts it hears nothing before then.
 */
export default function LinkCard({ preview, own, look, ids = 'link' }: { preview: LinkPreview; own: boolean; look: ConversationLook; ids?: string }) {
  const [playing, setPlaying] = useState(false);
  const label = preview.title || hostOf(preview.url) || 'this';
  const shell = `mt-2 block w-64 max-w-full overflow-hidden whitespace-normal rounded-2xl text-left ${
    own ? look.linkCard.own : look.linkCard.theirs
  }`;

  if (isGifClip(preview)) return <GifClip preview={preview} label={label} shell={shell} ids={ids} />;

  if (preview.kind === 'video' && preview.embed) {
    const embed = preview.embed;
    return (
      <span className={shell} onClick={stop} onKeyDown={stop} data-testid={`${ids}-card`} data-kind="video">
        {playing ? (
          embed.provider === 'file' ? (
            <video
              src={embed.src}
              controls
              autoPlay
              playsInline
              preload="none"
              className="block aspect-video w-full bg-[var(--ht-bg)]"
              data-testid={`${ids}-player`}
            />
          ) : (
            <iframe
              src={playerUrl(embed)}
              title={label}
              className="block aspect-video w-full border-0 bg-[var(--ht-bg)]"
              allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
              allowFullScreen
              referrerPolicy="strict-origin-when-cross-origin"
              sandbox="allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox"
              data-testid={`${ids}-player`}
            />
          )
        ) : (
          <button
            type="button"
            onClick={() => setPlaying(true)}
            aria-label={`Play video: ${label}`}
            data-testid={`${ids}-play`}
            className="relative block aspect-video w-full overflow-hidden bg-gradient-to-br from-slate-700 to-slate-900"
          >
            {preview.image && <img src={preview.image} alt="" draggable={false} className="h-full w-full object-cover" />}
            <span className="absolute inset-0 flex items-center justify-center">
              <span className="flex h-14 w-14 items-center justify-center rounded-full bg-black/60 text-white shadow-lg ring-1 ring-white/30">
                <Play size={24} className="ml-1" fill="currentColor" aria-hidden />
              </span>
            </span>
          </button>
        )}
        <OpenLink preview={preview} testId={`${ids}-open`}>
          <Words ids={ids} preview={preview} />
        </OpenLink>
      </span>
    );
  }

  if (preview.kind === 'audio' && preview.embed?.provider === 'file') {
    const embed = preview.embed;
    return (
      <span className={shell} onClick={stop} onKeyDown={stop} data-testid={`${ids}-card`} data-kind="audio">
        <OpenLink preview={preview} testId={`${ids}-open`}>
          <span className="flex items-center">
            {preview.image ? (
              <img src={preview.image} alt="" draggable={false} className="ml-3 h-12 w-12 shrink-0 rounded-lg object-cover" />
            ) : (
              <span className="ml-3 flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-white/10">
                <Music size={20} aria-hidden />
              </span>
            )}
            <Words ids={ids} preview={preview} />
          </span>
        </OpenLink>
        <span className="block px-2 pb-2">
          {playing ? (
            // Mounted only now, so nothing is asked of the file's site before the tap.
            <audio src={embed.src} controls autoPlay preload="none" className="block h-11 w-full" data-testid={`${ids}-player`} />
          ) : (
            <button
              type="button"
              onClick={() => setPlaying(true)}
              aria-label={`Play audio: ${label}`}
              data-testid={`${ids}-play`}
              className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-white/10 text-sm font-semibold hover:bg-white/15"
            >
              <Play size={15} fill="currentColor" aria-hidden /> Play
            </button>
          )}
        </span>
      </span>
    );
  }

  return (
    <span className={shell} onClick={stop} onKeyDown={stop} data-kind="link">
      <OpenLink preview={preview} testId={`${ids}-card`}>
        {preview.image && <img src={preview.image} alt="" draggable={false} className="block max-h-40 w-full object-cover" />}
        <Words ids={ids} preview={preview} />
      </OpenLink>
    </span>
  );
}

export type DraftPreview =
  | { status: 'loading'; url: string }
  | { status: 'ready'; url: string; preview: LinkPreview };

/** The preview about to be sent, above the composer: loading, then the card, with an X to send without it. */
export function LinkCardDraft({ draft, onDismiss, ids = 'link' }: { draft: DraftPreview; onDismiss: () => void; ids?: string }) {
  const preview = draft.status === 'ready' ? draft.preview : null;
  return (
    <div className="flex shrink-0 items-center gap-2 border-t border-white/5 bg-slate-900/95 py-1 pl-3 pr-1 text-slate-100" data-testid={`${ids}-draft`}>
      {draft.status === 'loading' ? (
        <span className="flex min-w-0 flex-1 items-center gap-2 text-xs text-slate-300" role="status" data-testid={`${ids}-draft-loading`}>
          <Loader2 size={14} className="shrink-0 animate-spin" aria-hidden />
          <span className="truncate">Making a preview of {hostOf(draft.url) || 'the link'}</span>
        </span>
      ) : preview ? (
        <span className="flex min-w-0 flex-1 items-center gap-2">
          {preview.image ? (
            <img src={preview.image} alt="" draggable={false} className="h-11 w-11 shrink-0 rounded-lg object-cover" />
          ) : (
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-white/10">
              {preview.kind === 'audio' ? <Music size={18} aria-hidden /> : preview.kind === 'video' ? <Play size={18} aria-hidden /> : <Link2 size={18} aria-hidden />}
            </span>
          )}
          <span className="min-w-0 flex-1" data-testid={`${ids}-draft-card`}>
            <Words ids={ids} preview={preview} compact />
          </span>
        </span>
      ) : null}
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Send without a preview"
        data-testid={`${ids}-draft-remove`}
        className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10"
      >
        <X size={17} aria-hidden />
      </button>
    </div>
  );
}
