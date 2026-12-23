import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, CheckSquare, Flame, Heart, ImageMinus, ImagePlus, Images, Loader2, MessageSquare, Mic, Play, Trash2, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { GalleryItemStats } from '../../lib/beloved/activity';
import { isSealedMessage, type PrivateVault } from '../../lib/privateChatCrypto';
import { MAX_ATTACHMENT_BYTES, timeLabel, type TalkMessage } from './chatModel';
import {
  buildGallery,
  countLabel,
  filterGallery,
  groupByDay,
  inGallery,
  itemBlobs,
  justifyRows,
  knownAspect,
  removable,
  shownPicture,
  sortGallery,
  stampLabel,
  startCandidates,
  type GalleryFilter,
  type GalleryItem,
  type GallerySort,
  type Opened,
} from './privateGalleryModel';
import { recordMembership, useGalleryEntries, useMembership, writeGalleryStart } from './useGalleryMembership';
import { currentEdits, withEdits } from './privateGalleryEdits';
import { deleteGalleryEdits, originalPicture, readEditRecipe, revertGalleryEdit, saveGalleryEdit } from './useGalleryEdits';
import { usePhotoEditGate } from '../photoEditor/usePhotoEditGate';
import { isIdentity, type EditRecipe } from '../../lib/photoEdit/recipe';
import { formatDuration } from '../../lib/privateVideoMedia';
import { knownFrom } from '../../lib/galleryImport';
import PrivateGalleryImport from './PrivateGalleryImport';
import PrivateGalleryViewer from './PrivateGalleryViewer';
import PrivateSlideshow from './PrivateSlideshow';
import SlideshowStartSheet from '../gallery/SlideshowStartSheet';
import { defaultChoices, loadChoices, picturesForSource, saveChoices } from '../gallery/slideshowModel';
import { useReducedMotion } from '../gallery/useReducedMotion';
import DateScrubber from '../gallery/DateScrubber';
import OnThisDayCard from '../gallery/OnThisDayCard';
import { onThisDay } from '../gallery/onThisDay';
import type { GalleryAlbum, GalleryPicture, SlideshowOrder, SlideshowSettings, SlideshowSource, SlideshowStartOptions } from '../gallery/types';
import { errorText } from './privateChatModel';
import { noSave, useNearScreen, usePrivatePicture } from './usePrivatePicture';

/** The gateway answers at most this many messages a page; the gallery reads one page. */
const GALLERY_HISTORY = 200;

/** Where this device remembers the slideshow choices (only the choices, never the pictures). */
const SLIDESHOW_CHOICES_KEY = 'private-slideshow-choices';

/** Where this device remembers that the On this day card was put away, and for which day. */
const ON_THIS_DAY_KEY = 'private-gallery-on-this-day';

/** The day a storage date names, in this device's own timezone: 2026-12-23. */
function todayString(): string {
  return new Date().toLocaleDateString('en-CA');
}

/** Seconds since the epoch, read when it is needed (not during render's pure work). */
const secondsNow = () => Math.floor(Date.now() / 1000);

function detailMessages(response: unknown): TalkMessage[] {
  const detail = (response as { detail?: { messages?: unknown } } | undefined)?.detail;
  return Array.isArray(detail?.messages) ? (detail.messages as TalkMessage[]) : [];
}

/**
 * The private chat's encrypted gallery: the pictures and clips from the chat
 * that were put in it (Add to gallery in the thread, or a "save to gallery"
 * reply), and every picture added straight to it (Add pictures, an import from
 * Between), newest first and grouped by day: a sent picture by when it was
 * sent, an added one by when it was taken. Remove from gallery takes a chat
 * picture out without deleting it from the chat. Either parent can open
 * one full screen and comment on it; a comment is a sealed message naming the
 * picture, so the server sees only ciphertext (not even how many comments a
 * picture has). Built from the chat's own messages and dropped on lock.
 */
