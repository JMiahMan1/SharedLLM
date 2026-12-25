import { useState } from 'react';
import { FolderHeart, Loader2, Plus } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { MemoryAlbum, MemoryPhoto } from '../../types/api';
import AlbumNameForm from './AlbumNameForm';
import { useAlbums, useFillAlbum } from './useAlbums';
import { usePhotoUrl } from './usePhotoUrl';

const ROW = 'flex min-h-14 w-full items-center gap-3 rounded-xl bg-white/5 px-3 py-2 text-left text-sm font-medium text-white hover:bg-white/10 disabled:opacity-50';

function Cover({ id }: { id: number }) {
  const { url } = usePhotoUrl({ source: 'family', id, name: '', taken: 0 }, 512);
  return url ? <img src={url} alt="" className="h-10 w-10 shrink-0 rounded-lg object-cover" /> : <span className="h-10 w-10 shrink-0 rounded-lg bg-white/10" />;
}

/** Which album these photos go into: one there is, or a new one. */
export default function AlbumPicker({ photos, onDone }: { photos: MemoryPhoto[]; onDone: () => void }) {
  const albums = useAlbums();
  const { left, fill } = useFillAlbum();
  const [naming, setNaming] = useState(false);
  const own = photos.filter((photo) => photo.source === 'mine').length;

  const put = async (album: Pick<MemoryAlbum, 'id' | 'title'>) => {
    if (await fill(album, photos)) onDone();
  };
  const make = async (title: string) => {
    try {
      const { id } = await api.makeAlbum(title);
      setNaming(false);
      await put({ id, title });
    } catch (error) {
      toast.error(errorText(error, 'The album could not be made'));
    }
  };

  if (left > 0) return <p role="status" className="flex items-center gap-2 p-3 text-sm text-slate-200"><Loader2 size={18} className="shrink-0 animate-spin" aria-hidden /> Adding... {left} to go</p>;
  return (
    <div className="space-y-2" data-testid="album-picker">
      {own > 0 && (
        <p className="rounded-xl bg-amber-500/10 p-3 text-sm text-amber-100">
          {photos.length === 1 ? 'This is your own photo.' : `${own} of these ${own === 1 ? 'is your own photo' : 'are your own photos'}.`} Everybody in the family sees albums, so the family gets a copy.
        </p>
      )}
      {naming ? <AlbumNameForm action="Make the album" onSave={make} onCancel={() => setNaming(false)} /> : (
        <button type="button" onClick={() => setNaming(true)} className={ROW}>
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-rose-600"><Plus size={20} aria-hidden /></span> New album
        </button>
      )}
      {albums.isLoading && <p role="status" className="p-3 text-sm text-slate-300">Loading the albums...</p>}
      {albums.isError && (
        <div role="alert" className="flex flex-wrap items-center gap-3 p-3 text-sm text-slate-200">
          <p className="min-w-0 flex-1">The albums could not be loaded.</p>
          <button type="button" onClick={() => void albums.refetch()} className="min-h-11 rounded-xl bg-white/10 px-4 font-semibold">Try again</button>
        </div>
      )}
      {albums.data?.map((album) => (
        <button key={album.id} type="button" onClick={() => void put(album)} className={ROW}>
          {album.cover ? <Cover id={album.cover} /> : <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-white/10"><FolderHeart size={18} aria-hidden /></span>}
          <span className="min-w-0 flex-1 break-words">{album.title}</span>
          <span className="shrink-0 text-xs font-normal text-slate-400">{album.count}</span>
        </button>
      ))}
    </div>
  );
}
