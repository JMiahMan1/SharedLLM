/**
 * After pictures land in the private gallery, read each once and keep what
 * the vision model saw on the couple's own server, keyed by the picture's
 * blob id, so no picture is ever described twice. Best effort: if this
 * fails, the next studio visit simply runs the vision pass again.
 */
import { api } from '../../services/api';
import { toBase64, type PrivateVault } from '../privateChatCrypto';

/** One analyze request carries at most this many photos (the server allows ten). */
const CHUNK = 8;

/**
 * Describe the newly added pictures in the background. The gallery blob ids
 * travel along as stable keys, so the server keeps one description per
 * picture and reuses it from then on. Face profiles are optional: with them
 * the server also matches who appears, without them it can fill that in
 * later. Nothing here blocks the interface; failures are silent by design.
 */
export async function analyzeAddedPhotos(
  token: string,
  vault: PrivateVault,
  photos: Array<{ blob: string; mime: string; name: string }>,
  faceProfiles?: string[][],
): Promise<void> {
  for (let start = 0; start < photos.length; start += CHUNK) {
    const chunk = photos.slice(start, start + CHUNK);
    try {
      const images = await Promise.all(
        chunk.map(async (photo) => {
          const sealed = await api.getPrivateBlob(token, photo.blob);
          const plain = await vault.decrypt(sealed);
          return `data:${photo.mime};base64,${toBase64(plain)}`;
        }),
      );
      await api.analyzeVideoPhotos({
        images,
        keys: chunk.map((photo) => photo.blob),
        ...(faceProfiles ? { face_profiles: faceProfiles } : {}),
      });
    } catch {
      // Silent: the studio runs the vision pass for anything we missed.
    }
  }
}
