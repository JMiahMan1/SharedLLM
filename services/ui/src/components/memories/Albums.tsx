import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { FolderHeart, Plus } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { MemoryAlbum } from '../../types/api';
import AlbumNameForm from './AlbumNameForm';
import { useAlbums, useAlbumsChanged } from './useAlbums';
import { usePhotoUrl } from './usePhotoUrl';

function AlbumCard({ album, onOpen }: { album: MemoryAlbum; onOpen: () => void }) {
  const { url } = usePhotoUrl({ source: 'family', id: album.cover ?? 0, name: '', taken: 0 }, 512, album.cover !== null);
  return (
    <li>
      <button
        type="button" onClick={onOpen} data-testid="memory-album"
        className="group flex h-full w-full flex-col overflow-hidden rounded-2xl bg-white/5 text-left hover:bg-white/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400"
      >
        <span className="flex aspect-[4/3] w-full items-center justify-center overflow-hidden bg-gradient-to-br from-rose-500/40 to-indigo-600/40">
          {url ? <img src={url} alt="" className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-105 motion-reduce:transition-none" />
            : <FolderHeart size={32} className="text-white/70" aria-hidden />}
        </span>
        <span className="w-full p-3">
          <span className="block break-words text-sm font-semibold leading-snug text-white">{album.title}</span>
          <span className="mt-0.5 block text-xs text-slate-400">{album.count} {album.count === 1 ? 'photo' : 'photos'}</span>
        </span>
      </button>
    </li>
  );
}

/** The albums the family fills together. */
export default function Albums() {
  const albums = useAlbums();
  const changed = useAlbumsChanged();
  const [, setAddress] = useSearchParams();
  const [naming, setNaming] = useState(false);
  const open = (id: number) => setAddress({ album: String(id) });

  const make = async (title: string) => {
    try {
      const { id } = await api.makeAlbum(title);
      changed();
      open(id);
    } catch (error) {
      toast.error(errorText(error, 'The album could not be made'));
    }
  };

  return (
    <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="memory-albums-heading" data-testid="memory-albums">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <FolderHeart size={18} className="shrink-0 text-rose-300" aria-hidden />
        <h2 id="memory-albums-heading" className="mr-auto text-base font-semibold text-white">Family albums</h2>
        {!naming && (
          <button type="button" onClick={() => setNaming(true)} className="flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15">
            <Plus size={16} className="shrink-0" aria-hidden /> New album
          </button>
        )}
      </div>
      {naming && <div className="mb-3"><AlbumNameForm action="Make the album" onSave={make} onCancel={() => setNaming(false)} /></div>}
      {albums.isLoading && <p role="status" className="text-sm text-slate-300">Loading the albums...</p>}
      {albums.isError && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-slate-200">
          <p className="min-w-0 flex-1">{errorText(albums.error, 'The albums could not be loaded.')}</p>
          <button type="button" onClick={() => void albums.refetch()} className="min-h-11 rounded-xl bg-white/10 px-4 font-semibold">Try again</button>
        </div>
      )}
      {albums.data?.length === 0 && !naming && <p className="text-sm text-slate-300">Put your favorite photos of a trip, a birthday or a whole year together. Everybody in the family can add to an album.</p>}
      {Boolean(albums.data?.length) && (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {albums.data?.map((album) => <AlbumCard key={album.id} album={album} onOpen={() => open(album.id)} />)}
        </ul>
      )}
    </section>
  );
}
