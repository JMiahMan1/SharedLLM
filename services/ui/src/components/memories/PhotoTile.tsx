import { CheckCircle2, Circle, Heart, ImageOff, Play } from 'lucide-react';
import type { MemoryPhoto } from '../../types/api';
import { photoDay } from './photoDates';
import { useNear } from './useNear';
import { usePhotoUrl } from './usePhotoUrl';

/** One photo in a grid. `chosen` is left out while nobody is choosing. */
export default function PhotoTile({ photo, onOpen, chosen }: { photo: MemoryPhoto; onOpen: () => void; chosen?: boolean }) {
  const [ref, near] = useNear<HTMLButtonElement>();
  const { url, failed } = usePhotoUrl(photo, 512, near);
  return (
    <button
      ref={ref} type="button" onClick={onOpen} data-testid="memory-photo" aria-label={`${photo.video ? 'Video' : 'Photo'} from ${photoDay(photo.taken)}`} aria-pressed={chosen}
      className="relative aspect-square overflow-hidden rounded-lg bg-slate-800/70 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400"
    >
      {url && <img src={url} alt="" className="h-full w-full object-cover" />}
      {photo.video && (
        <span className="absolute inset-0 m-auto flex h-10 w-10 items-center justify-center rounded-full bg-black/55 text-white" data-testid="video-sign"><Play size={18} className="ml-0.5 fill-current" aria-hidden /></span>
      )}
      {failed && !photo.video && <ImageOff size={20} className="absolute inset-0 m-auto text-slate-500" aria-hidden />}
      {Boolean(photo.hearts) && <Heart size={16} className="absolute bottom-1.5 right-1.5 fill-rose-500 text-white drop-shadow" aria-hidden />}
      {chosen !== undefined && (
        <span className={`absolute inset-0 flex items-start justify-end p-1.5 ${chosen ? 'bg-rose-500/30 ring-2 ring-inset ring-rose-400' : ''}`}>
          {chosen ? <CheckCircle2 size={24} className="fill-rose-600 text-white" aria-hidden /> : <Circle size={24} className="text-white drop-shadow" aria-hidden />}
        </span>
      )}
    </button>
  );
}
