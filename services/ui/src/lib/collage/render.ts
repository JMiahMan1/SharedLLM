import { coverRect } from './crop';
import type { CollageCrop, CollageLayout, CollageLook, CollageOverlay } from './types';
import { CENTRED_CROP } from './types';

export interface CollagePicture {
  image: CanvasImageSource;
  width: number;
  height: number;
}

export type { CollageLook };

/** Font size of text overlays, as a fraction of the canvas width. */
const TEXT_SIZE_FRACTION = 0.06;
/** Font size of sticker overlays, as a fraction of the canvas width. */
const STICKER_SIZE_FRACTION = 0.1;

export function roundedRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.max(0, Math.min(radius, width / 2, height / 2));
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
}

/**
 * Draw a collage onto a canvas. Pictures are placed by the layout's sourceIndex
 * and cropped with cover + pan/zoom so they fill their cell. Drawing happens on
 * the device; nothing is uploaded here.
 */
export function drawCollage(
  ctx: CanvasRenderingContext2D,
  layout: CollageLayout,
  pictures: CollagePicture[],
  crops: CollageCrop[],
  look: CollageLook,
  overlays: CollageOverlay[] = [],
): void {
  ctx.save();
  ctx.fillStyle = look.colour;
  ctx.fillRect(0, 0, layout.width, layout.height);

  for (const cell of layout.cells) {
    const picture = pictures[cell.sourceIndex];
    if (!picture) continue;
    const crop = crops[cell.index] ?? CENTRED_CROP;
    const { sx, sy, sw, sh } = coverRect(picture.width, picture.height, cell.width, cell.height, crop);

    ctx.save();
    roundedRectPath(ctx, cell.x, cell.y, cell.width, cell.height, look.radius);
    ctx.clip();
    ctx.drawImage(picture.image, sx, sy, sw, sh, cell.x, cell.y, cell.width, cell.height);
    ctx.restore();
  }

  // Draw text and sticker overlays, in order: later overlays sit on top.
  // Sizes are fractions of the canvas width, so the finished picture keeps
  // the same look at any output size.
  for (const overlay of overlays) {
    ctx.save();
    const x = overlay.x * layout.width;
    const y = overlay.y * layout.height;
    ctx.translate(x, y);
    if (overlay.rotation) ctx.rotate((overlay.rotation * Math.PI) / 180);
    ctx.scale(overlay.scale, overlay.scale);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    if (overlay.type === 'text') {
      ctx.fillStyle = overlay.colour || '#0f172a';
      ctx.font = `bold ${Math.round(layout.width * TEXT_SIZE_FRACTION)}px system-ui, -apple-system, 'Segoe UI', sans-serif`;
      ctx.fillText(overlay.content, 0, 0);
    } else {
      // Stickers are emoji drawn with the device's own font; nothing is fetched.
      ctx.font = `${Math.round(layout.width * STICKER_SIZE_FRACTION)}px system-ui, 'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif`;
      ctx.fillText(overlay.content, 0, 0);
    }
    ctx.restore();
  }
  ctx.restore();
}
