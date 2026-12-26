import { useEffect, useRef, useState } from 'react';
import LinkCard from '../conversation/LinkCard';
import { FAMILY_LOOK } from '../conversation/looks';
import { useChatLinkPreview } from '../../hooks/useChatLinkPreview';

/** The addresses whose card is a video, so its place can be kept while it loads. */
const VIDEO_LINK = /^https?:\/\/(www\.|m\.|music\.)?(youtube\.com|youtu\.be|vimeo\.com)\//i;

/**
 * The card under a message of the family chat. It is asked for when the message
 * comes near the screen, and its place is kept meanwhile, so nothing jumps under
 * the reader's finger. `onSettled` lets the thread stay at its newest message.
 */
export default function ChatLinkCard({ room, url, own, onSettled }: { room: string; url: string; own: boolean; onSettled?: () => void }) {
  const placeRef = useRef<HTMLSpanElement | null>(null);
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined');
  const { preview } = useChatLinkPreview(room, url, near);

  useEffect(() => {
    const place = placeRef.current;
    if (near || !place) return;
    const observer = new IntersectionObserver((seen) => {
      if (seen.some((entry) => entry.isIntersecting)) setNear(true);
    }, { rootMargin: '300px 0px' });
    observer.observe(place);
    return () => observer.disconnect();
  }, [near]);

  const settled = preview !== undefined;
  useEffect(() => {
    if (settled) onSettled?.();
  }, [settled, onSettled]);

  if (preview) return <LinkCard preview={preview} own={own} look={FAMILY_LOOK} ids="chat-link" />;
  if (settled) return null;
  return (
    <span ref={placeRef} aria-hidden data-testid="chat-link-place"
      className={`mt-2 block w-64 max-w-full overflow-hidden rounded-2xl ${own ? FAMILY_LOOK.linkCard.own : FAMILY_LOOK.linkCard.theirs}`}>
      {VIDEO_LINK.test(url) && <span className="block aspect-video w-full bg-white/5 motion-safe:animate-pulse" />}
      <span className="block space-y-2 px-3 py-3">
        <span className="block h-3 w-4/5 rounded-full bg-white/10 motion-safe:animate-pulse" />
        <span className="block h-3 w-2/5 rounded-full bg-white/10 motion-safe:animate-pulse" />
      </span>
    </span>
  );
}
