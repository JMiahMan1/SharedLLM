import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { CheckCircle2, Circle, Heart, ImageOff, Images, Loader2, Users } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { MemoryPhoto, MemorySource } from '../../types/api';
import { errorText } from '../../lib/errorText';
import OnThisDayCard from '../gallery/OnThisDayCard';
import AddPhotos from './AddPhotos';
import PhotoViewer from './PhotoViewer';
import { monthName, photoDay, photoMonth } from './photoDates';
import { usePhotoUrl } from './usePhotoUrl';
import { useMemoryStories } from './useMemoryStories';
import { AlbumsRow, AlbumView, AddToAlbumButton } from './Albums';
import type { MemoryAlbum } from '../../types/api';

const PAGE = 120;
/** Ask again this often while the server lists an account for the first time. */
const ASK_AGAIN_MS = 4000;
const AWAY_KEY = 'memories-on-this-day-away';
const NAMES: Record<MemorySource, string> = { family: 'Family', mine: 'Mine' };
/** Load a little before a tile comes into view, and let it go well after. */
const NEAR = '900px 0px';

const today = () => new Date().toDateString();

function readAway(): boolean {
  try {
    return window.localStorage.getItem(AWAY_KEY) === today();
  } catch {
    return false;
  }
}

function useNear<T extends Element>(margin = NEAR): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === 'undefined') return undefined;
    const watch = new IntersectionObserver((entries) => setNear(entries[entries.length - 1].isIntersecting), { rootMargin: margin });
    watch.observe(ref.current);
    return () => watch.disconnect();
  }, [margin]);
  return [ref, near];
}

function Tile({ photo, onOpen, chosen }: { photo: MemoryPhoto; onOpen: () => void; /** Left out when nothing is being chosen. */ chosen?: boolean }) {
  const [ref, near] = useNear<HTMLButtonElement>();
  const { url, failed } = usePhotoUrl(photo, 512, near);
  return (
    <button
      ref={ref} type="button" onClick={onOpen} data-testid="memory-photo" aria-label={`Photo from ${photoDay(photo.taken)}`} aria-pressed={chosen}
      className="relative aspect-square overflow-hidden rounded-lg bg-slate-800/70 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400"
    >
      {url && <img src={url} alt="" className="h-full w-full object-cover" />}
      {failed && <ImageOff size={20} className="absolute inset-0 m-auto text-slate-500" aria-hidden />}
      {Boolean(photo.hearts) && <Heart size={16} className="absolute bottom-1.5 right-1.5 fill-rose-500 text-white drop-shadow" aria-hidden />}
      {chosen !== undefined && (
        <span className={`absolute inset-0 flex items-start justify-end p-1.5 ${chosen ? 'bg-rose-500/30 ring-2 ring-inset ring-rose-400' : ''}`}>
          {chosen ? <CheckCircle2 size={24} className="fill-rose-600 text-white" aria-hidden /> : <Circle size={24} className="text-white drop-shadow" aria-hidden />}
        </span>
      )}
    </button>
  );
}

function SmallPhoto({ photo }: { photo: MemoryPhoto }) {
  const { url } = usePhotoUrl(photo, 512);
  return url ? <img src={url} alt="" /> : null;
}

