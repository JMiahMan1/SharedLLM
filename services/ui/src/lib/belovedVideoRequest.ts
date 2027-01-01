/**
 * Beloved clip request preflight shared by the studio and its tests.
 *
 * The UI must never send a setting the gateway will reject. This module fills
 * safe frame count and size defaults from the chosen photo, then mirrors the
 * gateway's validation with friendly, specific messages before any request.
 */

export type BelovedVideoRequestPayload = {
  mode: 'reference' | 'keyframes';
  prompt: string;
  ref_images?: string[];
  start_image?: string;
  keyframes?: string[];
  output_format?: 'video' | 'gif';
  duration_seconds?: number;
  frames?: number;
  size?: string;
  width?: number;
  height?: number;
  audio_prompt?: string;
  with_audio?: boolean;
  ephemeral?: boolean;
  model?: string;
  face_profiles?: string[][];
  finish?: 'standard' | 'smooth' | 'tender';
  quality?: 'draft' | 'high';
  lora?: string[];
  request_id?: string;
};

export const VIDEO_DEFAULT_FPS = 24;
export const VIDEO_DEFAULT_FRAME_COUNT = 49;
export const VIDEO_PIXEL_FRAME_BUDGET = 50_000_000;
export const VIDEO_MAX_ADDONS = 3;
export const VIDEO_MIN_SECONDS = 1;
export const VIDEO_MAX_SECONDS = 10;

export type PreflightResult =
  | { ok: true; payload: BelovedVideoRequestPayload }
  | { ok: false; message: string };

/** LTX wants 8k+1 frames; derived clip lengths never exceed the 480-frame API cap. */
export function snapVideoFrames(durationSeconds: number): number {
  const raw = Math.max(1, Math.round(durationSeconds * VIDEO_DEFAULT_FPS) + 1);
  const snapped = Math.max(17, Math.round((raw - 1) / 8) * 8 + 1);
  return Math.min(480, snapped);
}

/** Read width/height from a PNG or JPEG data URL without loading the image. */
export function imageAspectFromDataUrl(url: string | undefined): number | null {
  if (!url || !url.startsWith('data:image/') || typeof atob !== 'function') return null;
  const comma = url.indexOf(',');
  if (comma < 0) return null;
  const header = url.slice(0, comma).toLowerCase();
  const binary = header.includes(';base64') ? atob(url.slice(comma + 1).split(/\s/)[0] || '') : url.slice(comma + 1);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i) & 0xff;
  const view = new DataView(bytes.buffer);
  // PNG: 8-byte signature then IHDR width/height at bytes 16..24.
  if (bytes.length >= 24 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
    const width = view.getUint32(16, false);
    const height = view.getUint32(20, false);
    return width > 0 && height > 0 ? width / height : null;
  }
  // JPEG: walk segments until a start-of-frame marker (0xFFC0..0xFFC3 etc.).
  if (bytes.length >= 4 && bytes[0] === 0xff && bytes[1] === 0xd8) {
    let offset = 2;
    while (offset + 8 < bytes.length) {
      if (bytes[offset] !== 0xff) {
        offset += 1;
        continue;
      }
      const marker = bytes[offset + 1];
      if (marker === 0xd8 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
        offset += 2;
        continue;
      }
      if (marker === 0xd9 || marker === 0xda) break;
      const length = view.getUint16(offset + 2, false);
      if (length < 2) break;
      if (
        (marker >= 0xc0 && marker <= 0xc3) ||
        (marker >= 0xc5 && marker <= 0xc7) ||
        (marker >= 0xc9 && marker <= 0xcb) ||
        (marker >= 0xcd && marker <= 0xcf)
      ) {
        const height = view.getUint16(offset + 5, false);
        const width = view.getUint16(offset + 7, false);
        return width > 0 && height > 0 ? width / height : null;
      }
      offset += 2 + length;
    }
  }
  return null;
}

/** Largest multiple-of-8 size that carries this many frames inside the GPU budget. */
export function safeVideoSize(photoAspect: number | null | undefined, frames: number): string {
  const aspect = photoAspect && Number.isFinite(photoAspect) && photoAspect > 0 ? photoAspect : 768 / 512;
  const safeFrames = Math.max(1, frames);
  const targetArea = Math.floor((VIDEO_PIXEL_FRAME_BUDGET * 0.96) / safeFrames);
  let height = Math.sqrt(targetArea / aspect);
  let width = height * aspect;
  const longSide = Math.max(width, height);
  if (longSide > 768) {
    const scale = 768 / longSide;
    width *= scale;
    height *= scale;
  }
  const floor8 = (value: number) => Math.max(128, Math.min(2048, Math.floor(value / 8) * 8));
  width = floor8(width);
  height = floor8(height);
  while (width * height * safeFrames > VIDEO_PIXEL_FRAME_BUDGET && (width > 128 || height > 128)) {
    if (width >= height && width > 128) width -= 8;
    else if (height > 128) height -= 8;
    else break;
  }
  return `${width}x${height}`;
}

function firstPhotoUrl(payload: BelovedVideoRequestPayload): string | undefined {
  return payload.start_image || payload.ref_images?.[0] || payload.keyframes?.[0];
}

