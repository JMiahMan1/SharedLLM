import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ChevronDown, EyeOff, Sparkles, Undo2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { HiddenMemory, MemoryStory } from '../../types/api';
import PhotoViewer from './PhotoViewer';
import { photoDay } from './photoDates';
import { usePhotoUrl } from './usePhotoUrl';
import { useMemoryStories } from './useMemoryStories';

/** The best loved picture stands for the story, or the one in the middle. */
function cover(story: MemoryStory) {
  const still = story.pictures.filter((one) => !one.video); // a video may have no picture to show
  const pictures = still.length ? still : story.pictures;
  const loved = [...pictures].sort((a, b) => (b.hearts ?? 0) - (a.hearts ?? 0))[0];
  return loved.hearts ? loved : pictures[Math.floor(pictures.length / 2)];
}

function StoryCard({ story, onOpen }: { story: MemoryStory; onOpen: () => void }) {
  const { url } = usePhotoUrl(cover(story), 512);
  return (
    <li className="shrink-0 snap-start">
      <button
        type="button" onClick={onOpen} data-testid="memory-story"
        className="group relative flex h-56 w-40 items-end overflow-hidden rounded-2xl bg-gradient-to-br from-rose-500/40 to-indigo-600/40 text-left shadow-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400 sm:h-64 sm:w-48"
      >
        {url && <img src={url} alt="" className="absolute inset-0 h-full w-full object-cover transition-transform duration-500 group-hover:scale-105 motion-reduce:transition-none" />}
        <span className="relative w-full bg-gradient-to-t from-black/90 via-black/60 to-transparent p-3 pt-10 text-white">
          <span className="block break-words text-base font-bold leading-tight">{story.title}</span>
          <span className="mt-1 block text-xs text-white/85">{story.subtitle}</span>
        </span>
      </button>
    </li>
  );
}

function hiddenName(hidden: HiddenMemory): string {
  return hidden.kind === 'day' ? photoDay(Date.parse(`${hidden.what}T12:00:00Z`) / 1000) : hidden.what.startsWith('mine') ? 'One of your own photos' : 'A family photo';
}

function HiddenPicture({ what }: { what: string }) {
  const [source, id] = what.split(':');
  const { url } = usePhotoUrl({ source: source as 'family' | 'mine', id: Number(id), name: '', taken: 0 }, 512);
  return url ? <img src={url} alt="" className="h-12 w-12 shrink-0 rounded-lg object-cover" /> : <span className="h-12 w-12 shrink-0 rounded-lg bg-white/10" />;
}

/** The stories the family's photos tell today, and what was asked not to come up in them. */
export default function MemoryStories() {
  const query = useMemoryStories();
  const [open, setOpen] = useState<MemoryStory | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  const stories = query.data?.stories ?? [];
  const hidden = query.data?.hidden ?? [];

  // The morning's notice opens its story: /memories?story=day. Taken out of the address, so closing it is enough.
  const [address, setAddress] = useSearchParams();
  const wanted = address.get('story');
  const [asked, setAsked] = useState<string | null>(null);
  if (wanted && wanted !== asked) setAsked(wanted);
  useEffect(() => {
    if (!wanted) return;
    setAddress((now) => {
      now.delete('story');
      return now;
    }, { replace: true });
  }, [wanted, setAddress]);
  const shown = open ?? (asked ? stories.find((story) => story.id === asked) : undefined);

  const bringBack = async (one: HiddenMemory) => {
    try {
      await api.bringMemoryBack(one);
      await query.refetch();
    } catch (error) {
      toast.error(errorText(error, 'It could not be brought back'));
    }
  };

  if (!stories.length && !hidden.length) return null;
  return (
    <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="memory-stories-heading" data-testid="memory-stories">
      <div className="mb-3 flex items-center gap-2">
        <Sparkles size={18} className="shrink-0 text-rose-300" aria-hidden />
        <h2 id="memory-stories-heading" className="text-base font-semibold text-white">Remember this?</h2>
      </div>
      {stories.length > 0 ? (
        <ul className="-mx-4 flex snap-x scroll-px-4 gap-3 overflow-x-auto px-4 pb-2 sm:-mx-5 sm:scroll-px-5 sm:px-5">
          {stories.map((story) => <StoryCard key={story.id} story={story} onOpen={() => setOpen(story)} />)}
        </ul>
      ) : <p className="text-sm text-slate-300">No stories today.</p>}
      {hidden.length > 0 && (
        <div className="mt-2">
          <button type="button" onClick={() => setShowHidden((on) => !on)} aria-expanded={showHidden} className="flex min-h-11 items-center gap-2 text-sm text-slate-300 hover:text-white">
            <EyeOff size={16} className="shrink-0" aria-hidden /> Hidden from stories ({hidden.length})
            <ChevronDown size={16} className={`shrink-0 transition-transform ${showHidden ? 'rotate-180' : ''}`} aria-hidden />
          </button>
          {showHidden && (
            <ul className="space-y-2">
              {hidden.map((one) => (
                <li key={`${one.kind}-${one.what}-${one.everyone}`} className="flex flex-wrap items-center gap-3 rounded-xl bg-white/5 p-2">
                  {one.kind === 'photo' && <HiddenPicture what={one.what} />}
                  <p className="min-w-0 flex-1 text-sm text-slate-200">{hiddenName(one)}{one.everyone && <span className="block text-xs text-slate-400">Hidden for everyone by a parent</span>}</p>
                  <button type="button" onClick={() => void bringBack(one)} aria-label={`Bring back: ${hiddenName(one)}`} className="flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-3 text-sm font-medium text-white">
                    <Undo2 size={16} aria-hidden /> Bring back
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {shown && <PhotoViewer photos={shown.pictures} start={0} story={shown} onClose={() => { setOpen(null); setAsked(null); }} />}
    </section>
  );
}
