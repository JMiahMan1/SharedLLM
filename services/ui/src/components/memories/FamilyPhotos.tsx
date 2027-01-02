import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { FolderHeart, Image as Picture, Images, Loader2, Users } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { MemoryPhoto, MemorySource } from '../../types/api';
import { errorText } from '../../lib/errorText';
import OnThisDayCard from '../gallery/OnThisDayCard';
import AddPhotos from './AddPhotos';
import AlbumPicker from './AlbumPicker';
import BackupLink from './BackupLink';
import BottomSheet from '../ui/BottomSheet';
import PhotoTile from './PhotoTile';
import PhotoViewer from './PhotoViewer';
import { monthName, photoMonth } from './photoDates';
import { analyzeMemoriesPhotos, memoryPhotoKey } from '../../lib/memories/analyzeMemoriesPhotos';
import { useAlbums, useFillAlbum } from './useAlbums';
import { usePhotoUrl } from './usePhotoUrl';
import { useNear } from './useNear';
import { useMemoryStories } from './useMemoryStories';

const PAGE = 120;
/** Ask again this often while the server lists an account for the first time. */
const ASK_AGAIN_MS = 4000;
const AWAY_KEY = 'memories-on-this-day-away';
const NAMES: Record<MemorySource, string> = { family: 'Family', mine: 'Mine' };

const BUTTON = 'flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15';

const today = () => new Date().toDateString();

function readAway(): boolean {
  try {
    return window.localStorage.getItem(AWAY_KEY) === today();
  } catch {
    return false;
  }
}

function SmallPhoto({ photo }: { photo: MemoryPhoto }) {
  const { url } = usePhotoUrl(photo, 512);
  return url ? <img src={url} alt="" /> : null;
}

