import type { CollageCrop } from './types';
import { CENTRED_CROP, ZOOM_RANGE } from './types';

export type { CollageCrop };
export { CENTRED_CROP, ZOOM_RANGE };

export function clampCrop(crop: CollageCrop, imageWidth = 1, imageHeight = 1, cellWidth = 1, cellHeight = 1): CollageCrop {
  const zoom = Math.min(ZOOM_RANGE.max, Math.max(ZOOM_RANGE.min, crop.zoom));
  const scale = Math.max(cellWidth / imageWidth, cellHeight / imageHeight) * zoom;
  const halfW = cellWidth / scale / 2 / imageWidth;
  const halfH = cellHeight / scale / 2 / imageHeight;
  const clamp01 = (v: number, half: number) => Math.min(1 - half, Math.max(half, v));
  return {
    zoom,
    x: clamp01(crop.x, Math.min(0.5, halfW)),
    y: clamp01(crop.y, Math.min(0.5, halfH)),
  };
}

/**
 * The rectangle of the source image to draw so it covers the cell like CSS
 * background-size: cover, centred on the crop point and scaled by zoom.
 * Returns source x/y/width/height in image pixels.
 */
export function coverRect(
  imageWidth: number,
  imageHeight: number,
  cellWidth: number,
  cellHeight: number,
  crop: CollageCrop = CENTRED_CROP,
): { sx: number; sy: number; sw: number; sh: number } {
  const safe = clampCrop(crop, imageWidth, imageHeight, cellWidth, cellHeight);
  const scale = Math.max(cellWidth / imageWidth, cellHeight / imageHeight) * safe.zoom;
  const sw = cellWidth / scale;
  const sh = cellHeight / scale;
  const sx = safe.x * imageWidth - sw / 2;
  const sy = safe.y * imageHeight - sh / 2;
  return {
    sx: Math.min(imageWidth - sw, Math.max(0, sx)),
    sy: Math.min(imageHeight - sh, Math.max(0, sy)),
    sw,
    sh,
  };
}
