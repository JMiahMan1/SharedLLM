import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';

export function useAlbums() {
  return useQuery({ queryKey: ['memory-albums'], queryFn: () => api.getAlbums(), staleTime: 60_000 });
}

/** After an album changed, or a picture was shared with the family for it. */
export function useAlbumsChanged(): () => void {
  const cache = useQueryClient();
  return useCallback(() => {
    for (const key of ['memory-albums', 'memory-album', 'memories-photos']) void cache.invalidateQueries({ queryKey: [key] });
  }, [cache]);
}

/** Put photos into an album one after the other. Trying again after a failure repeats nothing. */
export function useFillAlbum() {
  const changed = useAlbumsChanged();
  /** How many are still to go; 0 while nothing is being added. */
  const [left, setLeft] = useState(0);
  const fill = async (album: { id: number; title: string }, photos: MemoryPhoto[]): Promise<boolean> => {
    try {
      for (let index = 0; index < photos.length; index += 1) {
        setLeft(photos.length - index);
        await api.addToAlbum(album.id, photos[index]);
      }
      toast.success(`${photos.length === 1 ? 'The photo is' : `${photos.length} photos are`} in "${album.title}"`);
      return true;
    } catch (error) {
      toast.error(errorText(error, 'Not everything could be added. Please try again.'));
      return false;
    } finally {
      setLeft(0);
      changed();
    }
  };
  return { left, fill };
}
