/**
 * Save a living picture: render the film frames to a canvas and record
 * them as mp4/webm via MediaRecorder, or fall back to an animated GIF with
 * the gifenc package.
 * Runs on the main thread with an HTMLCanvasElement (OffscreenCanvas has no
 * captureStream). Returns a blob URL for the caller to consume.
 * No import from beloved/ or private*.
 */

import { GIFEncoder, applyPalette, quantize } from 'gifenc';
import { phaseForFrame, prepareLivingPicture } from './film';
import { planeToBytes, type RgbaPlane } from './image';
import type { LivingPictureOptions } from './types';

type Mode = 'mp4' | 'webm' | 'gif';

export interface SaveResult {
  mode: Mode;
  blob: Blob;
  blobUrl: string;
  width: number;
  height: number;
  duration: number;
}

const EXPORT_FPS = 12;
const GIF_FPS = 10;
const MAX_SIDE = 1080;

/** Delay in milliseconds for one frame at the given FPS and speed. */
function frameDelayMs(fps: number, speed: number): number {
  return Math.max(10, Math.round(1000 / fps / speed));
}

/** Encode drawn frames as mp4 or webm using MediaRecorder on the canvas. */
async function saveAsMp4Webm(
  canvas: HTMLCanvasElement,
  mode: 'mp4' | 'webm',
  frames: RgbaPlane[],
  width: number,
  height: number,
  options: LivingPictureOptions,
  signal?: AbortSignal
): Promise<Blob> {
  const mimeType = mode === 'mp4' ? 'video/mp4' : 'video/webm';

  let supports = false;
  try {
    const isSupported = (window as { MediaRecorder?: { isTypeSupported?: (mime: string) => boolean } }).MediaRecorder?.isTypeSupported?.(mimeType);
    if (isSupported !== undefined) supports = isSupported;
  } catch {
    supports = false;
  }
  if (!supports) throw new Error(`${mimeType} recording is not supported by this browser.`);

  const stream = canvas.captureStream(EXPORT_FPS);
  const recorder = new MediaRecorder(stream, { mimeType });
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event: BlobEvent) => {
    if (event.data && event.data.size > 0) chunks.push(event.data);
  };

  recorder.start();

  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Could not get 2d context for canvas.');

  try {
    const delay = frameDelayMs(EXPORT_FPS, options.speed);
    for (let i = 0; i < frames.length; i++) {
      if (signal?.aborted) throw new Error('Saving cancelled.');
      const plane = frames[i];
      const bytes = planeToBytes(plane);
      ctx.putImageData(new ImageData(bytes, width, height), 0, 0);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  } finally {
    recorder.stop();
  }

  return new Promise<Blob>((resolve, reject) => {
    recorder.onstop = () => {
      if (chunks.length === 0) {
        reject(new Error(`${mimeType} recording produced no data.`));
        return;
      }
      resolve(new Blob(chunks, { type: mimeType }));
    };
    recorder.onerror = () => {
      reject(new Error(`${mimeType} recording failed.`));
    };
  });
}

/** Encode drawn frames as an animated GIF using gifenc's real API. */
function saveAsGif(
  frames: RgbaPlane[],
  width: number,
  height: number,
  options: LivingPictureOptions,
  signal?: AbortSignal
): Blob {
  const gif = GIFEncoder();
  const delay = frameDelayMs(GIF_FPS, options.speed);
  try {
    for (let i = 0; i < frames.length; i++) {
      if (signal?.aborted) throw new Error('Saving cancelled.');
      const plane = frames[i];
      const bytes = planeToBytes(plane);
      const palette = quantize(bytes, 256);
      const index = applyPalette(bytes, palette);
      gif.writeFrame(index, width, height, {
        palette,
        delay,
        ...(i === 0 ? { repeat: 0 } : {}),
      });
    }
    gif.finish();
    const bytes = gif.bytes();
    return new Blob([bytes as Uint8Array<ArrayBuffer>], { type: 'image/gif' });
  } catch (error) {
    if (signal?.aborted) throw new Error('Saving cancelled.', { cause: error });
    throw new Error(`GIF encoding failed: ${errorText(error)}`, { cause: error });
  }
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

/** Main function: prepare the film, render its frames, encode and return a blob URL. */
export async function runSaving(
  images: RgbaPlane[],
  options: LivingPictureOptions,
  signal?: AbortSignal
): Promise<SaveResult> {
  if (!images.length) throw new Error('Add at least one picture to save.');
  if (images.length < 2 && options.style === 'moments') {
    throw new Error('Moments needs at least two pictures. Choose Memory film or add another picture.');
  }

  // Output size: cover-fit into MAX_SIDE, even dimensions for video codecs.
  const longSide = Math.max(images[0].width, images[0].height);
  const scale = Math.min(MAX_SIDE / longSide, 1);
  const width = Math.max(2, Math.floor(images[0].width * scale / 2) * 2);
  const height = Math.max(2, Math.floor(images[0].height * scale / 2) * 2);

  const film = prepareLivingPicture(images, options, width, height);
  if (film.unavailableReason) {
    throw new Error(film.unavailableReason);
  }

  const frameCount = Math.max(2, Math.min(30, Math.round(options.duration * EXPORT_FPS)));
  const frames: RgbaPlane[] = [];
  for (let i = 0; i < frameCount; i++) {
    if (signal?.aborted) throw new Error('Saving cancelled.');
    const phase = phaseForFrame(i, frameCount, options.loop);
    frames.push(film.renderAt(phase));
  }

  const modes: Mode[] = ['mp4', 'webm', 'gif'];
  let lastError: unknown;
  for (const mode of modes) {
    if (signal?.aborted) throw new Error('Saving cancelled.');
    try {
      let blob: Blob;
      if (mode !== 'gif') {
        // OffscreenCanvas has no captureStream: use an HTMLCanvasElement for recording.
        const htmlCanvas = document.createElement('canvas');
        htmlCanvas.width = width;
        htmlCanvas.height = height;
        blob = await saveAsMp4Webm(htmlCanvas, mode, frames, width, height, options, signal);
      } else {
        blob = saveAsGif(frames, width, height, options, signal);
      }
      const blobUrl = URL.createObjectURL(blob);
      const duration = Math.max(1, frames.length / (mode === 'gif' ? GIF_FPS : EXPORT_FPS) / Math.max(0.1, options.speed));
      return { mode, blob, blobUrl, width, height, duration };
    } catch (error) {
      lastError = error;
      if (signal?.aborted) throw error;
      continue;
    }
  }

  throw new Error(`Could not save the living picture: ${errorText(lastError)}`);
}
