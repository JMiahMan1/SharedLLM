// The sheet a slideshow starts from: which pictures, in what order, how long
// each stays up, how they move, what is shown over them, whether they repeat,
// and when the show ends itself. It takes plain pictures and callbacks, so any
// gallery can open it with its own adapter; it never decrypts or stores a
// picture. The choices it reports are remembered by whoever opened it.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Play, X } from 'lucide-react';
import {
  estimateShowSeconds,
  formatShowLength,
  picturesForSource,
  sourceCounts,
} from './slideshowModel';
import {
  DEFAULT_SLIDESHOW_SETTINGS,
  SLIDESHOW_ORDERS,
  SLIDESHOW_SOURCES,
  SLIDESHOW_TRANSITIONS,
  SLEEP_TIMER_OPTIONS,
  type GalleryAlbum,
  type GalleryPicture,
  type SlideshowOrder,
  type SlideshowSettings,
  type SlideshowSource,
  type SlideshowStartOptions,
} from './types';

const chip = (selected: boolean) =>
  `min-h-11 rounded-xl px-3 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;

function Section({ label, children, testId }: { label: string; children: React.ReactNode; testId?: string }) {
  return (
    <section className="mt-5" data-testid={testId}>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-white/60">{label}</h3>
      {children}
    </section>
  );
}

function dayString(seconds: number): string {
  const date = new Date(seconds * 1000);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

/**
 * The start sheet. `initial` are the choices this device remembers (or
 * defaults); pressing Play hands the choices back through `onStart`, and the
 * caller remembers them for next time. An empty source is not offered, so the
 * sheet never invites a show of nothing.
 */
export default function SlideshowStartSheet({
  pictures,
  initial,
  selectedIds = [],
  albums = [],
  currentFilterCount,
  fromPicture = null,
  reducedMotion = false,
  onStart,
  onClose,
}: {
  /** Every picture the gallery holds, as plain facts (no image data). */
  pictures: GalleryPicture[];
  /** The choices to open with: what this device remembered, or defaults. */
  initial: SlideshowStartOptions;
  /** The pictures picked in the gallery, for the Selected source. */
  selectedIds?: string[];
  /** The albums, for the One album source; the source is hidden when there are none. */
  albums?: GalleryAlbum[];
  /** How many pictures the gallery's current filter shows, for the Current filter source. */
  currentFilterCount?: number;
  /** The picture the show was started from, for the From this picture order. */
  fromPicture?: { id: string; label: string } | null;
  /** True when the device asks for less motion: the show then always fades. */
  reducedMotion?: boolean;
  onStart: (options: SlideshowStartOptions) => void;
  onClose: () => void;
}) {
  const counts = useMemo(
    () => sourceCounts(pictures, { selectedIds, albums, currentFilterCount }),
    [pictures, selectedIds, albums, currentFilterCount],
  );
  const offered = useMemo(
    () =>
      SLIDESHOW_SOURCES.filter((source) => {
        if (source.value === 'album') return albums.length > 0;
        if (source.value === 'selected') return counts.selected > 0;
        return counts[source.value] > 0;
      }),
    [albums.length, counts],
  );
  const offeredValues = useMemo(() => new Set(offered.map((source) => source.value)), [offered]);
  const orders = useMemo(
    () => SLIDESHOW_ORDERS.filter((order) => order.value !== 'from-current' || Boolean(fromPicture)),
    [fromPicture],
  );

  const [source, setSource] = useState<SlideshowSource>(offeredValues.has(initial.source) ? initial.source : 'all');
  const [order, setOrder] = useState<SlideshowOrder>(
    orders.some((entry) => entry.value === initial.order) ? initial.order : 'newest',
  );
  const [albumId, setAlbumId] = useState<string | undefined>(initial.albumId ?? albums[0]?.id);
  const [range, setRange] = useState<{ from: string; to: string }>(() => {
    if (initial.dateRange) return { from: dayString(initial.dateRange.from), to: dayString(initial.dateRange.to) };
    const times = pictures.map((picture) => picture.takenAt ?? picture.addedAt);
    if (!times.length) return { from: dayString(Math.floor(Date.now() / 1000)), to: dayString(Math.floor(Date.now() / 1000)) };
    return { from: dayString(Math.min(...times)), to: dayString(Math.max(...times)) };
  });
  const [settings, setSettings] = useState<SlideshowSettings>({ ...DEFAULT_SLIDESHOW_SETTINGS, ...initial.settings });
  const playRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    playRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const album = albums.find((entry) => entry.id === albumId);
  const dateRange = useMemo(
    () =>
      source === 'date-range'
        ? { from: Math.floor(Date.parse(`${range.from}T00:00:00`) / 1000), to: Math.floor(Date.parse(`${range.to}T23:59:59`) / 1000) }
        : undefined,
    [source, range.from, range.to],
  );
  const chosen = useMemo(
    () => picturesForSource(pictures, source, { selectedIds, album, dateRange }),
    [pictures, source, selectedIds, album, dateRange],
  );
  const length = formatShowLength(estimateShowSeconds(chosen, settings));

  const patch = (next: Partial<SlideshowSettings>) => setSettings((current) => ({ ...current, ...next }));
  const play = () => {
    if (!chosen.length) return;
    onStart({
      source,
      order,
      ...(source === 'album' && album ? { albumId: album.id } : {}),
      ...(dateRange ? { dateRange } : {}),
      settings,
    });
  };

  return (
    <div className="fixed inset-0 z-[96] flex items-end justify-center bg-black/60 sm:items-center sm:p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="gallery-start-title"
        data-testid="gallery-start-sheet"
        className="flex max-h-[92dvh] w-full max-w-md flex-col rounded-t-3xl border border-white/10 bg-slate-950 text-white shadow-2xl sm:rounded-3xl"
      >
        <div className="flex shrink-0 items-center justify-between px-4 pb-2 pt-3">
          <h2 id="gallery-start-title" className="text-base font-bold">
            Slideshow
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            data-testid="gallery-start-close"
            className="flex h-11 w-11 items-center justify-center rounded-full text-slate-300 hover:bg-white/10"
          >
            <X size={20} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
          <Section label="Which pictures" testId="gallery-start-sources">
            <div className="grid grid-cols-2 gap-1.5">
              {offered.map((entry) => (
                <button
                  key={entry.value}
                  type="button"
                  aria-pressed={source === entry.value}
                  onClick={() => setSource(entry.value)}
                  data-testid={`gallery-start-source-${entry.value}`}
                  className={chip(source === entry.value)}
                >
                  {entry.label}
                  <span className={`ml-1.5 text-xs tabular-nums ${source === entry.value ? 'text-rose-100' : 'text-white/50'}`}>{counts[entry.value]}</span>
                </button>
              ))}
            </div>
            {source === 'date-range' && (
              <div className="mt-2 flex items-center gap-2">
                <label className="flex min-h-11 flex-1 items-center gap-2 rounded-xl bg-white/10 px-3 text-sm">
                  <span className="text-white/60">From</span>
                  <input
                    type="date"
                    value={range.from}
                    max={range.to}
                    onChange={(event) => setRange((current) => ({ ...current, from: event.target.value }))}
                    data-testid="gallery-start-range-from"
                    className="min-w-0 flex-1 bg-transparent text-white [color-scheme:dark]"
                  />
                </label>
                <label className="flex min-h-11 flex-1 items-center gap-2 rounded-xl bg-white/10 px-3 text-sm">
                  <span className="text-white/60">To</span>
                  <input
                    type="date"
                    value={range.to}
                    min={range.from}
                    onChange={(event) => setRange((current) => ({ ...current, to: event.target.value }))}
                    data-testid="gallery-start-range-to"
                    className="min-w-0 flex-1 bg-transparent text-white [color-scheme:dark]"
                  />
                </label>
              </div>
            )}
            {source === 'album' && albums.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {albums.map((entry) => (
                  <button
                    key={entry.id}
                    type="button"
                    aria-pressed={albumId === entry.id}
                    onClick={() => setAlbumId(entry.id)}
                    data-testid={`gallery-start-album-${entry.id}`}
                    className={chip(albumId === entry.id)}
                  >
                    {entry.name}
                  </button>
                ))}
              </div>
            )}
          </Section>

          <Section label="Order" testId="gallery-start-orders">
            <div className="grid grid-cols-2 gap-1.5">
              {orders.map((entry) => (
                <button
                  key={entry.value}
                  type="button"
                  aria-pressed={order === entry.value}
                  onClick={() => setOrder(entry.value)}
                  data-testid={`gallery-start-order-${entry.value}`}
                  className={chip(order === entry.value)}
                >
                  {entry.label}
                </button>
              ))}
            </div>
          </Section>

          <Section label="Each photo for" testId="gallery-start-time">
            <div className="flex items-center gap-3">
              <input
                type="range"
                min={2}
                max={30}
                step={1}
                value={settings.interval}
                onChange={(event) => patch({ interval: Number(event.target.value) })}
                aria-label="Seconds each photo stays up"
                data-testid="gallery-start-interval"
                className="h-11 flex-1 accent-rose-500"
              />
              <span className="w-20 text-right text-sm font-semibold tabular-nums" data-testid="gallery-start-interval-label">
                {settings.interval} seconds
              </span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-1.5">
              <button
                type="button"
                aria-pressed={settings.videoMaxSeconds === 0}
                onClick={() => patch({ videoMaxSeconds: 0 })}
                data-testid="gallery-start-video-to-end"
                className={chip(settings.videoMaxSeconds === 0)}
              >
                Videos to the end
              </button>
              <button
                type="button"
                aria-pressed={settings.videoMaxSeconds > 0}
                onClick={() => patch({ videoMaxSeconds: settings.videoMaxSeconds > 0 ? settings.videoMaxSeconds : 15 })}
                data-testid="gallery-start-video-after"
                className={chip(settings.videoMaxSeconds > 0)}
              >
                Videos stop after
              </button>
            </div>
            {settings.videoMaxSeconds > 0 && (
              <div className="mt-2 flex items-center gap-3">
                <input
                  type="range"
                  min={5}
                  max={120}
                  step={5}
                  value={settings.videoMaxSeconds}
                  onChange={(event) => patch({ videoMaxSeconds: Number(event.target.value) })}
                  aria-label="Seconds a video plays before the show moves on"
                  data-testid="gallery-start-video-seconds"
                  className="h-11 flex-1 accent-rose-500"
                />
                <span className="w-20 text-right text-sm font-semibold tabular-nums" data-testid="gallery-start-video-seconds-label">
                  {settings.videoMaxSeconds} seconds
                </span>
              </div>
            )}
          </Section>

          <Section label="Transition" testId="gallery-start-transitions">
            <div className="grid grid-cols-2 gap-1.5">
              {SLIDESHOW_TRANSITIONS.map((entry) => (
                <button
                  key={entry.value}
                  type="button"
                  aria-pressed={settings.transition === entry.value}
                  disabled={reducedMotion && entry.value !== 'fade'}
                  onClick={() => patch({ transition: entry.value })}
                  data-testid={`gallery-start-transition-${entry.value}`}
                  className={`${chip(settings.transition === entry.value)} disabled:cursor-not-allowed disabled:opacity-40 ${entry.value === 'surprise' ? 'col-span-2' : ''}`}
                >
                  {entry.label}
                </button>
              ))}
            </div>
            {reducedMotion && <p className="mt-2 text-xs text-white/60">Your phone asks for less motion, so pictures fade.</p>}
          </Section>

          <Section label="Show over each picture" testId="gallery-start-show">
            <div className="grid grid-cols-3 gap-1.5">
              <button
                type="button"
                aria-pressed={settings.showDate}
                onClick={() => patch({ showDate: !settings.showDate })}
                data-testid="gallery-start-show-date"
                className={chip(settings.showDate)}
              >
                Date
              </button>
              <button
                type="button"
                aria-pressed={settings.showComments}
                onClick={() => patch({ showComments: !settings.showComments })}
                data-testid="gallery-start-show-comments"
                className={chip(settings.showComments)}
              >
                Comments
              </button>
              <button
                type="button"
                aria-pressed={settings.loop}
                onClick={() => patch({ loop: !settings.loop })}
                data-testid="gallery-start-loop"
                className={chip(settings.loop)}
              >
                Repeat
              </button>
            </div>
          </Section>

          <Section label="End the show after" testId="gallery-start-sleep">
            <div className="grid grid-cols-4 gap-1.5">
              {SLEEP_TIMER_OPTIONS.map((minutes) => (
                <button
                  key={minutes}
                  type="button"
                  aria-pressed={settings.sleepTimer === minutes}
                  onClick={() => patch({ sleepTimer: minutes })}
                  data-testid={`gallery-start-sleep-${minutes}`}
                  className={chip(settings.sleepTimer === minutes)}
                >
                  {minutes === 0 ? 'Off' : `${minutes} min`}
                </button>
              ))}
            </div>
          </Section>
        </div>

        <div className="shrink-0 border-t border-white/10 px-4 pb-[max(1rem,var(--safe-bottom))] pt-3">
          <p className="mb-2 text-center text-sm text-white/70" data-testid="gallery-start-count" aria-live="polite">
            {chosen.length ? `${chosen.length} ${chosen.length === 1 ? 'picture' : 'pictures'}, ${length}` : 'Nothing to play yet'}
          </p>
          <button
            ref={playRef}
            type="button"
            onClick={play}
            disabled={!chosen.length}
            data-testid="gallery-start-play"
            className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-rose-600 text-lg font-bold text-white shadow-lg shadow-rose-900/30 transition hover:bg-rose-500 disabled:opacity-50"
          >
            <Play size={22} className="fill-white" aria-hidden /> Play
          </button>
        </div>
      </div>
    </div>
  );
}