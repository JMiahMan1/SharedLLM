/**
 * Client-side square crop for face-profile photos. Everything stays in memory
 * until the caller decides to encrypt and save the cropped copy.
 */
export interface FaceCropRect {
  sx: number;
  sy: number;
  side: number;
}

/** A square crop window in source-image pixels. Pan is -1..1 across the spare room. */
export function faceCropRect(width: number, height: number, zoom = 1, panX = 0, panY = 0): FaceCropRect {
  const w = Math.max(1, width);
  const h = Math.max(1, height);
  const z = Math.max(1, zoom);
  const side = Math.min(w, h) / z;
  const xRoom = Math.max(0, w - side);
  const yRoom = Math.max(0, h - side);
  const x = Math.min(1, Math.max(-1, panX));
  const y = Math.min(1, Math.max(-1, panY));
  return {
    sx: (xRoom / 2) * (1 + x),
    sy: (yRoom / 2) * (1 + y),
    side,
  };
}

/** Draw the chosen square from a loaded image into a JPEG and return its bytes. */
export async function cropFaceSquare(
  image: CanvasImageSource,
  width: number,
  height: number,
  options: { zoom: number; panX: number; panY: number; size?: number },
): Promise<Uint8Array<ArrayBuffer>> {
  const size = options.size ?? 512;
  const rect = faceCropRect(width, height, options.zoom, options.panX, options.panY);
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Could not crop the photo on this device.');
  ctx.drawImage(image, rect.sx, rect.sy, rect.side, rect.side, 0, 0, size, size);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.9));
  if (!blob) throw new Error('Could not crop the photo on this device.');
  return new Uint8Array(await blob.arrayBuffer());
}
