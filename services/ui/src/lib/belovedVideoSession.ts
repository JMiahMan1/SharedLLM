/**
 * In-memory session store for the Private Gallery AI video/GIF studio and
 * navigation spot across vault lock/unlock cycles.
 *
 * Switching browser tabs locks a private chat by default (`Lock after: when I
 * leave`), which unmounts BelovedPage, PrivateChatThread, PrivateGallery, and
 * BelovedVideoStudio. Keeping the studio state and in-flight generation handle
 * in memory (never in localStorage or sessionStorage, and wiped on sign-out via
 * `lockAll`) means:
 * - Zero decrypted image bytes are kept while locked (only encrypted blob refs).
 * - An in-flight AI video generation keeps running while the tab is hidden.
 * - Unlocking lands the person right back in Private Gallery -> Video Studio
 *   with their chosen photos, order, prompt, progress, or finished preview.
 */
import { useSyncExternalStore } from 'react';
import { api, type VideoJobResult } from '../services/api';
import { fromBase64 } from './privateChatCrypto';
import { readClip } from './privateVideoMedia';

export type BelovedVideoMode = 'reference' | 'keyframes';
export type BelovedVideoOutputFormat = 'video' | 'gif';
export type BelovedVideoFinish = 'standard' | 'smooth' | 'tender';

/** Reference to an encrypted photo blob in the private chat (never plaintext bytes). */
export interface BelovedVideoPhotoRef {
  id: number;
  blob: string;
  mime: string;
  name: string;
}

/** The finished clip, ready for storage by the caller. */
export interface BelovedVideoResult {
  kind: 'video' | 'gif';
  blob: Blob;
  mime: string;
  hasAudio?: boolean;
  duration?: number;
  width?: number;
  height?: number;
  /** A JPEG frame, for video clips. */
  poster?: Uint8Array<ArrayBuffer>;
}

export interface BelovedVideoDirection {
  label: string;
  prompt: string;
}

export interface BelovedVideoSessionSnapshot {
  open: boolean;
  photoRefs: BelovedVideoPhotoRef[];
  sequence: number[];
  mode: BelovedVideoMode;
  outputFormat: BelovedVideoOutputFormat;
  finish: BelovedVideoFinish;
  prompt: string;
  withAudio: boolean;
  audioPrompt: string;
  duration: number;
  durationReason: string;
  directions: BelovedVideoDirection[];
  saveToGallery: boolean;
  sendToChat: boolean;
  generating: boolean;
  problem: string;
  result: BelovedVideoResult | null;
}

interface InternalSession extends BelovedVideoSessionSnapshot {
  controller: AbortController | null;
  runSeq: number;
}

const sessions = new Map<string, InternalSession>();
const snapshots = new Map<string, BelovedVideoSessionSnapshot>();
const listeners = new Set<() => void>();

/** Remembered UI spot per chat token across lock/unlock (in-memory only). */
const galleryOpenSpot = new Map<string, boolean>();
const belovedTabSpot = new Map<string, string>();

function emit(): void {
  for (const fn of listeners) fn();
}

function publish(token: string, next: InternalSession): void {
  sessions.set(token, next);
  snapshots.set(token, {
    open: next.open,
    photoRefs: next.photoRefs,
    sequence: next.sequence,
    mode: next.mode,
    outputFormat: next.outputFormat,
    finish: next.finish,
    prompt: next.prompt,
    withAudio: next.withAudio,
    audioPrompt: next.audioPrompt,
    duration: next.duration,
    durationReason: next.durationReason,
    directions: next.directions,
    saveToGallery: next.saveToGallery,
    sendToChat: next.sendToChat,
    generating: next.generating,
    problem: next.problem,
    result: next.result,
  });
  emit();
}