/** The household's Nextcloud photos and the signed-in person's own, together by the day they were taken. */
export default function FamilyPhotos() {
  const [source, setSource] = useState<MemorySource | ''>('');
  const [month, setMonth] = useState('');
  const [face, setFace] = useState('');
  const [open, setOpen] = useState<{ photos: MemoryPhoto[] | null; at: number } | null>(null);
  const [away, setAway] = useState(readAway);
  const [mode, setMode] = useState<'share' | 'album' | 'frame' | null>(null);
  const [chosen, setChosen] = useState<MemoryPhoto[]>([]);
  const [sharing, setSharing] = useState(0);
  const [frameSending, setFrameSending] = useState(0);
  const [frameId, setFrameId] = useState('');
  const [frameCaption, setFrameCaption] = useState('');
  const [picking, setPicking] = useState(false);
  const [search, setSearch] = useState('');
  const [hits, setHits] = useState<Set<string> | null>(null);
  // Photos the server has been asked to describe on this visit, so a refetch
  // does not ask twice while the first run is still going.
  const describedRef = useRef('');
  // An album's "Add photos" comes here: /memories?addto=3, and goes back to it afterwards.
  const [address, setAddress] = useSearchParams();
  const wanted = Number(address.get('addto')) || 0;
  const albums = useAlbums();
  const target = wanted ? albums.data?.find((album) => album.id === wanted) : undefined;
  const choosing = wanted ? 'album' : mode;
  const { left: adding, fill } = useFillAlbum();
  const working = sharing > 0 || adding > 0 || frameSending > 0;
  const cache = useQueryClient();
  const frames = useQuery({ queryKey: ['picture-frames'], queryFn: () => api.getFrames(), staleTime: 60_000, retry: false });
  const frameReady = (frames.data ?? []).filter((frame) => frame.paired);
  const top = useRef<HTMLElement>(null);
  useEffect(() => {
    if (wanted) top.current?.scrollIntoView?.({ block: 'start' });
  }, [wanted]);
  const stop = () => {
    setChosen([]);
    setMode(null);
    setPicking(false);
    setFrameId('');
    setFrameCaption('');
    if (wanted) setAddress({ album: String(wanted) }, { replace: true });
  };
  const stories = useMemoryStories();

  const profiles = useQuery({
    queryKey: ['memory-faces'],
    queryFn: () => api.getMemoryFaces(),
    staleTime: 5 * 60_000,
  });
  const faceNames = profiles.data?.names ?? [];
  const query = useInfiniteQuery({
    queryKey: ['memories-photos', source, month, face],
    initialPageParam: -1,
    queryFn: ({ pageParam }) => api.getMemoryPhotos({
      ...(source ? { source } : {}), ...(face ? { face } : {}), limit: PAGE,
      ...(pageParam >= 0 ? { offset: pageParam } : month ? { month } : {}),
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
  // What the photos show, searched across the server's kept descriptions.
  useEffect(() => {
    const term = search.trim();
    if (term.length < 2) {
      setHits(null);
      return;
    }
    let live = true;
    const timer = window.setTimeout(() => {
      api.searchPhotoMetadata({ store: 'memories', q: term, limit: 200 })
        .then((res) => {
          if (live) setHits(new Set((res.results ?? []).map((result) => result.key)));
        })
        .catch(() => {
          if (live) setHits(null);
        });
    }, 400);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [search]);
  // Ask the server to describe the photos on screen; already-described ones
  // come back instantly and stay out of the vision model's way.
  useEffect(() => {
    if (!photos.length) return;
    const all = photos.map(memoryPhotoKey).join(',');
    if (describedRef.current === all) return;
    describedRef.current = all;
    void analyzeMemoriesPhotos(photos.filter((photo) => !photo.video).slice(0, 120));
  }, [photos]);
  const visible = useMemo(
    () => (hits ? photos.filter((photo) => hits.has(memoryPhotoKey(photo))) : photos),
    [photos, hits],
  );
  const groups = useMemo(() => {
    const made: Array<{ month: string; from: number; photos: MemoryPhoto[] }> = [];
    visible.forEach((photo, index) => {
      const key = photoMonth(photo.taken);
      if (made[made.length - 1]?.month !== key) made.push({ month: key, from: index, photos: [] });
      made[made.length - 1].photos.push(photo);
    });
    return made;
  }, [visible]);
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
    const left = [...chosen];
    let shared = 0;
    try {
      while (left.length) {
        setSharing(left.length);
        await api.shareMemoryPhoto(left[0].id);
        left.shift();
        shared += 1;
      }
      toast.success(`${shared} ${shared === 1 ? 'photo' : 'photos'} shared with the family`);
      stop();
    } catch (error) {
      setChosen(left); // what is left can be tried again
      toast.error(errorText(error, 'The rest could not be shared'));
    } finally {
      setSharing(0);
      void query.refetch();
    }
  };
  const sendToFrame = async () => {
    const frame = frameReady.find((one) => one.id === frameId);
    if (!frame) return;
    const sendable = chosen.filter((one) => !one.video);
    const skipped = chosen.length - sendable.length;
    if (!sendable.length) {
      toast.error('Videos cannot be sent to a picture frame.');
      return;
    }
    const left = [...sendable];
    let sent = 0;
    let queued = 0;
    try {
      while (left.length) {
        setFrameSending(left.length);
        const { status } = await api.sendMemoryToFrame(frame.id, left[0], frameCaption.trim() || undefined);
        if (status === 'queued') queued += 1;
        else sent += 1;
        left.shift();
      }
      const total = sent + queued;
      const where = `${total} ${total === 1 ? 'photo' : 'photos'}`;
      const tail = skipped ? ` (${skipped} video${skipped === 1 ? '' : 's'} skipped)` : '';
      if (queued > 0 && sent === 0) toast.success(`${frame.name} is off right now. ${where} will be sent when it is on again.${tail}`);
      else if (queued > 0) toast.success(`${sent} sent to ${frame.name}, and ${queued} more will be sent when it is on again.${tail}`);
      else toast.success(`${where} sent to ${frame.name}.${tail}`);
      stop();
    } catch (error) {
      setChosen([...left, ...chosen.filter((one) => one.video)]);
      toast.error(errorText(error, (sent + queued) ? `Sent ${sent + queued}, but the rest could not be sent to ${frame.name}` : `The photos could not be sent to ${frame.name}`));
    } finally {
      setFrameSending(0);
      void cache.invalidateQueries({ queryKey: ['picture-frames'] });
    }
  };
  const pick = (source_: MemorySource | '') => {
    setSource(source_);
    setMonth('');
    setFace('');
    if (mode === 'share' || mode === 'frame') stop();
  };

  const accounts = Object.entries(first?.sources ?? {}) as Array<[MemorySource, { state: string; count: number; message: string }]>;
  const loading = accounts.some(([, account]) => account.state === 'loading');
  const down = accounts.filter(([, account]) => account.state === 'unavailable');
  const thisYear = new Date().getFullYear();
  const memories = (first?.on_this_day ?? []).map((photo) => ({
    picture: { ...photo, id: String(photo.id), photo }, yearsAgo: thisYear - new Date(photo.taken * 1000).getUTCFullYear(),
  }));

  return (
    <section ref={top} className="glass-panel min-w-0 scroll-mt-20 p-4 sm:p-5" aria-labelledby="family-photos-heading" data-testid="family-photos">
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
        {faceNames.length > 0 && (
          <label className="flex items-center gap-2 text-sm text-slate-300">
            Person
            <select
              value={face} onChange={(event) => setFace(event.target.value)} data-testid="family-photos-face" aria-label="Search by person"
              className="min-h-11 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-100"
            >
              <option value="">All people</option>
              {faceNames.map((profile) => (
                <option key={profile.name} value={profile.name}>{profile.name} ({profile.photos})</option>
              ))}
            </select>
          </label>
        )}
        {photos.length > 0 && (
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search what photos show"
            data-testid="family-photos-search"
            aria-label="Search photos by what they show"
            className="min-h-11 min-w-40 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-100"
          />
        )}
      </div>

      {choosing ? (
        <div className="sticky top-2 z-30 mb-4 flex w-full flex-wrap items-center gap-2 rounded-xl border border-rose-400/30 bg-slate-950 p-2 pl-3" data-testid={choosing === 'share' ? 'share-bar' : choosing === 'frame' ? 'frame-send-bar' : 'album-bar'}>
          <p className="min-w-0 flex-1 basis-40 break-words text-sm text-slate-100">
            {choosing === 'share'
              ? (chosen.length ? `${chosen.length} chosen. The family gets a copy.` : 'Tap your photos the family should have.')
              : choosing === 'frame'
                ? (chosen.length ? `${chosen.length} chosen to send to a picture frame.` : 'Tap the photos to send to a picture frame.')
                : chosen.length
                  ? `${chosen.length} chosen.${chosen.some((one) => one.source === 'mine') ? ' The family gets a copy of your own.' : ''}`
                  : `Tap the photos for ${target ? `"${target.title}"` : 'the album'}.`}
          </p>
          {choosing === 'frame' && (
            <>
              <label className="flex min-w-0 items-center gap-2 text-sm text-slate-200">
                Frame
                <select value={frameId} onChange={(event) => setFrameId(event.target.value)} aria-label="Picture frame" className="min-h-11 min-w-0 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-100">
                  <option value="">Choose a frame</option>
                  {frameReady.map((frame) => <option key={frame.id} value={frame.id}>{frame.name}</option>)}
                </select>
              </label>
              <label className="flex min-w-0 items-center gap-2 text-sm text-slate-200">
                Caption
                <input value={frameCaption} maxLength={300} onChange={(event) => setFrameCaption(event.target.value)} placeholder="Optional" className="min-h-11 min-w-0 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-100" />
              </label>
            </>
          )}
          <button type="button" onClick={stop} disabled={working} className="min-h-11 rounded-xl px-3 text-sm font-medium text-slate-200 hover:bg-white/10">Cancel</button>
          <button
            type="button" disabled={!chosen.length || working || (wanted > 0 && !target) || (choosing === 'frame' && !frameId)}
            onClick={() => {
              if (choosing === 'share') void share();
              else if (choosing === 'frame') void sendToFrame();
              else if (target) void fill(target, chosen).then((done) => done && stop());
              else setPicking(true);
            }}
            className="flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white disabled:opacity-50"
          >
            {working && <Loader2 size={16} className="animate-spin" aria-hidden />} {working ? `${sharing || adding || frameSending} to go` : choosing === 'share' ? 'Share' : choosing === 'frame' ? 'Send' : 'Add'}
          </button>
        </div>
      ) : photos.length > 0 || accounts.some(([name]) => name === 'mine') ? (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          {accounts.some(([name]) => name === 'mine') && (
            <>
              <AddPhotos />
              <BackupLink />
              <button type="button" onClick={() => { pick('mine'); setMode('share'); }} data-testid="choose-to-share" className={BUTTON}>
                <Users size={16} className="shrink-0" aria-hidden /> Share with the family
              </button>
            </>
          )}
          {photos.length > 0 && (
            <button type="button" onClick={() => setMode('album')} data-testid="choose-for-album" className={BUTTON}>
              <FolderHeart size={16} className="shrink-0" aria-hidden /> Add to an album
            </button>
          )}
          {photos.length > 0 && frameReady.length > 0 && (
            <button type="button" onClick={() => { setFrameId(frameReady.length === 1 ? frameReady[0].id : ''); setMode('frame'); }} data-testid="choose-for-frame" className={BUTTON}>
              <Picture size={16} className="shrink-0" aria-hidden /> Send to a frame
            </button>
          )}
        </div>
      ) : null}
      <BottomSheet open={picking} onClose={() => setPicking(false)} title="Which album?">
        <AlbumPicker photos={chosen} onDone={stop} />
      </BottomSheet>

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
            ? face
              ? `No photos with ${face} yet.`
              : 'No photos yet. Pictures in the photo folders of Nextcloud show up here by themselves.'
            : 'No Nextcloud account is connected yet. Add one under Settings > Integrations to see your photos here.'}
        </p>
      )}

      {hits && visible.length === 0 && photos.length > 0 && (
        <p className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300" data-testid="family-photos-search-empty">
          No photos match &ldquo;{search.trim()}&rdquo; yet. Photos are described as they are seen, so newly added ones may need a moment.
        </p>
      )}
      {groups.map((group) => (
        <div key={group.month} className="mb-5">
          <h3 className="mb-2 text-sm font-semibold text-slate-200">{monthName(group.month)}</h3>
          <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-4 lg:grid-cols-6">
            {group.photos.map((photo, index) => (
              <PhotoTile
                key={photo.id} photo={photo} chosen={choosing ? chosen.some((one) => one.id === photo.id) : undefined}
                onOpen={() => (choosing
                  ? setChosen(chosen.some((one) => one.id === photo.id) ? chosen.filter((one) => one.id !== photo.id) : [...chosen, photo])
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
        <PhotoViewer photos={open.photos ?? visible} start={open.at} onClose={() => setOpen(null)} onNearEnd={open.photos ? undefined : more} />
      )}
    </section>
  );
}