/** The household's Nextcloud photos and the signed-in person's own, together by the day they were taken. */
export default function FamilyPhotos() {
  const [source, setSource] = useState<MemorySource | ''>('');
  const [month, setMonth] = useState('');
  const [open, setOpen] = useState<{ photos: MemoryPhoto[] | null; at: number } | null>(null);
  const [away, setAway] = useState(readAway);
  /** Own pictures being chosen for the family; null while nobody is choosing. */
  const [chosen, setChosen] = useState<number[] | null>(null);
  const [sharing, setSharing] = useState(0);
  const [openAlbum, setOpenAlbum] = useState<MemoryAlbum | null>(null);
  const stories = useMemoryStories();

  const query = useInfiniteQuery({
    queryKey: ['memories-photos', source, month],
    initialPageParam: -1,
    queryFn: ({ pageParam }) => api.getMemoryPhotos({
      ...(source ? { source } : {}), limit: PAGE, ...(pageParam >= 0 ? { offset: pageParam } : month ? { month } : {}),
    }),
    getNextPageParam: (last) => last.next_offset ?? undefined,
    staleTime: 5 * 60_000,
    refetchInterval: (q) => (Object.values(q.state.data?.pages[0]?.sources ?? {}).some((s) => s.state === 'loading') ? ASK_AGAIN_MS : false),
  });
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = query;
  const pages = query.data?.pages;
  const first = pages?.[0];
  const photos = useMemo(() => {
    const seen = new Set<number>();
    return (pages ?? []).flatMap((page) => page.photos).filter((photo) => !seen.has(photo.id) && Boolean(seen.add(photo.id)));
  }, [pages]);
  const groups = useMemo(() => {
    const made: Array<{ month: string; from: number; photos: MemoryPhoto[] }> = [];
    photos.forEach((photo, index) => {
      const key = photoMonth(photo.taken);
      if (made[made.length - 1]?.month !== key) made.push({ month: key, from: index, photos: [] });
      made[made.length - 1].photos.push(photo);
    });
    return made;
  }, [photos]);
  const years = useMemo(() => {
    const made = new Map<string, Array<{ month: string; count: number }>>();
    for (const entry of first?.months ?? []) {
      const year = entry.month.slice(0, 4);
      made.set(year, [...(made.get(year) ?? []), entry]);
    }
    return [...made.entries()];
  }, [first?.months]);

  const more = useCallback(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);
  const [endRef, endNear] = useNear<HTMLDivElement>('1200px 0px');
  useEffect(() => {
    if (endNear) more();
  }, [endNear, more]);

  const share = async () => {
    const left = [...(chosen ?? [])];
    let shared = 0;
    try {
      while (left.length) {
        setSharing(left.length);
        await api.shareMemoryPhoto(left[0]);
        left.shift();
        shared += 1;
      }
      toast.success(`${shared} ${shared === 1 ? 'photo' : 'photos'} shared with the family`);
      setChosen(null);
    } catch (error) {
      setChosen(left); // what is left can be tried again
      toast.error(errorText(error, 'The rest could not be shared'));
    } finally {
      setSharing(0);
      void query.refetch();
    }
  };
  const pick = (source_: MemorySource | '') => {
    setSource(source_);
    setMonth('');
    setChosen(null);
  };

  const accounts = Object.entries(first?.sources ?? {}) as Array<[MemorySource, { state: string; count: number; message: string }]>;
  const loading = accounts.some(([, account]) => account.state === 'loading');
  const down = accounts.filter(([, account]) => account.state === 'unavailable');
  const thisYear = new Date().getFullYear();
  const memories = (first?.on_this_day ?? []).map((photo) => ({
    picture: { ...photo, id: String(photo.id), photo }, yearsAgo: thisYear - new Date(photo.taken * 1000).getUTCFullYear(),
  }));

  return (
    <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="family-photos-heading" data-testid="family-photos">
      {openAlbum ? (
        <AlbumView album={openAlbum} onClose={() => setOpenAlbum(null)} />
      ) : (
      <>
      <div className="mb-5">
        <AlbumsRow onOpen={setOpenAlbum} />
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="mr-auto flex items-center gap-2">
          <Images size={18} className="shrink-0 text-rose-300" aria-hidden />
          <h2 id="family-photos-heading" className="text-base font-semibold text-white">Family photos</h2>
          {first && first.total > 0 && <span className="text-xs text-slate-400" data-testid="family-photos-total">{first.total.toLocaleString()}</span>}
        </div>
        {accounts.length > 1 && (
          <div className="flex rounded-xl bg-white/5 p-1" role="group" aria-label="Whose photos">
            {(['', ...accounts.map(([name]) => name)] as Array<MemorySource | ''>).map((name) => (
              <button
                key={name || 'all'} type="button" aria-pressed={source === name} onClick={() => pick(name)}
                className={`min-h-11 rounded-lg px-3 text-sm font-medium ${source === name ? 'bg-rose-600 text-white' : 'text-slate-200 hover:bg-white/10'}`}
              >
                {name ? NAMES[name] : 'All'}
              </button>
            ))}
          </div>
        )}
        {chosen === null && (
          <button type="button" onClick={() => setChosen([])} className="min-h-11 rounded-xl bg-white/10 px-3 text-sm font-medium text-slate-200 hover:bg-white/15">
            Select photos
          </button>
        )}
        {years.length > 0 && (
          <label className="flex items-center gap-2 text-sm text-slate-300">
            Go to
            <select
              value={month} onChange={(event) => setMonth(event.target.value)} data-testid="family-photos-month"
              className="min-h-11 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-100"
            >
              <option value="">Newest</option>
              {years.map(([year, months]) => (
                <optgroup key={year} label={year}>
                  {months.map((entry) => <option key={entry.month} value={entry.month}>{monthName(entry.month)}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
        )}
      </div>

      {accounts.some(([name]) => name === 'mine') && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <AddPhotos />
          {chosen === null ? (
            <button type="button" onClick={() => { pick('mine'); setChosen([]); }} data-testid="choose-to-share" className="flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15">
              <Users size={16} className="shrink-0" aria-hidden /> Share with the family
            </button>
          ) : (
            <div className="sticky top-2 z-30 flex w-full flex-wrap items-center gap-2 rounded-xl border border-rose-400/30 bg-slate-950 p-2 pl-3" data-testid="share-bar">
              <p className="min-w-0 flex-1 basis-40 text-sm text-slate-100">{chosen.length ? `${chosen.length} chosen. The family gets a copy.` : 'Tap your photos the family should have.'}</p>
              <button type="button" onClick={() => setChosen(null)} disabled={sharing > 0} className="min-h-11 rounded-xl px-3 text-sm font-medium text-slate-200 hover:bg-white/10">Cancel</button>
              <AddToAlbumButton photos={photos.filter((p) => chosen.includes(p.id)).map((p) => ({ id: p.id, source: p.source }))} onDone={() => setChosen(null)} />
              <button type="button" onClick={() => void share()} disabled={!chosen.length || sharing > 0} className="flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white disabled:opacity-50">
                {sharing > 0 && <Loader2 size={16} className="animate-spin" aria-hidden />} {sharing > 0 ? `${sharing} to go` : 'Share'}
              </button>
            </div>
          )}
        </div>
      )}

      {!away && memories.length > 0 && !stories.isLoading && !stories.data?.stories.some((story) => story.id === 'day') && (
        <div className="mb-4">
          <OnThisDayCard
            entries={memories}
            thumb={(picture) => <SmallPhoto photo={picture.photo} />}
            onOpen={() => setOpen({ photos: first?.on_this_day ?? [], at: 0 })}
            onDismiss={() => {
              setAway(true);
              try {
                window.localStorage.setItem(AWAY_KEY, today());
              } catch { /* it comes back next time */ }
            }}
          />
        </div>
      )}

      {down.map(([name, account]) => (
        <div key={name} role="alert" className="mb-3 flex flex-wrap items-center gap-3 rounded-xl border border-amber-400/20 bg-amber-500/10 p-3 text-sm text-amber-100">
          <p className="min-w-0 flex-1">{name === 'family' ? 'The family photos' : 'Your own photos'} cannot be shown right now. {account.message}</p>
          <button type="button" onClick={() => void query.refetch()} className="min-h-11 rounded-xl bg-white/10 px-4 font-semibold">Try again</button>
        </div>
      ))}
      {query.isError && !first && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-rose-400/20 bg-rose-500/10 p-3 text-sm text-rose-100">
          <p className="min-w-0 flex-1">{errorText(query.error, 'The photos could not be loaded.')}</p>
          <button type="button" onClick={() => void query.refetch()} className="min-h-11 rounded-xl bg-white/10 px-4 font-semibold">Try again</button>
        </div>
      )}
      {(query.isLoading || loading) && (
        <p role="status" className="flex items-center gap-2 py-4 text-sm text-slate-300">
          <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden />
          {loading ? 'Looking through the photos. The first time takes about a minute.' : 'Loading photos...'}
        </p>
      )}
      {first && !loading && !down.length && photos.length === 0 && (
        <p className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300">
          {accounts.length
            ? 'No photos yet. Pictures in the photo folders of Nextcloud show up here by themselves.'
            : 'No Nextcloud account is connected yet. Add one under Settings > Integrations to see your photos here.'}
        </p>
      )}

      {groups.map((group) => (
        <div key={group.month} className="mb-5">
          <h3 className="mb-2 text-sm font-semibold text-slate-200">{monthName(group.month)}</h3>
          <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-4 lg:grid-cols-6">
            {group.photos.map((photo, index) => (
              <Tile
                key={photo.id} photo={photo} chosen={chosen?.includes(photo.id)}
                onOpen={() => (chosen
                  ? setChosen(chosen.includes(photo.id) ? chosen.filter((id) => id !== photo.id) : [...chosen, photo.id])
                  : setOpen({ photos: null, at: group.from + index }))}
              />
            ))}
          </div>
        </div>
      ))}
      <div ref={endRef} />
      {hasNextPage && (
        <button type="button" onClick={more} disabled={isFetchingNextPage} className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-white/5 text-sm font-medium text-slate-200 hover:bg-white/10">
          {isFetchingNextPage && <Loader2 size={16} className="animate-spin" aria-hidden />} Older photos
        </button>
      )}
      {open && (
        <PhotoViewer photos={open.photos ?? photos} start={open.at} onClose={() => setOpen(null)} onNearEnd={open.photos ? undefined : more} />
      )}
      </>
      )}
    </section>
  );
}
