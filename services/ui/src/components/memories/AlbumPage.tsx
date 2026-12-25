import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, CalendarHeart, ImagePlus, Loader2, Pencil, Play, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';
import { confirmDialog } from '../ui/confirmDialog';
import AlbumNameForm from './AlbumNameForm';
import PhotoTile from './PhotoTile';
import PhotoViewer from './PhotoViewer';
import { useAlbumsChanged } from './useAlbums';
import { yearByYear } from './yearByYear';

const BUTTON = 'flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15 disabled:opacity-50';

const shortDay = (taken: number) => new Date(taken * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

function when(photos: MemoryPhoto[]): string {
  const first = shortDay(photos[0].taken);
  const last = shortDay(photos[photos.length - 1].taken);
  return first === last ? first : `${first} to ${last}`;
}

/** One album, at /memories?album=3: its photos in the order they were taken. */
export default function AlbumPage({ id }: { id: number }) {
  const query = useQuery({ queryKey: ['memory-album', id], queryFn: () => api.getAlbum(id), retry: false });
  const changed = useAlbumsChanged();
  const [, setAddress] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [renaming, setRenaming] = useState(false);
  const [open, setOpen] = useState<{ at: number; show?: 'all' | 'years' } | null>(null);
  const album = query.data;
  const photos = album?.photos ?? [];
  const years = yearByYear(photos);
  const shown = open?.show === 'years' ? years : photos;
  const top = useRef<HTMLElement>(null);
  useEffect(() => {
    top.current?.scrollIntoView?.({ block: 'start' });
  }, []);

  const back = () => (location.key === 'default' ? setAddress({}, { replace: true }) : navigate(-1));
  const rename = async (title: string) => {
    try {
      await api.renameAlbum(id, title);
      setRenaming(false);
      changed();
    } catch (error) {
      toast.error(errorText(error, 'The album could not be renamed'));
    }
  };
  const remove = async () => {
    if (!await confirmDialog({ title: 'Delete this album?', body: 'The photos stay in the family photos. Only the album goes.', confirmLabel: 'Delete the album', danger: true })) return;
    try {
      await api.deleteAlbum(id);
      back();
      changed();
    } catch (error) {
      toast.error(errorText(error, 'The album could not be deleted'));
    }
  };
  const takeOut = async (photo: MemoryPhoto) => {
    try {
      await api.takeOutOfAlbum(id, photo.id);
      toast.success('Taken out of the album. The photo itself stays.');
      changed();
    } catch (error) {
      toast.error(errorText(error, 'The photo could not be taken out'));
    }
  };

  return (
    <section ref={top} className="glass-panel min-w-0 scroll-mt-20 p-4 sm:p-5" aria-labelledby="album-heading" data-testid="album-page">
      <button type="button" onClick={back} className="-ml-2 mb-2 flex min-h-11 items-center gap-2 rounded-xl px-2 text-sm font-medium text-slate-200 hover:bg-white/10">
        <ArrowLeft size={18} aria-hidden /> All memories
      </button>
      {query.isLoading && <p role="status" className="flex items-center gap-2 py-4 text-sm text-slate-300"><Loader2 size={16} className="animate-spin" aria-hidden /> Loading the album...</p>}
      {query.isError && !album && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl bg-rose-500/10 p-3 text-sm text-rose-100">
          <p className="min-w-0 flex-1">{errorText(query.error, 'The album could not be loaded.')}</p>
          <button type="button" onClick={() => void query.refetch()} className="min-h-11 rounded-xl bg-white/10 px-4 font-semibold">Try again</button>
        </div>
      )}
      {album && (
        <>
          {renaming ? <AlbumNameForm start={album.title} action="Save" onSave={rename} onCancel={() => setRenaming(false)} />
            : <h2 id="album-heading" className="break-words text-2xl font-bold leading-tight text-white">{album.title}</h2>}
          <p className="mt-1 text-sm text-slate-400">
            {[photos.length > 0 && `${photos.length} ${photos.length === 1 ? 'photo' : 'photos'}`, album.made_by && `album by ${album.made_by}`].filter(Boolean).join(', ')}
            {photos.length > 0 && <span className="block">{when(photos)}</span>}
          </p>
          <div className="my-4 flex flex-wrap gap-2">
            {photos.length > 0 && (
              <button type="button" onClick={() => setOpen({ at: 0, show: 'all' })} className="flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white hover:bg-rose-500">
                <Play size={16} className="fill-current" aria-hidden /> Play
              </button>
            )}
            {years.length > 2 && (
              <button type="button" onClick={() => setOpen({ at: 0, show: 'years' })} className={BUTTON}><CalendarHeart size={16} aria-hidden /> Year by year</button>
            )}
            <button type="button" onClick={() => setAddress({ addto: String(id) }, { replace: true })} className={BUTTON}><ImagePlus size={16} aria-hidden /> Add photos</button>
            {album.may_change && !renaming && <button type="button" onClick={() => setRenaming(true)} className={BUTTON}><Pencil size={16} aria-hidden /> Rename</button>}
            {album.may_change && <button type="button" onClick={() => void remove()} className={BUTTON}><Trash2 size={16} aria-hidden /> Delete</button>}
          </div>
          {photos.length === 0 && <p className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300">Nothing in this album yet. Tap "Add photos" to choose some.</p>}
          <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-4 lg:grid-cols-6">
            {photos.map((photo, at) => <PhotoTile key={photo.id} photo={photo} onOpen={() => setOpen({ at })} />)}
          </div>
          {open && photos.length > 0 && (
            <PhotoViewer
              photos={shown} start={open.at} onClose={() => setOpen(null)} onTakeOut={takeOut}
              story={open.show ? { title: album.title, subtitle: when(shown) } : undefined}
            />
          )}
        </>
      )}
    </section>
  );
}