export function subscribeBelovedVideoSession(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getVideoSession(token: string | undefined): BelovedVideoSessionSnapshot | null {
  if (!token) return null;
  return snapshots.get(token) ?? null;
}

export function hasOpenVideoSession(token: string | undefined): boolean {
  return Boolean(getVideoSession(token)?.open);
}

export function useBelovedVideoSession(token: string | undefined): BelovedVideoSessionSnapshot | null {
  return useSyncExternalStore(
    subscribeBelovedVideoSession,
    () => getVideoSession(token),
    () => null,
  );
}

export function openVideoSession(token: string, photoRefs: BelovedVideoPhotoRef[]): void {
  const prev = sessions.get(token);
  prev?.controller?.abort();
  const refs = photoRefs.map((ref, idx) => ({ ...ref, id: ref.id ?? idx }));
  publish(token, {
    open: true,
    photoRefs: refs,
    sequence: refs.map((ref) => ref.id),
    mode: 'reference',
    outputFormat: 'video',
    finish: 'smooth',
    prompt: '',
    withAudio: false,
    audioPrompt: '',
    duration: 5,
    durationReason: '',
    directions: [],
    saveToGallery: false,
    sendToChat: false,
    generating: false,
    problem: '',
    result: null,
    controller: null,
    runSeq: (prev?.runSeq ?? 0) + 1,
  });
}

export function updateVideoSession(
  token: string,
  patch: Partial<Pick<
    BelovedVideoSessionSnapshot,
    | 'mode'
    | 'outputFormat'
    | 'finish'
    | 'prompt'
    | 'withAudio'
    | 'audioPrompt'
    | 'duration'
    | 'durationReason'
    | 'directions'
    | 'saveToGallery'
    | 'sendToChat'
    | 'problem'
    | 'result'
  >>,
): void {
  const current = sessions.get(token);
  if (!current) return;
  publish(token, { ...current, ...patch });
}

export function moveVideoPhoto(token: string, from: number, to: number): void {
  const current = sessions.get(token);
  if (!current) return;
  if (to < 0 || to >= current.sequence.length || from === to) return;
  const nextSeq = [...current.sequence];
  nextSeq.splice(to, 0, ...nextSeq.splice(from, 1));
  publish(token, { ...current, sequence: nextSeq });
}

export function removeVideoPhoto(token: string, id: number): void {
  const current = sessions.get(token);
  if (!current) return;
  const nextRefs = current.photoRefs.filter((ref) => ref.id !== id);
  if (!nextRefs.length) return;
  const nextMode: BelovedVideoMode = current.mode === 'keyframes' && nextRefs.length < 2 ? 'reference' : current.mode;
  const nextSeq = current.sequence.filter((at) => at !== id);
  publish(token, { ...current, photoRefs: nextRefs, sequence: nextSeq, mode: nextMode });
}

export async function startVideoGeneration(
  token: string,
  payload: Parameters<typeof api.createVideoJob>[0],
  options: { outputFormat: BelovedVideoOutputFormat; withAudio: boolean },
): Promise<void> {
  const current = sessions.get(token);
  if (!current || current.generating) return;

  const controller = new AbortController();
  const runSeq = current.runSeq + 1;
  publish(token, {
    ...current,
    generating: true,
    problem: '',
    saveToGallery: false,
    sendToChat: false,
    controller,
    runSeq,
  });

  try {
    const job: VideoJobResult = await api.createVideoJob(payload, { signal: controller.signal });
    const latest = sessions.get(token);
    if (controller.signal.aborted || !latest || latest.runSeq !== runSeq) return;
    if (job.status !== 'SUCCESS' || !job.data?.[0]?.b64_json) {
      publish(token, {
        ...latest,
        generating: false,
        controller: null,
        problem: job.message || 'The clip could not be made.',
      });
      return;
    }
    const bytes = fromBase64(job.data[0].b64_json);
    const mime = job.mime || (options.outputFormat === 'gif' ? 'image/gif' : 'video/mp4');
    const blob = new Blob([bytes], { type: mime });
    let result: BelovedVideoResult;
    if (options.outputFormat === 'video') {
      const facts = await readClip(blob);
      result = {
        kind: 'video',
        blob,
        mime,
        hasAudio: options.withAudio,
        duration: facts.duration,
        width: facts.width,
        height: facts.height,
        poster: facts.poster,
      };
    } else {
      result = { kind: 'gif', blob, mime };
    }
    const afterClip = sessions.get(token);
    if (controller.signal.aborted || !afterClip || afterClip.runSeq !== runSeq) return;
    publish(token, {
      ...afterClip,
      generating: false,
      controller: null,
      result,
    });
  } catch (error) {
    const latest = sessions.get(token);
    if (!latest || latest.runSeq !== runSeq) return;
    publish(token, {
      ...latest,
      generating: false,
      controller: null,
      problem: controller.signal.aborted
        ? latest.problem
        : (error instanceof Error ? error.message : 'The clip could not be made.'),
    });
  }
}

export function stopVideoGeneration(token: string): void {
  const current = sessions.get(token);
  if (!current) return;
  current.controller?.abort();
  publish(token, { ...current, generating: false, controller: null });
}

export function clearVideoSession(token: string): void {
  const current = sessions.get(token);
  if (current) {
    current.controller?.abort();
    sessions.delete(token);
    snapshots.delete(token);
    emit();
  }
}

export function setGallerySpotOpen(token: string, open: boolean): void {
  if (open) galleryOpenSpot.set(token, true);
  else galleryOpenSpot.delete(token);
}

export function isGallerySpotOpen(token: string): boolean {
  return Boolean(galleryOpenSpot.get(token) || hasOpenVideoSession(token));
}

export function setBelovedTabSpot(token: string, tab: string): void {
  belovedTabSpot.set(token, tab);
}

export function getBelovedTabSpot(token: string): string | null {
  return belovedTabSpot.get(token) ?? null;
}

/** Wipe all video sessions and navigation spots (called on sign-out via lockAll). */
export function clearAllVideoSessions(): void {
  for (const session of sessions.values()) {
    session.controller?.abort();
  }
  const hadAny = sessions.size > 0;
  sessions.clear();
  snapshots.clear();
  galleryOpenSpot.clear();
  belovedTabSpot.clear();
  if (hadAny) emit();
}