export default function PrivateGallery({
  token,
  vault,
  messages,
  myActorIds,
  initialBlob,
  onClose,
  onChanged,
  onDelete,
  belovedAllowed = true,
}: {
  token: string;
  vault: PrivateVault;
  /** The thread's messages (the newest), merged with the gallery's own longer read. */
  messages: TalkMessage[];
  myActorIds: ReadonlySet<string>;
  /** Open straight on this picture (a comment in the thread was tapped). */
  initialBlob?: string;
  onClose: () => void;
  onChanged: () => void;
  onDelete: (messageId: number, blobs?: string[]) => Promise<void>;
  belovedAllowed?: boolean;
}) {
  const queryClient = useQueryClient();
  const galleryStatsQuery = useQuery({
    queryKey: ['beloved-gallery-stats', token],
    queryFn: () => api.getGalleryStats?.(token) ?? Promise.resolve({ me: '', items: {} }),
    enabled: belovedAllowed && Boolean(api.getGalleryStats),
    staleTime: 30_000,
  });
  const galleryStats = useMemo(() => galleryStatsQuery.data?.items ?? {}, [galleryStatsQuery.data?.items]);
  const myGalleryUser = galleryStatsQuery.data?.me ?? '';

  const updateStatsCache = useCallback(
    (itemId: string, updated: GalleryItemStats) => {
      queryClient.setQueryData<{ me: string; items: Record<string, GalleryItemStats> } | undefined>(
        ['beloved-gallery-stats', token],
        (prev) => ({
          me: prev?.me ?? myGalleryUser,
          items: { ...(prev?.items ?? {}), [itemId]: updated },
        }),
      );
    },
    [queryClient, token, myGalleryUser],
  );

  const recordView = useCallback(
    async (itemId: string) => {
      if (!belovedAllowed || !api.recordGalleryView) return;
      try {
        const res = await api.recordGalleryView(token, itemId);
        updateStatsCache(itemId, {
          views: res.views,
          favourites: res.favourites,
          total_views: res.total_views,
          favourited: res.favourited,
        });
      } catch {
        // Best-effort metadata signal; never block viewing.
      }
    },
    [belovedAllowed, token, updateStatsCache],
  );

  const toggleFavourite = useCallback(
    async (itemId: string, nextFavourite: boolean) => {
      if (!belovedAllowed || !api.toggleGalleryFavourite) return;
      try {
        const res = await api.toggleGalleryFavourite(token, itemId, nextFavourite);
        updateStatsCache(itemId, {
          views: res.views,
          favourites: res.favourites,
          total_views: res.total_views,
          favourited: res.favourited,
        });
      } catch (error) {
        toast.error(errorText(error, 'Could not update favourite'));
      }
    },
    [belovedAllowed, token, updateStatsCache],
  );
  const history = useQuery({
    queryKey: ['private-gallery', token],
    queryFn: () => api.getPrivateMessages(token, GALLERY_HISTORY),
    staleTime: 0,
  });
  const all = useMemo(() => {
    const byId = new Map<number, TalkMessage>();
    for (const m of [...detailMessages(history.data), ...messages]) {
      if (typeof m.id === 'number') byId.set(m.id, m);
    }
    return [...byId.values()].sort((a, b) => Number(a.id) - Number(b.id));
  }, [history.data, messages]);

  const { query: entries, opened: added, opening: entriesOpening } = useGalleryEntries(token, vault);
  const [importing, setImporting] = useState(false);

  const [opened, setOpened] = useState<Record<string, Opened>>({});
  useEffect(() => {
    const todo = all.filter((m) => !(String(m.id) in opened) && isSealedMessage(m.message));
    if (!todo.length) return;
    let live = true;
    void Promise.all(todo.map(async (m) => [String(m.id), (await vault.open(m.message).catch(() => null)) ?? 'unreadable'] as const)).then(
      (pairs) => {
        if (live && vault.unlocked) setOpened((current) => ({ ...current, ...Object.fromEntries(pairs) }));
      },
    );
    return () => {
      live = false;
    };
  }, [all, opened, vault]);

  // Everything in the chat that could be in the gallery, and what is.
  const everything = useMemo(() => buildGallery(all, opened, myActorIds, added), [all, opened, myActorIds, added]);
  const membership = useMembership(all, opened, added);
  // Edited pictures show their newest edit; the original stays as it is, under the same blob.
  const edits = useMemo(() => currentEdits(added), [added]);
  const items = useMemo(() => withEdits(inGallery(everything, membership.members), edits), [everything, membership.members, edits]);
  const [filter, setFilter] = useState<GalleryFilter>('all');
  const [sort, setSort] = useState<GallerySort>('recent');
  const videoCount = useMemo(() => items.filter((item) => item.video).length, [items]);
  const audioCount = useMemo(() => items.filter((item) => item.audio).length, [items]);
  const photoCount = items.length - videoCount - audioCount;
  const favouriteCount = useMemo(() => items.filter((item) => Boolean(galleryStats[item.blob]?.favourited)).length, [items, galleryStats]);
  // A filter with nothing left in it falls back to everything.
  const effectiveFilter: GalleryFilter =
    (filter === 'videos' && videoCount === 0) ||
    (filter === 'photos' && photoCount === 0) ||
    (filter === 'audio' && audioCount === 0) ||
    (filter === 'favourites' && favouriteCount === 0)
      ? 'all'
      : filter;
  const filtered = useMemo(() => filterGallery(items, effectiveFilter, galleryStats), [items, effectiveFilter, galleryStats]);
  const shown = useMemo(() => sortGallery(filtered, sort, galleryStats), [filtered, sort, galleryStats]);
  const days = useMemo(
    () => (sort === 'most_viewed' ? (shown.length ? [{ key: 'most-viewed', label: 'Most viewed', items: shown }] : []) : groupByDay(shown)),
    [shown, sort],
  );
  const [chosen, setChosen] = useState<string | undefined>(initialBlob);
  // The viewer moves through what is on screen; a picture opened from the thread may be filtered out.
  const viewList = chosen && !shown.some((item) => item.blob === chosen) ? items : shown;
  const viewIndex = chosen ? viewList.findIndex((item) => item.blob === chosen) : -1;
  const viewing = viewIndex >= 0 ? viewList[viewIndex] : undefined;
  const decrypting = history.isLoading || entriesOpening || all.some((m) => isSealedMessage(m.message) && !(String(m.id) in opened));

  // The first phone to open the gallery since it became opt-in writes the start (once, sealed):
  // sent stills and clips from before it stay in, animated pictures from before it leave.
  const canStart = !decrypting && !membership.started && !history.isError && !entries.isError && entries.isSuccess;
  const refetchEntries = entries.refetch;
  const startTried = useRef(false);
  useEffect(() => {
    if (!canStart || startTried.current) return;
    startTried.current = true;
    writeGalleryStart(token, vault, startCandidates(all, opened)).then(
      () => void refetchEntries(),
      () => {
        // Tried again the next time the gallery opens; until then it shows what it would hold.
      },
    );
  }, [canStart, token, vault, all, opened, refetchEntries]);

  // Each picture's shape, learnt when it is decrypted (numbers only), for the justified rows.
  const [aspects, setAspects] = useState<Record<string, number>>({});
  const learnAspect = useCallback((blob: string, aspect: number) => {
    setAspects((current) => (Math.abs((current[blob] ?? 0) - aspect) < 0.01 ? current : { ...current, [blob]: aspect }));
  }, []);
  const aspectOf = (item: GalleryItem) => aspects[item.blob] ?? knownAspect(item) ?? (item.video ? 16 / 9 : 1);

  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const toggleSelected = (blob: string) =>
    setSelected((current) => (current.includes(blob) ? current.filter((b) => b !== blob) : [...current, blob]));
  const stopSelecting = () => {
    setSelecting(false);
    setSelected([]);
  };
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // The start sheet and the show it chooses: whether the sheet is open, where
  // it was opened from, and the show's own list, order and choices.
  const [sheetOpen, setSheetOpen] = useState(false);
  const [sheetFrom, setSheetFrom] = useState<GalleryItem | null>(null);
  const [sheetHint, setSheetHint] = useState<SlideshowSource | null>(null);
  const [slideshow, setSlideshow] = useState<{ items: GalleryItem[]; order: SlideshowOrder; anchorBlob?: string; settings: SlideshowSettings } | null>(null);
  const reducedMotion = useReducedMotion();

  // Date scrubber: jump to month/year and adjust tile size for long galleries.
  const [dateMonth, setDateMonth] = useState<number>(new Date().getMonth());
  const [dateYear, setDateYear] = useState<number>(new Date().getFullYear());
  const [dateTileSize, setDateTileSize] = useState<number>(160);

  // "On this day": pictures from this date in earlier years, one gentle card at
  // the top of the grid, put away for the rest of the day when dismissed.
  const [onThisDayAway, setOnThisDayAway] = useState(() => {
    try {
      return window.localStorage.getItem(ON_THIS_DAY_KEY) === todayString();
    } catch {
      return false;
    }
  });
  const dismissOnThisDay = () => {
    try {
      window.localStorage.setItem(ON_THIS_DAY_KEY, todayString());
    } catch {
      // A private window: the card just comes back next visit.
    }
    setOnThisDayAway(true);
  };
  const onThisDayEntries = useMemo(() => {
    if (onThisDayAway) return [];
    const byBlob = new Map(items.map((item) => [item.blob, item]));
    return onThisDay(items.map((item) => ({ id: item.blob, takenAt: item.takenAt, addedAt: item.when })), secondsNow())
      .map((entry) => ({ yearsAgo: entry.yearsAgo, picture: { ...byBlob.get(entry.picture.id)!, id: entry.picture.id } }))
      .filter((entry): entry is { yearsAgo: number; picture: GalleryItem & { id: string } } => Boolean(entry.picture));
  }, [items, onThisDayAway]);

  const [gridRef, width] = useWidth<HTMLDivElement>();
  const targetHeight = dateTileSize === 116 ? 116 : dateTileSize === 160 ? 160 : 200;

  const refresh = () => {
    onChanged();
    void history.refetch();
  };

  /** Remove a picture that was added to the gallery: its entry, then its encrypted blob (and its edits). */
  const removeEntry = async (item: GalleryItem, quiet = false) => {
    if (!item.entryId) return;
    try {
      await api.deletePrivateGalleryEntry(token, item.entryId);
      await api.deletePrivateBlob(token, item.blob).catch(() => {});
      await deleteGalleryEdits(token, added, [item.blob]);
      setChosen(undefined);
      void entries.refetch();
    } catch (error) {
      if (quiet) throw error;
      toast.error(errorText(error, 'Could not remove the picture'));
    }
  };

  /** Take chat pictures out of the gallery (sealed); they stay in the chat. */
  const takeOut = async (list: GalleryItem[]) => {
    const blobs = list.filter(removable).map((item) => item.blob);
    if (!blobs.length) return false;
    try {
      await recordMembership(token, vault, 'remove', blobs);
      await refetchEntries();
      toast.success(blobs.length === 1 ? 'Removed from the gallery. It is still in the chat.' : `Removed ${blobs.length} from the gallery. They are still in the chat.`);
      return true;
    } catch (error) {
      toast.error(errorText(error, 'Could not remove it from the gallery'));
      return false;
    }
  };
  const putIn = async (blob: string) => {
    try {
      await recordMembership(token, vault, 'add', [blob]);
      await refetchEntries();
      toast.success('Added to the gallery');
    } catch (error) {
      toast.error(errorText(error, 'Could not add it to the gallery'));
    }
  };
  const [takingOut, setTakingOut] = useState(false);

  const chosenItems = shown.filter((item) => selectedSet.has(item.blob));
  const takeOutable = chosenItems.filter(removable);
  const deletable = chosenItems.filter((item) => item.own);
  const deleteSelected = async () => {
    setDeleting(true);
    let failed = 0;
    for (const item of deletable) {
      try {
        if (item.entryId) await removeEntry(item, true);
        else await deleteSent(item.messageId, itemBlobs(item));
      } catch {
        failed += 1;
      }
    }
    setDeleting(false);
    setConfirmDelete(false);
    stopSelecting();
    void history.refetch();
    if (failed) toast.error(`${failed} could not be deleted. Try again.`);
    else toast.success(`Deleted ${countLabel(deletable)}`);
  };

  /** Delete a message (a sent picture, or a comment); a picture's edits go with it. */
  const deleteSent = async (messageId: number, blobs?: string[]) => {
    await onDelete(messageId, blobs);
    if (blobs?.length) {
      await deleteGalleryEdits(token, added, blobs);
      void refetchEntries();
    }
  };

  // Editing a gallery picture: always from the original, saved as a new picture beside it.
  const editGate = usePhotoEditGate({ maxBytes: MAX_ATTACHMENT_BYTES, doneLabel: 'Save', asIsLabel: 'Use the original' });
  const [editBusy, setEditBusy] = useState('');
  const editPicture = async (item: GalleryItem) => {
    // Only pictures are edited: a clip and a voice note have nothing to re-render.
    if (item.video || item.audio || editBusy) return;
    setEditBusy(item.blob);
    let source: Blob;
    let recipe: EditRecipe | null;
    try {
      [source, recipe] = await Promise.all([originalPicture(token, vault, item.blob, item.mime), readEditRecipe(token, vault, item.edit)]);
    } catch (error) {
      toast.error(errorText(error, 'Could not open the original'));
      setEditBusy('');
      return;
    }
    setEditBusy('');
    const choice = await editGate.ask(source, recipe ?? undefined);
    if (!choice) return;
    setEditBusy(item.blob);
    try {
      if (choice.kind === 'as-is' || isIdentity(choice.result.recipe)) {
        // Nothing changed from the original: show the original.
        if (item.edit) await revertGalleryEdit(token, vault, item.blob, added);
      } else {
        const r = choice.result;
        // No toast: the viewer's "Edited. The original is kept." line says so, and a toast would cover its buttons.
        await saveGalleryEdit(token, vault, item.blob, { blob: r.blob, mime: r.mime, width: r.width, height: r.height, animated: r.animated, recipe: r.recipe }, added);
      }
      await refetchEntries();
    } catch (error) {
      toast.error(errorText(error, 'Could not save the edit'));
    } finally {
      setEditBusy('');
    }
  };
  const revertPicture = async (item: GalleryItem) => {
    if (!item.edit || editBusy) return;
    setEditBusy(item.blob);
    try {
      await revertGalleryEdit(token, vault, item.blob, added);
      await refetchEntries();
    } catch (error) {
      toast.error(errorText(error, 'Could not go back to the original'));
    } finally {
      setEditBusy('');
    }
  };

  /** The gallery's pictures as plain facts for the start sheet: never the image data itself. */
  const pictures = useMemo<GalleryPicture[]>(
    () =>
      items.map((item) => ({
        id: item.blob,
        blob: item.blob,
        mime: shownPicture(item).mime,
        name: item.name,
        caption: item.caption,
        takenAt: item.takenAt,
        addedAt: item.when,
        isVideo: Boolean(item.video),
        isAudio: Boolean(item.audio),
        own: item.own,
        actorName: item.actorName,
        favourited: Boolean(galleryStats[item.blob]?.favourited),
        viewCount: galleryStats[item.blob]?.total_views ?? 0,
      })),
    [items, galleryStats],
  );
  // Named albums arrive with the album work; until then the sheet offers no album source.
  const albums: GalleryAlbum[] = [];

  const openSheet = (from?: GalleryItem, hint?: SlideshowSource) => {
    if (!items.length) return;
    setSheetFrom(from ?? null);
    setSheetHint(hint ?? null);
    setSheetOpen(true);
  };

  const rememberedChoices = useMemo(() => loadChoices(SLIDESHOW_CHOICES_KEY), []);
  const sheetInitial = useMemo<SlideshowStartOptions>(() => {
    const base = rememberedChoices ?? defaultChoices();
    // Opened from the selection bar means "these pictures", so that source wins the first tap.
    return sheetHint ? { ...base, source: sheetHint } : base;
  }, [rememberedChoices, sheetHint]);

  const startShow = (options: SlideshowStartOptions) => {
    saveChoices(SLIDESHOW_CHOICES_KEY, options);
    const album = albums.find((entry) => entry.id === options.albumId);
    const chosen = picturesForSource(pictures, options.source, { selectedIds: selected, album, dateRange: options.dateRange });
    const byBlob = new Map(items.map((item) => [item.blob, item]));
    const list = chosen.map((picture) => byBlob.get(picture.id)).filter((item): item is GalleryItem => Boolean(item));
    setSheetOpen(false);
    if (!list.length) return;
    const anchorBlob = options.order === 'from-current' && sheetFrom && list.some((item) => item.blob === sheetFrom.blob) ? sheetFrom.blob : undefined;
    setSlideshow({ items: list, order: options.order, anchorBlob, settings: options.settings });
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // The slideshow or viewer closed on this same press; the selection under it stays.
      if (event.defaultPrevented) return;
      if (event.key !== 'Escape' || chosen || importing || slideshow || sheetOpen || editGate.open) return;
      if (confirmDelete) setConfirmDelete(false);
      else if (selecting) stopSelecting();
      else onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [chosen, importing, slideshow, sheetOpen, confirmDelete, selecting, onClose, editGate.open]);

  const filters: Array<{ value: GalleryFilter; label: string; count: number }> = [
    { value: 'all', label: 'All', count: items.length },
    ...(videoCount > 0 && videoCount < items.length ? [{ value: 'photos' as GalleryFilter, label: 'Photos', count: photoCount }] : []),
    ...(videoCount > 0 && videoCount < items.length ? [{ value: 'videos' as GalleryFilter, label: 'Videos', count: videoCount }] : []),
    // Only offered when there is one, so a chat of pictures is not cluttered with an empty tab.
    ...(audioCount && videoCount > 0 && videoCount < items.length ? [{ value: 'audio' as GalleryFilter, label: 'Audio', count: audioCount }] : []),
    ...(favouriteCount > 0 ? [{ value: 'favourites' as GalleryFilter, label: 'Favourites', count: favouriteCount }] : []),
  ];

  return (
    <div className="fixed inset-0 z-[85] flex flex-col bg-slate-950" role="dialog" aria-modal="true" aria-label="Gallery" data-testid="private-gallery">
      <div className="flex shrink-0 items-center gap-1.5 border-b border-white/5 bg-slate-950/90 px-2 pb-2 pt-[max(0.5rem,var(--safe-top))] backdrop-blur">
        {selecting ? (
          <>
            <button type="button" onClick={stopSelecting} aria-label="Stop selecting" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10">
              <X size={20} />
            </button>
            <h2 className="min-w-0 flex-1 truncate text-base font-bold text-white" data-testid="private-gallery-selected-count" aria-live="polite">
              {selected.length ? `${selected.length} selected` : 'Select pictures'}
            </h2>
            <button
              type="button"
              onClick={() => setSelected(selected.length === shown.length ? [] : shown.map((item) => item.blob))}
              className="flex min-h-11 shrink-0 items-center rounded-xl px-2.5 text-xs font-semibold text-rose-100 hover:bg-white/10"
            >
              {selected.length === shown.length ? 'Select none' : 'Select all'}
            </button>
          </>
        ) : (
          <>
            <button type="button" onClick={onClose} aria-label="Close gallery" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10">
              <X size={20} />
            </button>
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-base font-bold text-white">Gallery</h2>
              <p className="truncate text-xs text-slate-400" data-testid="private-gallery-count">
                {countLabel(items)}
              </p>
            </div>
            {items.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() => openSheet(undefined, 'current-filter')}
                  aria-label="Play a slideshow"
                  title="Slideshow"
                  data-testid="private-gallery-slideshow"
                  className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-rose-100 hover:bg-white/10"
                >
                  <Play size={16} className="fill-current" aria-hidden />
                  <span className="hidden sm:inline">Slideshow</span>
                </button>
                <button
                  type="button"
                  onClick={() => setSelecting(true)}
                  aria-label="Select pictures"
                  title="Select"
                  data-testid="private-gallery-select"
                  className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-rose-100 hover:bg-white/10"
                >
                  <CheckSquare size={16} aria-hidden />
                  <span className="hidden sm:inline">Select</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setImporting(true)}
              data-testid="private-gallery-add"
              aria-label="Add pictures"
              className="flex min-h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-rose-100 hover:bg-white/10"
            >
              <ImagePlus size={16} aria-hidden /> <span className="hidden min-[400px]:inline">Add pictures</span>
            </button>
          </>
        )}
      </div>
      {items.length > 0 && (
        <div className="flex shrink-0 gap-1.5 overflow-x-auto px-2 py-2 sm:px-4" role="radiogroup" aria-label="Show">
          {filters.map((f) => (
            <button
              key={f.value}
              type="button"
              role="radio"
              aria-checked={effectiveFilter === f.value}
              onClick={() => setFilter(f.value)}
              data-testid={`private-gallery-filter-${f.value}`}
              className={`flex min-h-11 shrink-0 items-center gap-1.5 rounded-full px-4 text-sm font-semibold transition sm:min-h-9 ${
                effectiveFilter === f.value ? 'bg-rose-600 text-white shadow-lg shadow-rose-900/30' : 'bg-white/5 text-slate-300 hover:bg-white/10'
              }`}
            >
              {f.value === 'favourites' && <Heart size={13} className={effectiveFilter === f.value ? 'fill-white' : 'text-rose-300'} aria-hidden />}
              {f.label}
              <span className={`text-xs tabular-nums ${effectiveFilter === f.value ? 'text-rose-100' : 'text-slate-500'}`}>{f.count}</span>
            </button>
          ))}
          <button
            type="button"
            aria-pressed={sort === 'most_viewed'}
            onClick={() => setSort((cur) => (cur === 'most_viewed' ? 'recent' : 'most_viewed'))}
            data-testid="private-gallery-sort-most-viewed"
            className={`ml-auto flex min-h-11 shrink-0 items-center gap-1.5 rounded-full px-3.5 text-sm font-semibold transition sm:min-h-9 ${
              sort === 'most_viewed' ? 'bg-amber-500/25 text-amber-100 ring-1 ring-amber-400/40' : 'bg-white/5 text-slate-300 hover:bg-white/10'
            }`}
          >
            <Flame size={14} aria-hidden />
            Most viewed
          </button>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-[max(1rem,var(--safe-bottom))] pt-0 sm:px-4">
        {entries.isError && (
          <p className="mb-2 rounded-xl border border-amber-400/20 bg-amber-500/10 p-3 text-sm text-amber-100" role="alert">
            {errorText(entries.error, 'Could not load the pictures added to the gallery.')}
          </p>
        )}
        {history.isError && (
          <p className="mb-2 rounded-xl border border-amber-400/20 bg-amber-500/10 p-3 text-sm text-amber-100" role="alert">
            {errorText(history.error, 'Could not load older pictures; showing the newest.')}
          </p>
        )}
        {!items.length && decrypting && (
          <p className="flex items-center justify-center gap-2 py-12 text-sm text-slate-400">
            <Loader2 size={14} className="animate-spin" /> Decrypting...
          </p>
        )}
        {!items.length && !decrypting && (
          <p className="flex flex-col items-center gap-2 py-12 text-center text-sm text-slate-400">
            <Images size={28} aria-hidden />
            <span className="font-semibold text-slate-200" data-testid="private-gallery-empty">Nothing in the gallery yet.</span>
            <span className="max-w-sm">
              Add pictures from the chat with Add to gallery (or answer one with &ldquo;save to gallery&rdquo;), or add pictures here without sending them.
            </span>
          </p>
        )}
        <div ref={gridRef}>
          {onThisDayEntries.length > 0 && (
            <div className="mb-5">
              <OnThisDayCard
                entries={onThisDayEntries}
                thumb={(item) => <OnThisDayThumb token={token} vault={vault} item={item} />}
                onOpen={(item) => setChosen(item.blob)}
                onDismiss={dismissOnThisDay}
              />
            </div>
          )}
          <DateScrubber
            month={dateMonth}
            year={dateYear}
            onMonthChange={(month, year) => { setDateMonth(month); setDateYear(year); }}
            onTileSizeChange={setDateTileSize}
          />
          {days.map((day) => {
            const rows = justifyRows(day.items.map(aspectOf), width, targetHeight, GAP);
            const allChosen = day.items.every((item) => selectedSet.has(item.blob));
            return (
              <section key={day.key} className="mb-5" aria-label={day.label}>
                <div className="sticky top-0 z-[1] -mx-2 mb-1.5 flex items-center gap-2 bg-slate-950/85 px-3 py-1.5 backdrop-blur sm:-mx-4 sm:px-5">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-300">{day.label}</h3>
                  <span className="text-[11px] text-slate-500">{countLabel(day.items)}</span>
                  {selecting && (
                    <button
                      type="button"
                      onClick={() =>
                        setSelected((current) =>
                          allChosen
                            ? current.filter((blob) => !day.items.some((item) => item.blob === blob))
                            : [...new Set([...current, ...day.items.map((item) => item.blob)])],
                        )
                      }
                      className="ml-auto min-h-11 px-1 text-xs font-semibold text-rose-200 sm:min-h-8"
                    >
                      {allChosen ? 'Unselect day' : 'Select day'}
                    </button>
                  )}
                </div>
                <div className="flex flex-col" style={{ gap: GAP }}>
                  {rows.map((row) => {
                    // A full row stretches its tiles over any rounding; the last, short row keeps their shapes.
                    const used = row.indexes.reduce((sum, i) => sum + aspectOf(day.items[i]) * row.height, 0) + GAP * (row.indexes.length - 1);
                    const fill = used >= width - 2;
                    return (
                      <div key={row.indexes[0]} className="flex" style={{ gap: GAP, height: row.height }}>
                        {row.indexes.map((i) => {
                          const item = day.items[i];
                          return (
                            <Tile
                              key={item.blob}
                              token={token}
                              vault={vault}
                              item={item}
                              width={aspectOf(item) * row.height}
                              fill={fill}
                              selecting={selecting}
                              selected={selectedSet.has(item.blob)}
                              favourited={Boolean(galleryStats[item.blob]?.favourited)}
                              onAspect={learnAspect}
                              onOpen={() => (selecting ? toggleSelected(item.blob) : setChosen(item.blob))}
                              onHold={() => {
                                setSelecting(true);
                                setSelected((current) => (current.includes(item.blob) ? current : [...current, item.blob]));
                              }}
                            />
                        );
                      })}
                    </div>
                    );
                  })}
                </div>
              </section>
            );
          })}
        </div>
      </div>
      {selecting && selected.length > 0 && (
        <div
          className="flex shrink-0 items-center justify-center gap-2 border-t border-white/10 bg-slate-900/95 px-3 pb-[max(0.75rem,var(--safe-bottom))] pt-3 backdrop-blur"
          data-testid="private-gallery-selection-bar"
        >
          <button
            type="button"
            onClick={() => openSheet(undefined, 'selected')}
            data-testid="private-gallery-selection-slideshow"
            className="flex min-h-11 items-center gap-1.5 rounded-2xl bg-rose-600 px-4 text-sm font-semibold text-white shadow-lg shadow-rose-900/30 hover:bg-rose-500"
          >
            <Play size={15} className="fill-white" aria-hidden /> Slideshow
          </button>
          {takeOutable.length > 0 && (
            <button
              type="button"
              disabled={takingOut}
              onClick={() => {
                setTakingOut(true);
                void takeOut(takeOutable).then((ok) => {
                  setTakingOut(false);
                  if (ok) stopSelecting();
                });
              }}
              data-testid="private-gallery-selection-remove"
              className="flex min-h-11 items-center gap-1.5 rounded-2xl bg-white/10 px-4 text-sm font-semibold text-rose-100 hover:bg-white/15 disabled:opacity-60"
            >
              {takingOut ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <ImageMinus size={15} aria-hidden />} Remove from gallery
            </button>
          )}
          {deletable.length > 0 && (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              data-testid="private-gallery-selection-delete"
              className="flex min-h-11 items-center gap-1.5 rounded-2xl bg-white/10 px-4 text-sm font-semibold text-rose-100 hover:bg-white/15"
            >
              <Trash2 size={15} aria-hidden /> Delete
            </button>
          )}
        </div>
      )}
      {confirmDelete && (
        <div className="fixed inset-0 z-[92] flex items-end justify-center bg-black/60 p-3 sm:items-center" role="alertdialog" aria-modal="true" aria-label="Delete pictures" data-testid="private-gallery-delete-confirm">
          <div className="w-full max-w-sm rounded-3xl border border-white/10 bg-slate-900 p-5 shadow-2xl">
            <p className="text-base font-bold text-white">Delete {countLabel(deletable)} for both of you?</p>
            <p className="mt-1 text-sm text-slate-400">
              {deletable.length < chosenItems.length
                ? `Only the ones you sent or added can be deleted; the other ${chosenItems.length - deletable.length} stay.`
                : 'They are removed from the chat and the gallery on both phones.'}
            </p>
            <div className="mt-4 flex gap-2">
              <button type="button" onClick={() => setConfirmDelete(false)} disabled={deleting} className="min-h-11 flex-1 rounded-2xl bg-white/10 font-semibold text-slate-100 hover:bg-white/15">
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void deleteSelected()}
                disabled={deleting}
                data-testid="private-gallery-delete-confirm-yes"
                className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-2xl bg-rose-600 font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                {deleting && <Loader2 size={15} className="animate-spin" aria-hidden />} Delete
              </button>
            </div>
          </div>
        </div>
      )}
      {viewing && (
        <PrivateGalleryViewer
          token={token}
          vault={vault}
          items={viewList}
          index={viewIndex}
          onIndex={(index) => setChosen(viewList[index]?.blob)}
          onClose={() => setChosen(undefined)}
          onChanged={refresh}
          editing={editBusy}
          editorOpen={editGate.open}
          stats={viewing ? galleryStats[viewing.blob] : undefined}
          myUser={myGalleryUser}
          onViewed={belovedAllowed ? (id) => void recordView(id) : undefined}
          onToggleFavourite={belovedAllowed ? (id, next) => void toggleFavourite(id, next) : undefined}
          onEdit={(item) => void editPicture(item)}
          onRevert={(item) => void revertPicture(item)}
          onDelete={async (messageId, blobs) => {
            await deleteSent(messageId, blobs);
            if (blobs?.length) setChosen(undefined);
            void history.refetch();
          }}
          onRemoveEntry={(item) => void removeEntry(item)}
          onRemoveFromGallery={(item) => {
            void takeOut([item]).then((ok) => {
              if (ok) setChosen(undefined);
            });
          }}
          onSlideshow={(item) => {
            setChosen(undefined);
            openSheet(item);
          }}
        />
      )}
      {sheetOpen && (
        <SlideshowStartSheet
          pictures={pictures}
          initial={sheetInitial}
          selectedIds={selected}
          albums={albums}
          currentFilterCount={shown.length}
          fromPicture={sheetFrom ? { id: sheetFrom.blob, label: sheetFrom.caption || sheetFrom.name || 'Picture' } : null}
          reducedMotion={reducedMotion}
          onStart={startShow}
          onClose={() => setSheetOpen(false)}
        />
      )}
      {slideshow && (
        <PrivateSlideshow
          token={token}
          vault={vault}
          items={slideshow.items}
          order={slideshow.order}
          anchorBlob={slideshow.anchorBlob}
          settings={slideshow.settings}
          onSettingsChange={(settings) => setSlideshow((current) => (current ? { ...current, settings } : current))}
          onOrderChange={(order) => setSlideshow((current) => (current ? { ...current, order } : current))}
          stats={galleryStats}
          onClose={(last) => {
            setSlideshow(null);
            // Back on the grid where the show stopped: the picture last on screen, in view and focused,
            // once the slideshow (and its full screen) is gone, or leaving it would take the focus back.
            if (last) window.requestAnimationFrame(() => landOnTile(last.blob));
          }}
        />
      )}
      {importing && (
        <PrivateGalleryImport
          token={token}
          vault={vault}
          known={knownFrom(items)}
          onClose={() => setImporting(false)}
          onAdded={() => void entries.refetch()}
        />
      )}
      {editGate.element}
      {chosen && !viewing && !decrypting && (
        <div className="fixed inset-x-0 bottom-0 z-[90] p-3 pb-[max(0.75rem,var(--safe-bottom))]">
          <p className="rounded-xl border border-white/10 bg-slate-900 p-3 text-center text-sm text-slate-300" role="status" data-testid="private-gallery-not-here">
            {everything.some((item) => item.blob === chosen) ? (
              <>
                That {everything.find((item) => item.blob === chosen)?.video ? 'video' : 'photo'} is in the chat but not in the gallery.
                <button
                  type="button"
                  onClick={() => void putIn(chosen)}
                  data-testid="private-gallery-not-here-add"
                  className="ml-2 min-h-11 font-semibold text-rose-200 underline"
                >
                  Add to gallery
                </button>
              </>
            ) : (
              'That photo is no longer in the chat.'
            )}
            <button type="button" onClick={() => setChosen(undefined)} className="ml-2 min-h-11 font-semibold text-rose-200 underline">
              Show all
            </button>
          </p>
        </div>
      )}
    </div>
  );
}

