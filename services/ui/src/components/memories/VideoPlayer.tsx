import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';
import { photoDay } from './photoDates';

/** A family video, played as it arrives. `still` is shown until then, when Nextcloud has one. */
export default function VideoPlayer({ photo, still, onEnded }: { photo: MemoryPhoto; still: string | null; /** Over, or not playable for a few seconds: a running show goes on. */ onEnded: () => void }) {
  const address = useQuery({
    queryKey: ['memory-video', photo.source, photo.id], queryFn: () => api.getMemoryVideoUrl(photo),
    staleTime: 5 * 3_600_000, gcTime: 5 * 3_600_000, retry: 1, refetchOnWindowFocus: false,
  });
  const [broken, setBroken] = useState(false);
  const failed = broken || address.isError;
  useEffect(() => {
    if (!failed) return undefined;
    const timer = window.setTimeout(onEnded, 5000);
    return () => window.clearTimeout(timer);
  }, [failed, onEnded]);
  if (failed) {
    return (
      <div className="p-6 text-center text-sm text-white" role="alert">
        <p>This video could not be played here. You can save it and watch it with another app.</p>
        <button type="button" onClick={() => { setBroken(false); void address.refetch(); }} className="mt-3 min-h-11 rounded-xl bg-white/15 px-4 font-semibold">Try again</button>
      </div>
    );
  }
  if (!address.data) return <Loader2 size={32} className="animate-spin text-white/70" aria-label="Loading the video" />;
  return (
    // The controls are the video's own: a drag on its time line is not a swipe to the next photo.
    <video
      src={address.data} poster={still ?? undefined} controls autoPlay playsInline preload="metadata" onEnded={onEnded} onError={() => setBroken(true)}
      onPointerDown={(event) => event.stopPropagation()} aria-label={`Video from ${photoDay(photo.taken)}`} data-testid="memory-video"
      className="h-full w-full object-contain"
    />
  );
}
