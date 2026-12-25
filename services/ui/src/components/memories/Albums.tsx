import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookImage, ChevronLeft, Loader2, Pencil, Play, Plus, Trash2, X, Check } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { MemoryAlbum, MemoryPhoto, MemorySource } from '../../types/api';
import { errorText } from '../../lib/errorText';
import PhotoViewer from './PhotoViewer';
import { usePhotoUrl } from './usePhotoUrl';

function Cover({ photoId }: { photoId: number }) {
  const photo = { id: photoId, source: 'family' as const, name: '', taken: 0 };
  const { url } = usePhotoUrl(photo, 256);
  return (
    <div className="aspect-[4/3] w-full overflow-hidden rounded-xl bg-slate-800/80">
      {url ? <img src={url} alt="" className="h-full w-full object-cover" /> : <div className="flex h-full items-center justify-center text-slate-500"><BookImage size={24} aria-hidden /></div>}
    </div>
  );
}

export function AlbumsRow({ onOpen }: { onOpen: (album: MemoryAlbum) => void }) {
  const albums = useQuery({ queryKey: ['memory-albums'], queryFn: () => api.getMemoryAlbums(), staleTime: 30_000 });
  const items = albums.data?.albums ?? [];

  return (
    <section className="space-y-3" aria-label="Albums">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold text-white">Albums</h2>
      </div>
      {albums.isLoading && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 size={16} className="animate-spin" aria-hidden />Loading albums...</p>}
      {!albums.isLoading && items.length === 0 && (
        <p className="rounded-2xl border border-white/10 bg-slate-900/40 px-4 py-4 text-sm text-slate-300">Make an album to keep favorite photos together.</p>
      )}
      {items.length > 0 && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {items.map((album) => (
            <button
              key={album.id}
              type="button"
              onClick={() => onOpen(album)}
              className="group rounded-2xl border border-white/10 bg-slate-900/60 p-2 text-left hover:border-white/20 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400"
              data-testid="memory-album"
            >
              {album.cover_photo ? <Cover photoId={album.cover_photo} /> : (
                <div className="aspect-[4/3] w-full overflow-hidden rounded-xl bg-slate-800/80 flex items-center justify-center text-slate-500">
                  <BookImage size={28} aria-hidden />
                </div>
              )}
              <div className="mt-2 min-w-0">
                <p className="break-words text-sm font-medium text-white [overflow-wrap:anywhere]" title={album.title}>{album.title}</p>
                <p className="text-xs text-slate-400">{album.photo_count} {album.photo_count === 1 ? 'photo' : 'photos'}</p>
              </div>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}

export function AlbumView({ album, onClose }: { album: MemoryAlbum; onClose: () => void }) {
  const cache = useQueryClient();
  const { user } = useAuth();
  const [open, setOpen] = useState<number | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState(album.title);
  const canManage = Boolean(user?.is_admin) || user?.family_role === 'father' || user?.family_role === 'mother' || (user?.user || '').toLowerCase() === (album.maker || '').toLowerCase();
  const photos = useQuery({
    queryKey: ['memory-album-photos', album.id],
    queryFn: () => api.getMemoryAlbumPhotos(album.id),
  });
  const items = useMemo(() => (photos.data?.photos ?? []).map((p) => ({ ...p, source: 'family' as MemorySource, name: p.name || 'Photo', taken: p.taken || 0 })), [photos.data]);
  const remove = useMutation({
    mutationFn: (photoId: number) => api.removePhotoFromMemoryAlbum(album.id, photoId),
    onSuccess: async () => {
      toast.success('Photo removed from album');
      await cache.invalidateQueries({ queryKey: ['memory-album-photos', album.id] });
      await cache.invalidateQueries({ queryKey: ['memory-albums'] });
    },
    onError: (e) => toast.error(errorText(e, 'Could not remove photo')),
  });
  const del = useMutation({
    mutationFn: () => api.deleteMemoryAlbum(album.id),
    onSuccess: async () => {
      toast.success('Album deleted');
      await cache.invalidateQueries({ queryKey: ['memory-albums'] });
      onClose();
    },
    onError: (e) => toast.error(errorText(e, 'Could not delete album')),
  });
  const rename = useMutation({
    mutationFn: () => api.renameMemoryAlbum(album.id, title.trim()),
    onSuccess: async () => {
      toast.success('Album renamed');
      setRenaming(false);
      await cache.invalidateQueries({ queryKey: ['memory-albums'] });
    },
    onError: (e) => toast.error(errorText(e, 'Could not rename album')),
  });

  return (
    <section className="space-y-4" aria-label={`Album ${album.title}`}>
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={onClose} className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 px-3 py-2 text-sm text-slate-200 hover:bg-white/10">
          <ChevronLeft size={16} aria-hidden /> Back
        </button>
        <div className="min-w-0 flex-1">
          {renaming ? (
            <div className="flex flex-wrap items-center gap-2">
              <label className="sr-only" htmlFor="album-rename">Album name</label>
              <input id="album-rename" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80} className="min-w-0 flex-1 rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-base text-white" />
              <button type="button" onClick={() => rename.mutate()} disabled={!title.trim() || rename.isPending} className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-3 py-2 text-sm font-medium text-white hover:bg-rose-500 disabled:opacity-50">
                <Check size={16} aria-hidden /> Save
              </button>
              <button type="button" onClick={() => { setRenaming(false); setTitle(album.title); }} className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 px-3 py-2 text-sm text-slate-200 hover:bg-white/10">
                <X size={16} aria-hidden /> Cancel
              </button>
            </div>
          ) : (
            <h2 className="break-words text-xl font-semibold text-white [overflow-wrap:anywhere]" title={album.title}>{title}</h2>
          )}
          <p className="text-sm text-slate-400">{items.length} {items.length === 1 ? 'photo' : 'photos'}</p>
        </div>
        <button
          type="button"
          onClick={() => items.length > 0 && setOpen(0)}
          disabled={items.length === 0}
          className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-sm font-medium text-white hover:bg-rose-500 disabled:opacity-50"
          data-testid="album-slideshow"
        >
          <Play size={16} aria-hidden /> Play as a slideshow
        </button>
        {canManage && !renaming && (
          <button type="button" onClick={() => setRenaming(true)} className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 px-3 py-2 text-sm text-slate-200 hover:bg-white/10">
            <Pencil size={16} aria-hidden /> Rename
          </button>
        )}
        {canManage && (
          <button
            type="button"
            onClick={() => { if (window.confirm('Delete this album? The photos will stay.')) del.mutate(); }}
            className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-red-400/30 px-3 py-2 text-sm text-red-200 hover:bg-red-500/10"
          >
            <Trash2 size={16} aria-hidden /> Delete album
          </button>
        )}
      </div>

      {photos.isLoading && <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 size={16} className="animate-spin" aria-hidden />Loading photos...</p>}
      {!photos.isLoading && items.length === 0 && (
        <p className="rounded-2xl border border-white/10 bg-slate-900/40 px-4 py-6 text-sm text-slate-300">No photos in this album yet. Add some from your family photos.</p>
      )}
      {items.length > 0 && (
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-4 md:grid-cols-5">
          {items.map((photo, index) => (
            <button
              key={`${photo.source}-${photo.id}`}
              type="button"
              onClick={() => setOpen(index)}
              className="relative aspect-square overflow-hidden rounded-lg bg-slate-800/70 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-400"
            >
              <AlbumThumb photo={photo as MemoryPhoto} />
            </button>
          ))}
        </div>
      )}

      {open !== null && items[open] && (
        <PhotoViewer
          photos={items as MemoryPhoto[]}
          start={open}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}

function AlbumThumb({ photo }: { photo: MemoryPhoto }) {
  const { url } = usePhotoUrl(photo, 512);
  return url ? <img src={url} alt="" className="h-full w-full object-cover" /> : null;
}

export function AddToAlbumButton({ photos, onDone }: { photos: Array<{ id: number; source: MemorySource }>; onDone?: () => void }) {
  const cache = useQueryClient();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState('');
  const albums = useQuery({ queryKey: ['memory-albums'], queryFn: () => api.getMemoryAlbums(), enabled: open });
  const create = useMutation({
    mutationFn: async () => {
      const album = await api.createMemoryAlbum(title.trim());
      return album.id;
    },
  });

  const addTo = async (albumId: number) => {
    let added = 0;
    for (const photo of photos) {
      try {
        if (photo.source === 'mine') {
          // Share first, then add the family copy.
          const shared = await api.shareMemoryPhoto(photo.id);
          if (shared.family_id) {
            await api.addPhotoToMemoryAlbum(albumId, { photo_id: shared.family_id, source: 'family' });
            added += 1;
          } else {
            toast('Shared to family. Open Family photos to add the shared copy to an album.', { icon: 'i' });
          }
          continue;
        }
        await api.addPhotoToMemoryAlbum(albumId, { photo_id: photo.id, source: photo.source });
        added += 1;
      } catch (e: any) {
        const msg = String(e?.response?.data?.detail || e?.message || '');
        if (msg.includes('Share it with the family first')) {
          toast.error('Share it with the family first');
        } else {
          toast.error(errorText(e, 'Could not add photo'));
        }
      }
    }
    if (added > 0) toast.success(added === 1 ? 'Added to album' : `Added ${added} photos to album`);
    await cache.invalidateQueries({ queryKey: ['memory-albums'] });
    await cache.invalidateQueries({ queryKey: ['memory-album-photos', albumId] });
    setOpen(false);
    setTitle('');
    onDone?.();
  };

  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen((v) => !v)} className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 px-3 py-2 text-sm text-slate-200 hover:bg-white/10" data-testid="add-to-album">
        <Plus size={16} aria-hidden /> Add to an album
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-72 rounded-2xl border border-white/10 bg-slate-900 p-3 shadow-xl">
          <p className="mb-2 text-sm font-medium text-white">Add to an album</p>
          <div className="max-h-48 space-y-1 overflow-auto">
            {(albums.data?.albums ?? []).map((a) => (
              <button key={a.id} type="button" onClick={() => void addTo(a.id)} className="flex w-full min-h-11 items-center rounded-lg px-3 py-2 text-left text-sm text-slate-200 hover:bg-white/10">
                <span className="truncate">{a.title}</span>
              </button>
            ))}
            {(albums.data?.albums ?? []).length === 0 && <p className="px-1 py-2 text-sm text-slate-400">No albums yet.</p>}
          </div>
          <div className="mt-3 border-t border-white/10 pt-3">
            <label className="block text-xs text-slate-400" htmlFor="new-album-title">New album</label>
            <div className="mt-1 flex gap-2">
              <input id="new-album-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80} className="min-w-0 flex-1 rounded-lg border border-white/10 bg-slate-950 px-3 py-2 text-sm text-white" placeholder="Album title" />
              <button
                type="button"
                className="min-h-11 rounded-lg bg-rose-600 px-3 py-2 text-sm text-white hover:bg-rose-500 disabled:opacity-50"
                disabled={!title.trim() || create.isPending}
                onClick={async () => {
                  try {
                    const id = await create.mutateAsync();
                    await addTo(id);
                  } catch (e) { toast.error(errorText(e, 'Could not create album')); }
                }}
              >
                Create
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