const GAP = 4;
const HOLD_MS = 450;

/** The width of an element, kept up to date as the window or the phone turns. */
/** One decrypted memory for the On this day card (a poster frame for a clip). */
function OnThisDayThumb({ token, vault, item }: { token: string; vault: PrivateVault; item: GalleryItem }) {
  const shown = shownPicture(item);
  const { url } = usePrivatePicture(token, shown.blob, shown.mime, vault);
  if (!url) return null;
  return <img src={url} alt="" aria-hidden {...noSave} className="h-full w-full object-cover" />;
}

/** Bring a picture's tile into view and focus it (after the slideshow closes on it). */
function landOnTile(blob: string): void {
  const tile = [...document.querySelectorAll<HTMLElement>('[data-testid="private-gallery-tile"]')].find((el) => el.dataset.blob === blob);
  if (!tile) return;
  tile.scrollIntoView?.({ block: 'center' });
  tile.focus({ preventScroll: true });
}

function useWidth<T extends HTMLElement>(): [(node: T | null) => void, number] {
  const [node, setNode] = useState<T | null>(null);
  const [width, setWidth] = useState(() => (typeof window === 'undefined' ? 360 : Math.min(window.innerWidth, 1200) - 16));
  useEffect(() => {
    if (!node) return undefined;
    const measure = () => setWidth(Math.max(120, Math.floor(node.getBoundingClientRect().width)));
    measure();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
      return () => window.removeEventListener('resize', measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [node]);
  return [setNode, width];
}

/** A soft colour per picture for its placeholder, so a page of loading tiles is not a grey wall. */
function placeholderTint(blob: string): string {
  let hash = 0;
  for (let i = 0; i < blob.length; i += 1) hash = (hash * 33 + blob.charCodeAt(i)) >>> 0;
  return `hsl(${hash % 360} 35% 22%)`;
}

function Tile({
  token,
  vault,
  item,
  width,
  fill,
  selecting,
  selected,
  favourited = false,
  onAspect,
  onOpen,
  onHold,
}: {
  token: string;
  vault: PrivateVault;
  item: GalleryItem;
  width: number;
  fill: boolean;
  selecting: boolean;
  selected: boolean;
  favourited?: boolean;
  onAspect: (blob: string, aspect: number) => void;
  onOpen: () => void;
  onHold: () => void;
}) {
  // A gallery can hold years of pictures: only the ones near the screen are fetched and decrypted.
  const [ref, near] = useNearScreen<HTMLButtonElement>();
  const shown = shownPicture(item);
  // A voice note has no picture to decode: its tile is drawn, and nothing is fetched until it is played.
  const { url, failed } = usePrivatePicture(token, shown.blob, shown.mime, vault, near && !item.audio);
  const [loadedUrl, setLoadedUrl] = useState('');
  const loaded = Boolean(url) && loadedUrl === url;
  const when = item.entryId ? `taken ${stampLabel(item.when)}` : stampLabel(item.at);
  const holdTimer = useRef<number | undefined>(undefined);
  const held = useRef(false);
  useEffect(() => () => window.clearTimeout(holdTimer.current), []);
  return (
    <button
      ref={ref}
      type="button"
      onClick={() => {
        if (held.current) {
          held.current = false;
          return;
        }
        onOpen();
      }}
      onPointerDown={() => {
        held.current = false;
        window.clearTimeout(holdTimer.current);
        holdTimer.current = window.setTimeout(() => {
          held.current = true;
          onHold();
        }, HOLD_MS);
      }}
      onPointerUp={() => window.clearTimeout(holdTimer.current)}
      onPointerLeave={() => window.clearTimeout(holdTimer.current)}
      onPointerCancel={() => window.clearTimeout(holdTimer.current)}
      onContextMenu={(event) => event.preventDefault()}
      aria-label={`${item.video ? 'Video' : item.audio ? 'Voice note' : 'Photo'} from ${item.actorName || 'the chat'}, ${when}${item.edit ? ', edited' : ''}${item.video?.duration ? `, ${formatDuration(item.video.duration)}` : ''}${item.audio?.duration ? `, ${formatDuration(item.audio.duration)}` : ''}${item.comments.length ? `, ${item.comments.length} comments` : ''}`}
      aria-pressed={selecting ? selected : undefined}
      style={{ flex: `${fill ? 1 : 0} 1 ${width}px`, backgroundColor: placeholderTint(item.blob) }}
      className={`group relative block h-full min-w-0 overflow-hidden rounded-md transition-transform duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300 ${
        selected ? 'scale-[0.92] rounded-xl ring-2 ring-rose-400' : ''
      }`}
      data-testid="private-gallery-tile"
      data-blob={item.blob}
      data-edited={item.edit ? 'true' : undefined}
    >
      {!loaded && !failed && !item.audio && (
        <span
          className="absolute inset-0 motion-safe:animate-[pg-shimmer_1.6s_linear_infinite]"
          style={{ backgroundImage: 'linear-gradient(110deg, transparent 30%, rgba(255,255,255,0.08) 50%, transparent 70%)', backgroundSize: '200% 100%' }}
          aria-hidden
        />
      )}
      {item.audio ? (
        <span className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/20 p-2 text-white" data-testid="private-gallery-audio-tile">
          <span className="flex h-9 w-9 items-center justify-center rounded-full bg-black/40 ring-1 ring-white/30" aria-hidden>
            <Mic size={15} />
          </span>
          {/* A flat line of bars: a waveform would claim to be this recording's, which was never decoded. */}
          <span className="flex h-3 items-end gap-[2px]" aria-hidden>
            {[3, 6, 4, 8, 5, 9, 4, 7, 3, 6].map((height, index) => (
              <span key={index} className="w-[2px] rounded-full bg-white/60" style={{ height: `${height}px` }} />
            ))}
          </span>
          {(item.audio.duration ?? 0) > 0 && (
            <span className="text-[10px] font-semibold tabular-nums drop-shadow" data-testid="private-gallery-audio-duration">
              {formatDuration(item.audio.duration ?? 0)}
            </span>
          )}
        </span>
      ) : url ? (
        <img
          src={url}
          alt=""
          {...noSave}
          onLoad={(event) => {
            const img = event.currentTarget;
            if (img.naturalWidth > 0 && img.naturalHeight > 0) onAspect(item.blob, img.naturalWidth / img.naturalHeight);
            setLoadedUrl(url);
          }}
          className={`pointer-events-none h-full w-full select-none object-cover transition duration-500 ease-out [-webkit-touch-callout:none] group-hover:scale-[1.03] ${
            loaded ? 'scale-100 opacity-100 blur-0' : 'scale-105 opacity-0 blur-md'
          }`}
        />
      ) : failed ? (
        <span className="flex h-full items-center justify-center p-1 text-center text-[11px] text-slate-400">Could not open</span>
      ) : null}
      <span className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-black/50 to-transparent opacity-80" aria-hidden />
      <span className="absolute bottom-1 left-1.5 text-[10px] font-medium text-white drop-shadow">{timeLabel(item.when)}</span>
      {item.video && (
        <>
          <span className="pointer-events-none absolute inset-0 flex items-center justify-center" aria-hidden>
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-black/45 text-white ring-1 ring-white/30 backdrop-blur-sm">
              <Play size={16} className="ml-0.5 fill-white" />
            </span>
          </span>
          {item.video.duration > 0 && (
            <span className="absolute bottom-1 right-1.5 text-[10px] font-medium tabular-nums text-white drop-shadow" data-testid="private-gallery-video-duration">
              {formatDuration(item.video.duration)}
            </span>
          )}
        </>
      )}
      {favourited && !selecting && (
        <span
          className="pointer-events-none absolute left-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-black/50 text-rose-400 backdrop-blur-sm"
          aria-label="Favourited"
          data-testid="private-gallery-tile-favourite"
        >
          <Heart size={11} className="fill-rose-400" aria-hidden />
        </span>
      )}
      {item.comments.length > 0 && !selecting && (
        <span className="absolute right-1 top-1 flex items-center gap-0.5 rounded-full bg-black/55 px-1.5 py-0.5 text-[10px] font-medium text-white backdrop-blur-sm">
          <MessageSquare size={10} aria-hidden /> {item.comments.length}
        </span>
      )}
      {selecting && (
        <span
          className={`absolute left-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full border-2 shadow ${
            selected ? 'border-rose-400 bg-rose-500 text-white' : 'border-white/80 bg-black/30'
          }`}
          aria-hidden
        >
          {selected && <Check size={14} strokeWidth={3} />}
        </span>
      )}
    </button>
  );
}
