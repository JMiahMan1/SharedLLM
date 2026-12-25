import { useEffect, useState } from 'react';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';

/**
 * An address for one photo, for as long as it is wanted. It is let go again
 * afterwards: a family has thousands of pictures, and a phone that kept every
 * one it scrolled past would run out of memory. The browser's own cache makes
 * a second look quick.
 */
export function usePhotoUrl(photo: MemoryPhoto, size: number, wanted = true): { url: string | null; failed: boolean; retry: () => void } {
  const { id, source } = photo;
  const [state, setState] = useState<{ url: string | null; failed: boolean }>({ url: null, failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!wanted) return undefined;
    let live = true;
    let made = '';
    api.getMemoryPhoto(source, id, { size })
      .then((blob) => {
        if (!live) return;
        made = URL.createObjectURL(blob);
        setState({ url: made, failed: false });
      })
      .catch(() => live && setState({ url: null, failed: true }));
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
      setState({ url: null, failed: false });
    };
  }, [id, source, size, wanted, attempt]);
  return { ...state, retry: () => setAttempt((n) => n + 1) };
}
