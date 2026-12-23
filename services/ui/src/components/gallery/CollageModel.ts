// Collage models: layouts and saving logic for combining 2-9 pictures into one.

import { padded, type GalleryEdit, type GalleryItem, type OpenedEntry, type ShownEdit } from '../chat/privateGalleryModel';
import { compactRecipe, emptyRecipe, EditRecipe, RECIPE_VERSION } from '../../lib/photoEdit/recipe';

// --- Collage layout definitions ---

/** A layout specifies how many pictures and how they are arranged. */
export interface CollageLayout {
  id: string;
  name: string;
  /** Number of pictures this layout uses (2-9). */
  count: number;
  /** Grid dimensions: width x height. */
  grid: [number, number];
}

/** Predefined collage layouts for 2 through 9 pictures. */
export const COLLAGE_LAYOUTS: CollageLayout[] = [
  { id: '2-up', name: 'Side-by-side (2)', count: 2, grid: [1, 2] },
  { id: '3-up', name: 'Three across (3)', count: 3, grid: [1, 3] },
  { id: '4-grid', name: '2x2 grid (4)', count: 4, grid: [2, 2] },
  { id: '5-up', name: 'Five across (5)', count: 5, grid: [1, 5] },
  { id: '3x2', name: '3x2 grid (6)', count: 6, grid: [2, 3] },
  { id: '7-up', name: 'Seven across (7)', count: 7, grid: [1, 7] },
  { id: '3x3', name: '3x3 grid (9)', count: 9, grid: [3, 3] },
  { id: '8-up', name: 'Eight across (8)', count: 8, grid: [1, 8] },
];

/** Find a layout by the number of pictures. */
export function layoutForCount(count: number): CollageLayout | undefined {
  return COLLAGE_LAYOUTS.find((l) => l.count === count);
}

/** Validate that a count is within the allowed range for collages. */
export function isValidCollageCount(count: number): boolean {
  return count >= 2 && count <= 9;
}

/** Build a gallery_edit record that saves a collage result.
 *  The `collageBlobs` are the original picture blobs, and `resultBlob` is the new combined image.
 *  This reuses the same encrypted record mechanism as edited photos.
 */
export function collageRecord(
  originalBlob: string,
  resultBlob: string,
  mime: string,
  width: number,
  height: number,
  recipe: EditRecipe,
  editedAt = Math.floor(Date.now() / 1000),
): GalleryEdit & { p: string } | null {
  const record: GalleryEdit = {
    t: 'gallery_edit',
    of: originalBlob,
    blob: resultBlob,
    mime,
    ...(width > 0 && height > 0 ? { width: Math.round(width), height: Math.round(height) } : {}),
    ...(recipe.v !== RECIPE_VERSION ? {} : { recipe: compactRecipe(recipe) }),
    edited_at: editedAt,
  };
  return bareRecordBytes(record) <= 8192 ? padded(record) : null;
}