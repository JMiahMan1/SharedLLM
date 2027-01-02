/**
 * Keeps a searchable description for the family's Memories photos.
 *
 * The first time a photo is seen, the server describes it with the vision
 * model and keeps that description (with the family's own face marks) in its
 * encrypted Memories store. Later visits come back instantly because the
 * server recognizes the photo by its key. Runs quietly: a failed chunk only
 * means that photo gets described on a later visit.
 */
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';

/** Photos ride to the server in small batches so one failure stays small. */
const CHUNK = 8;

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error('Could not read the photo.'));
    reader.readAsDataURL(blob);
  });
}

/** The key the server stores a Memories photo under. */
export function memoryPhotoKey(photo: Pick<MemoryPhoto, 'source' | 'id'>): string {
  return `${photo.source}:${photo.id}`;
}

export async function analyzeMemoriesPhotos(photos: MemoryPhoto[]): Promise<void> {
  const usable = photos.filter((photo) => !photo.video);
  for (let start = 0; start < usable.length; start += CHUNK) {
    const chunk = usable.slice(start, start + CHUNK);
    try {
      const images = await Promise.all(
        chunk.map(async (photo) => {
          const blob = await api.getMemoryPhoto(photo.source, photo.id, { size: 768 });
          return blobToDataUrl(blob);
        }),
      );
      await api.analyzeVideoPhotos({
        images,
        keys: chunk.map((photo) => memoryPhotoKey(photo)),
        store: 'memories',
      });
    } catch {
      // Best effort: photos that failed here are described on a later visit.
    }
  }
}
