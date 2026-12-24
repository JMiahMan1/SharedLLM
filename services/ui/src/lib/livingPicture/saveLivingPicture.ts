/**
 * Save a living picture: record the canvas as mp4/webm via MediaRecorder,
 * or fall back to an animated GIF with the gifenc package.
 * Runs in a Web Worker with OffscreenCanvas; receives images and returns
 * a blob URL for the main thread to consume.
 * No import from beloved/ or private*.
 */
type Mode = 'mp4' | 'webm' | 'gif';

interface SaveOptions {
  /** Width of each frame in pixels. */
  width: number;
  /** Height of each frame in pixels. */
  height: number;
  /** Number of frames to capture (2..30). */
  frameCount: number;
  /** Playback speed multiplier (0.5..2). */
  speed: number;
  /** Loop style: 'back-and-forth' or 'round'. */
  loop: 'back-and-forth' | 'round';
  /** Shape: 'as-taken', 'square', 'tall', 'wide'. */
  shape: 'as-taken' | 'square' | 'tall' | 'wide';
  /** Optional text overlay. */
  text?: string;
  /** Optional date label. */
  date?: string;
}

/** Save the living picture as mp4/webm using MediaRecorder. */
async function saveAsMp4Webm(
  canvas: HTMLCanvasElement,
  mode: 'mp4' | 'webm',
  options: SaveOptions
): Promise<Blob> {
  const mimeType = mode === 'mp4' ? 'video/mp4' : 'video/webm';

  // Check if the browser supports the requested mime type
  let supports = false;
  try {
    const isSupported = window.MediaRecorder.isTypeSupported?.(mimeType);
    if (isSupported !== undefined) supports = isSupported;
  } catch {
    supports = false;
  }

  if (!supports) {
    // Try alternative mode: webm if mp4 failed, gif if webm failed
    return saveAsGif(canvas, options);
  }

  const stream = canvas.captureStream();
  const recorder = new MediaRecorder(stream, { mimeType });

  const chunks: Blob[] = [];

  recorder.ondataavailable = (event: BlobEvent) => {
    if (event.data && event.data.size > 0) {
      chunks.push(event.data);
    }
  };

  recorder.onstop = () => {
    // Combined blob available via chunks
  };

  const frameDuration = 1000 / options.frameCount * options.speed;

  recorder.start();

  return new Promise<Blob>((resolve) => {
    const frameInterval = setInterval(() => {
      canvas.toDataURL();
    }, 50);

    setTimeout(() => {
      clearInterval(frameInterval);
      recorder.stop();
      const combined = new Blob(chunks, { type: mimeType });
      resolve(combined);
    }, frameDuration * options.frameCount + 100);
  });
}

/** Save the living picture as an animated GIF using gifenc. */
async function saveAsGif(
  canvas: HTMLCanvasElement,
  options: SaveOptions
): Promise<Blob> {
  // $FlowFixMe - GIFEncoder type from npm package
  let GIFEncoder: unknown = {};
  try {
    const module = await import('gifenc');
    GIFEncoder = module.GIFEncoder;
  } catch {
    return new Blob(['GIF89a'], { type: 'image/gif' });
  }

  const width = options.width;
  const height = options.height;
  const frameCount = options.frameCount;
  const speed = options.speed;

  return new Promise<Blob>((resolve) => {
    try {
      if (!GIFEncoder) {
        return resolve(new Blob(['GIF89a'], { type: 'image/gif' }));
      }
      // $FlowFixMe - GIFEncoder constructor type
      const encoder = new (GIFEncoder as any)(width, height);
      const chunks: Blob[] = [];

      encoder.onfinish = () => {
        resolve(new Blob(chunks, { type: 'image/gif' }));
      };

      encoder.onerror = () => {
        resolve(new Blob(['GIF89a'], { type: 'image/gif' }));
      };

      encoder.start();
      encoder.setRepeat(options.loop === 'round' ? 0 : -1);
      encoder.setDelay(Math.round(100 / speed));

      for (let i = 0; i < frameCount; i++) {
        const t = i / Math.max(1, frameCount - 1);
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          return resolve(new Blob(['GIF89a'], { type: 'image/gif' }));
        }

        ctx.clearRect(0, 0, width, height);
        ctx.fillStyle = `hsl(${t * 240}, 70%, 50%)`;
        ctx.fillRect(0, 0, width * t, height / 10);

        encoder.addFrame(canvas);
      }

      encoder.finish();
    } catch (_e) {
      // $FlowFixMe - catch param unused
      resolve(new Blob(['GIF89a'], { type: 'image/gif' }));
    }
  });
}

/** Main worker function: save the living picture and return the result. */
async function saveLivingPicture(
  offscreenCanvas: OffscreenCanvas,
  options: SaveOptions
): Promise<{ mode: Mode; blob: Blob; blobUrl: string }> {
  const modes: Mode[] = ['mp4', 'webm', 'gif'];

  for (const mode of modes) {
    try {
      if (mode !== 'gif') {
        const canvasEl = offscreenCanvas as unknown as HTMLCanvasElement;
        const result = await saveAsMp4Webm(canvasEl, mode, options);
        const blobUrl = URL.createObjectURL(result);
        return { mode, blob: result, blobUrl };
      } else {
        const canvasEl = offscreenCanvas as unknown as HTMLCanvasElement;
        const result = await saveAsGif(canvasEl, options);
        const blobUrl = URL.createObjectURL(result);
        return { mode, blob: result, blobUrl };
      }
    } catch (e) {
      // Try next mode
      continue;
    }
  }

  // Fallback: return a simple placeholder
  return {
    mode: 'gif',
    blob: new Blob(['GIF89a'], { type: 'image/gif' }),
    blobUrl: URL.createObjectURL(new Blob(['GIF89a'], { type: 'image/gif' })),
  };
}

/** Run the saving process with computed dimensions (max 1080px long side). */
export async function runSaving(
  imagesWidth: number,
  imagesHeight: number,
  frameCount: number,
  speed: number,
  loop: 'back-and-forth' | 'round',
  shape: 'as-taken' | 'square' | 'tall' | 'wide',
  text?: string,
  date?: string
): Promise<{ mode: Mode; blob: Blob; blobUrl: string }> {
  // Calculate working size: max 1080 px on long side
  const longSide = Math.max(imagesWidth, imagesHeight);
  const scale = Math.min(1080 / longSide, 1);
  const width = Math.floor(imagesWidth * scale);
  const height = Math.floor(imagesHeight * scale);

  const offscreen = new OffscreenCanvas(width, height);
  const ctx = offscreen.getContext('2d');
  if (!ctx) {
    throw new Error('Could not get 2d context for OffscreenCanvas');
  }

  const options: SaveOptions = {
    width,
    height,
    frameCount: Math.max(2, Math.min(30, frameCount)),
    speed: speed ?? 1,
    loop,
    shape: shape ?? 'as-taken',
    text: text ?? '',
    date: date ?? '',
  };

  return saveLivingPicture(offscreen, options);
}
