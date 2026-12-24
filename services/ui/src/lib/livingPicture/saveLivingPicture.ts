/**
 * Save a living picture as a film on this device. The frames are drawn first
 * and kept compressed, then played once into the browser's own recorder at the
 * right pace; a browser that cannot record gets an animated GIF.
 * No import from beloved/ or private*.
 */

import { GIFEncoder, applyPalette, quantize } from 'gifenc';
import { drawCaption } from './caption';
import { frameMoments, normaliseOptions, outputDimensions, phaseOf, prepareLivingPicture, workingSide } from './film';
import { planeToBytes, type RgbaPlane } from './image';
import type { LivingPictureOptions } from './types';

export interface SaveResult {
  mode: 'mp4' | 'webm' | 'gif';
  blob: Blob;
  mime: string;
  /** A still of the first frame, as JPEG. */
  poster: Blob;
  width: number;
  height: number;
  duration: number;
}

const FILM_TYPES = ['video/mp4;codecs=avc1.42E01F', 'video/mp4', 'video/webm;codecs=vp9', 'video/webm'];
const FPS = 24;
/** A device that needs longer than this for a frame gets a film with fewer frames instead of a long wait. */
const SLOW_FRAME_MS = 90;
const SLOW_FPS = 12;
const GIF_FPS = 10;
const GIF_SIDE = 480;
const BITS_PER_PIXEL_SECOND = 7;

const pause = (ms = 0) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });

function stopIfCancelled(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('Cancelled.', 'AbortError');
}

/** The film type this browser can record, or null. */
export function recordableType(): string | null {
  if (typeof MediaRecorder === 'undefined' || typeof HTMLCanvasElement.prototype.captureStream !== 'function') return null;
  return FILM_TYPES.find((type) => MediaRecorder.isTypeSupported(type)) ?? null;
}

function newCanvas(width: number, height: number): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('This browser cannot draw the film.');
  return [canvas, ctx];
}

function asJpeg(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('A frame of the film could not be kept.'))), 'image/jpeg', 0.93);
  });
}

/** Play the drawn frames once into the recorder. */
async function record(frames: Blob[], fps: number, type: string, width: number, height: number, signal?: AbortSignal): Promise<Blob> {
  const [canvas, ctx] = newCanvas(width, height);
  const show = async (frame: Blob) => {
    const picture = await createImageBitmap(frame);
    ctx.drawImage(picture, 0, 0);
    picture.close();
  };
  await show(frames[0]);
  const stream = canvas.captureStream(fps);
  const recorder = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: Math.max(2_500_000, width * height * BITS_PER_PIXEL_SECOND) });
  const parts: Blob[] = [];
  const finished = new Promise<void>((resolve, reject) => {
    recorder.ondataavailable = (event) => { if (event.data.size) parts.push(event.data); };
    recorder.onstop = () => resolve();
    recorder.onerror = () => reject(new Error('The film could not be recorded.'));
  });
  // Handled below as well; this only keeps an early failure from being reported twice.
  finished.catch(() => undefined);
  recorder.start(1000);
  try {
    const began = performance.now();
    for (let i = 0; i < frames.length; i++) {
      stopIfCancelled(signal);
      await show(frames[i]);
      await pause(Math.max(0, began + ((i + 1) * 1000) / fps - performance.now()));
    }
  } finally {
    if (recorder.state !== 'inactive') recorder.stop();
    stream.getTracks().forEach((track) => track.stop());
  }
  await finished;
  if (!parts.length) throw new Error('The film could not be recorded.');
  return new Blob(parts, { type: type.split(';')[0] });
}

/** Make the film: draw every frame, then record it. onProgress runs from 0 to 1. */
export async function runSaving(
  images: RgbaPlane[],
  rawOptions: LivingPictureOptions,
  signal?: AbortSignal,
  onProgress: (done: number) => void = () => undefined,
): Promise<SaveResult> {
  if (!images.length) throw new Error('Add at least one picture to save.');
  const options = normaliseOptions(rawOptions);
  const type = recordableType();
  const side = type ? workingSide(images.length) : Math.min(GIF_SIDE, workingSide(images.length));
  const { width, height } = outputDimensions(images[0].width, images[0].height, options.shape, side);
  const film = prepareLivingPicture(images, options, width, height);
  if (film.unavailableReason) throw new Error(film.unavailableReason);
  const [canvas, ctx] = newCanvas(width, height);
  const draw = (moment: number) => {
    ctx.putImageData(new ImageData(planeToBytes(film.renderAt(phaseOf(moment, options))), width, height), 0, 0);
    drawCaption(ctx, width, height, options);
  };

  const began = performance.now();
  draw(0.1);
  draw(0.3);
  const frameMs = (performance.now() - began) / 2;
  const fps = !type ? GIF_FPS : frameMs > SLOW_FRAME_MS ? SLOW_FPS : FPS;
  const count = Math.max(2, Math.round(options.duration * fps));
  const moments = frameMoments(count, options, images.length);
  draw(0);
  const poster = await asJpeg(canvas);

  if (!type) {
    const gif = GIFEncoder();
    for (let i = 0; i < count; i++) {
      stopIfCancelled(signal);
      draw(moments[i]);
      const pixels = ctx.getImageData(0, 0, width, height).data;
      const palette = quantize(pixels, 256);
      gif.writeFrame(applyPalette(pixels, palette), width, height, { palette, delay: 1000 / fps, ...(i === 0 ? { repeat: 0 } : {}) });
      onProgress((i + 1) / count);
      await pause();
    }
    gif.finish();
    const mime = 'image/gif';
    return { mode: 'gif', blob: new Blob([gif.bytes() as Uint8Array<ArrayBuffer>], { type: mime }), mime, poster, width, height, duration: options.duration };
  }

  const drawn = new Map<number, Blob>();
  const total = new Set(moments).size;
  // Drawing comes first; recording takes as long as the film.
  const drawing = (total * frameMs) / (total * frameMs + options.duration * 1000);
  for (const moment of moments) {
    if (drawn.has(moment)) continue;
    stopIfCancelled(signal);
    draw(moment);
    drawn.set(moment, await asJpeg(canvas));
    onProgress((drawing * drawn.size) / total);
    await pause();
  }
  const frames = moments.map((moment) => drawn.get(moment)!);
  const started = performance.now();
  const ticker = window.setInterval(() => onProgress(Math.min(0.99, drawing + ((1 - drawing) * (performance.now() - started)) / (options.duration * 1000))), 200);
  try {
    const blob = await record(frames, fps, type, width, height, signal);
    onProgress(1);
    return { mode: blob.type === 'video/mp4' ? 'mp4' : 'webm', blob, mime: blob.type, poster, width, height, duration: options.duration };
  } finally {
    window.clearInterval(ticker);
  }
}