/** Fill safe render dimensions and reject anything the gateway would reject. */
export function prepareVideoRequest(input: BelovedVideoRequestPayload): PreflightResult {
  const payload: BelovedVideoRequestPayload = { ...input };
  const mode = payload.mode;
  if (mode !== 'reference' && mode !== 'keyframes') {
    return { ok: false, message: 'Choose how to use the photo: start from it or stitch between photos.' };
  }
  const prompt = typeof payload.prompt === 'string' ? payload.prompt.trim() : '';
  if (!prompt) return { ok: false, message: 'Write a few words about the moment you want to see.' };
  payload.prompt = prompt;

  const outputFormat = payload.output_format ?? 'video';
  if (outputFormat !== 'video' && outputFormat !== 'gif') {
    return { ok: false, message: 'Choose Short Video or GIF.' };
  }
  payload.output_format = outputFormat;
  if (payload.finish !== undefined && !['standard', 'smooth', 'tender'].includes(payload.finish)) {
    return { ok: false, message: 'Choose a finish: Standard, Smooth, or Tender.' };
  }
  if (payload.quality !== undefined && payload.quality !== 'draft' && payload.quality !== 'high') {
    return { ok: false, message: 'Choose draft or high quality.' };
  }

  const faces = payload.face_profiles;
  if (!Array.isArray(faces) || faces.length !== 2 || faces.some((group) => !Array.isArray(group) || group.length < 1 || group.length > 4)) {
    return { ok: false, message: 'Open both saved face profiles (up to four photos each) before making a clip.' };
  }

  const refs = payload.ref_images ?? [];
  const keyframes = payload.keyframes ?? [];
  if (mode === 'reference') {
    if (payload.start_image && refs.length > 0) {
      return { ok: false, message: 'Use the exact photo or reimagine it, not both at once.' };
    }
    if (!payload.start_image && refs.length === 0) {
      return { ok: false, message: 'Choose at least one photo before making a clip.' };
    }
    if (keyframes.length > 0) return { ok: false, message: 'Stitch mode is only for two or more ordered photos.' };
  } else {
    if (payload.start_image) return { ok: false, message: 'Start-from-photo is only for a single chosen photo.' };
    if (refs.length > 0) return { ok: false, message: 'Stitch mode uses the ordered photos instead of references.' };
    if (keyframes.length < 2) return { ok: false, message: 'Choose at least two photos to stitch a motion between them.' };
  }

  const duration = payload.duration_seconds;
  if (duration !== undefined && (typeof duration !== 'number' || !Number.isFinite(duration) || duration < VIDEO_MIN_SECONDS || duration > VIDEO_MAX_SECONDS)) {
    return { ok: false, message: `Clip length must be between ${VIDEO_MIN_SECONDS} and ${VIDEO_MAX_SECONDS} seconds.` };
  }
  const frames = payload.frames ?? snapVideoFrames(duration ?? VIDEO_DEFAULT_FRAME_COUNT / VIDEO_DEFAULT_FPS);
  if (!Number.isInteger(frames) || frames < 1 || frames > 480) {
    return { ok: false, message: 'Clip length must be between 1 and 10 seconds.' };
  }
  payload.frames = frames;
  if (duration !== undefined) payload.duration_seconds = duration;

  let size = payload.size;
  if (payload.width !== undefined || payload.height !== undefined) {
    if (payload.size || !Number.isInteger(payload.width) || !Number.isInteger(payload.height)) {
      return { ok: false, message: 'The clip size is not valid.' };
    }
    size = `${payload.width}x${payload.height}`;
    delete payload.width;
    delete payload.height;
  }
  if (!size) size = safeVideoSize(imageAspectFromDataUrl(firstPhotoUrl(payload)), frames);
  const sizeMatch = /^(\d{2,4})x(\d{2,4})$/.exec(size.toLowerCase());
  if (!sizeMatch) return { ok: false, message: 'The clip size is not valid.' };
  const width = Number(sizeMatch[1]);
  const height = Number(sizeMatch[2]);
  if (width < 128 || height < 128 || width > 2048 || height > 2048 || width % 8 !== 0 || height % 8 !== 0) {
    return { ok: false, message: 'The clip size must use multiples of 8 between 128 and 2048.' };
  }
  if (frames * width * height > VIDEO_PIXEL_FRAME_BUDGET) {
    return { ok: false, message: `This clip is too long for the local video hardware at ${size}. Choose a shorter length.` };
  }
  payload.size = `${width}x${height}`;

  if (outputFormat === 'gif' && (payload.with_audio || payload.audio_prompt)) {
    return { ok: false, message: 'Audio is only available for Short Video, not GIF.' };
  }
  if (payload.audio_prompt && !payload.with_audio) {
    delete payload.audio_prompt;
  }
  if (payload.lora !== undefined) {
    if (!Array.isArray(payload.lora) || payload.lora.length > VIDEO_MAX_ADDONS || new Set(payload.lora).size !== payload.lora.length || payload.lora.some((name) => typeof name !== 'string' || !name.trim())) {
      return { ok: false, message: `Choose up to ${VIDEO_MAX_ADDONS} live add-ons for one clip.` };
    }
  }
  return { ok: true, payload };
}
