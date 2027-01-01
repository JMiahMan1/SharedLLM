/**
 * Session store for the Private Gallery AI video/GIF studio and navigation spot.
 *
 * Form state and navigation spots are kept in memory for the current page, with
 * a small non-media backup in browser storage so a reload or sign-in returns to
 * the same Beloved place and the generation screen does not disappear. Only the
 * active job id is kept in local storage; decrypted pictures and finished clips
 * stay in memory and are released when the vault locks or the tab closes.
 */
import { useSyncExternalStore } from 'react';
import { api, waitForVideoJob, type VideoJobResult } from '../services/api';
import { fromBase64 } from './privateChatCrypto';
import { readClip } from './privateVideoMedia';

export type BelovedVideoMode = 'reference' | 'keyframes';
export type BelovedVideoOutputFormat = 'video' | 'gif';
export type BelovedVideoFinish = 'standard' | 'smooth' | 'tender';
export type BelovedVideoRomanceLevel = 1 | 2 | 3 | 4 | 5 | 6;
/** Whose story the scene holds: follow the opening photo, or force one/both. */
export type BelovedVideoCast = 'auto' | 'couple' | 'solo1' | 'solo2';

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

/** A live-catalog video add-on selected for the current scene. */
export interface BelovedVideoAddon {
  name: string;
  label: string;
  about?: string;
  strength?: number | null;
  words?: string;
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
  addons: BelovedVideoAddon[];
  warnings: string[];
  saveToGallery: boolean;
  sendToChat: boolean;
  generating: boolean;
  problem: string;
  result: BelovedVideoResult | null;
}

interface InternalSession extends BelovedVideoSessionSnapshot {
  controller: AbortController | null;
  runSeq: number;
  jobId: string | null;
}

interface PersistedPlace {
  galleryOpen?: boolean;
  tab?: string;
  studioOpen?: boolean;
}

interface PersistedJob {
  jobId: string;
  outputFormat: BelovedVideoOutputFormat;
  withAudio: boolean;
  startedAt: number;
}

const sessions = new Map<string, InternalSession>();
const snapshots = new Map<string, BelovedVideoSessionSnapshot>();
const listeners = new Set<() => void>();

/** Remembered UI spot per chat token for this page. */
const galleryOpenSpot = new Map<string, boolean>();
const belovedTabSpot = new Map<string, string>();

const PLACE_KEY = 'jarvis_beloved_place_v1';
const ACTIVE_JOB_KEY = 'jarvis_beloved_video_job_v1';
const SESSION_KEY = 'jarvis_beloved_video_session_v1';
const JOB_TTL_MS = 60 * 60 * 1000;

function tokenTag(token: string): string {
  let hash = 2166136261;
  for (let i = 0; i < token.length; i += 1) {
    hash ^= token.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(36);
}

function localStore(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null;
  } catch {
    return null;
  }
}

function sessionStore(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

function readMap(storage: Storage | null, key: string): Record<string, unknown> {
  if (!storage) return {};
  try {
    const raw = storage.getItem(key);
    const parsed = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : {};
  } catch {
    return {};
  }
}

function writeMap(storage: Storage | null, key: string, map: Record<string, unknown>): void {
  if (!storage) return;
  try {
    if (Object.keys(map).length === 0) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify(map));
  } catch {
    // Private mode or a full quota: the in-memory session still works.
  }
}

function readPlace(token: string): PersistedPlace {
  const value = readMap(localStore(), PLACE_KEY)[tokenTag(token)];
  return value && typeof value === 'object' ? (value as PersistedPlace) : {};
}

function patchPlace(token: string, patch: Partial<PersistedPlace>): void {
  const storage = localStore();
  const map = readMap(storage, PLACE_KEY);
  const tag = tokenTag(token);
  const current = map[tag] && typeof map[tag] === 'object' ? (map[tag] as PersistedPlace) : {};
  const next: PersistedPlace = { ...current, ...patch };
  if (next.galleryOpen === undefined) delete next.galleryOpen;
  if (next.tab === undefined) delete next.tab;
  if (next.studioOpen === undefined) delete next.studioOpen;
  if (Object.keys(next).length === 0) delete map[tag];
  else map[tag] = next;
  writeMap(storage, PLACE_KEY, map);
}

function clearActiveJob(token: string): void {
  const storage = localStore();
  const map = readMap(storage, ACTIVE_JOB_KEY);
  const tag = tokenTag(token);
  if (tag in map) {
    delete map[tag];
    writeMap(storage, ACTIVE_JOB_KEY, map);
  }
}

function readActiveJob(token: string): PersistedJob | null {
  const value = readMap(localStore(), ACTIVE_JOB_KEY)[tokenTag(token)];
  if (!value || typeof value !== 'object') return null;
  const job = value as Partial<PersistedJob>;
  if (typeof job.jobId !== 'string' || !job.jobId) return null;
  if (typeof job.startedAt !== 'number' || Date.now() - job.startedAt > JOB_TTL_MS) {
    clearActiveJob(token);
    return null;
  }
  return {
    jobId: job.jobId,
    outputFormat: job.outputFormat === 'gif' ? 'gif' : 'video',
    withAudio: Boolean(job.withAudio),
    startedAt: job.startedAt,
  };
}

function persistActiveJobRecord(token: string, record: PersistedJob): void {
  const storage = localStore();
  const map = readMap(storage, ACTIVE_JOB_KEY);
  map[tokenTag(token)] = record;
  writeMap(storage, ACTIVE_JOB_KEY, map);
}

function persistActiveJob(token: string, job: Omit<PersistedJob, 'startedAt'>): PersistedJob {
  const record = { ...job, startedAt: Date.now() };
  persistActiveJobRecord(token, record);
  return record;
}

function serverJob(record: PersistedJob) {
  return {
    job_id: record.jobId,
    output_format: record.outputFormat,
    with_audio: record.withAudio,
    started_at: Math.floor(record.startedAt / 1000),
  };
}

function syncUiState(
  token: string,
  patch: {
    tab?: string | null;
    gallery_open?: boolean;
    studio_open?: boolean;
    active_job?: ReturnType<typeof serverJob> | null;
  },
): void {
  const sync = (api as unknown as {
    setBelovedUiState?: (chatToken: string, state: typeof patch) => Promise<unknown>;
  }).setBelovedUiState;
  if (typeof sync !== 'function') return;
  void sync.call(api, token, patch).catch(() => {
    // Offline or on an older gateway: local persistence still holds the screen.
  });
}

function persistSnapshot(token: string, next: InternalSession): void {
  const storage = sessionStore();
  const map = readMap(storage, SESSION_KEY);
  map[tokenTag(token)] = {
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
    addons: next.addons,
    warnings: next.warnings,
    saveToGallery: next.saveToGallery,
    sendToChat: next.sendToChat,
  };
  writeMap(storage, SESSION_KEY, map);
}

function dropSnapshot(token: string): void {
  const storage = sessionStore();
  const map = readMap(storage, SESSION_KEY);
  const tag = tokenTag(token);
  if (tag in map) {
    delete map[tag];
    writeMap(storage, SESSION_KEY, map);
  }
}

function clearPersistedEverything(): void {
  try {
    localStore()?.removeItem(PLACE_KEY);
    localStore()?.removeItem(ACTIVE_JOB_KEY);
    sessionStore()?.removeItem(SESSION_KEY);
  } catch {
    // Nothing else can be cleared in a private window.
  }
}

function snapshotOf(next: InternalSession): BelovedVideoSessionSnapshot {
  return {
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
    addons: next.addons,
    warnings: next.warnings,
    saveToGallery: next.saveToGallery,
    sendToChat: next.sendToChat,
    generating: next.generating,
    problem: next.problem,
    result: next.result,
  };
}

function emit(): void {
  for (const fn of listeners) fn();
}

function publish(token: string, next: InternalSession): void {
  sessions.set(token, next);
  snapshots.set(token, snapshotOf(next));
  persistSnapshot(token, next);
  emit();
}

function restoreSession(token: string): InternalSession | null {
  const existing = sessions.get(token);
  if (existing) return existing;
  const storedRaw = readMap(sessionStore(), SESSION_KEY)[tokenTag(token)];
  const stored = storedRaw && typeof storedRaw === 'object' ? (storedRaw as Record<string, unknown>) : null;
  const job = readActiveJob(token);
  const place = readPlace(token);
  if (!stored && !job && !place.studioOpen) return null;

  const rawRefs = Array.isArray(stored?.photoRefs) ? stored.photoRefs : [];
  const photoRefs: BelovedVideoPhotoRef[] = rawRefs
    .filter((ref): ref is Record<string, unknown> => Boolean(ref && typeof ref === 'object'))
    .filter((ref) => typeof ref.id === 'number' && typeof ref.blob === 'string')
    .map((ref) => ({
      id: ref.id as number,
      blob: ref.blob as string,
      mime: typeof ref.mime === 'string' ? ref.mime : 'image/jpeg',
      name: typeof ref.name === 'string' ? ref.name : 'photo',
    }));
  const ids = new Set(photoRefs.map((ref) => ref.id));
  const rawSequence = Array.isArray(stored?.sequence)
    ? stored.sequence.filter((value): value is number => typeof value === 'number' && ids.has(value))
    : [];
  const sequence = rawSequence.length > 0 ? rawSequence : photoRefs.map((ref) => ref.id);
  const mode: BelovedVideoMode = stored?.mode === 'keyframes' && photoRefs.length >= 2 ? 'keyframes' : 'reference';
  const outputFormat: BelovedVideoOutputFormat =
    (job?.outputFormat ?? (stored?.outputFormat === 'gif' ? 'gif' : 'video')) === 'gif' ? 'gif' : 'video';
  const finish: BelovedVideoFinish =
    stored?.finish === 'standard' || stored?.finish === 'tender' || stored?.finish === 'smooth'
      ? stored.finish
      : 'smooth';
  const directions = Array.isArray(stored?.directions)
    ? (stored.directions as BelovedVideoDirection[]).filter(
        (item) => item && typeof item.label === 'string' && typeof item.prompt === 'string',
      )
    : [];
  const addons = Array.isArray(stored?.addons)
    ? (stored.addons as BelovedVideoAddon[]).filter(
        (item) => item && typeof item.name === 'string' && typeof item.label === 'string',
      )
    : [];
  const warnings = Array.isArray(stored?.warnings)
    ? stored.warnings.filter((item): item is string => typeof item === 'string')
    : [];

  const session: InternalSession = {
    open: Boolean(stored?.open) || Boolean(job) || Boolean(place.studioOpen),
    photoRefs,
    sequence,
    mode,
    outputFormat,
    finish,
    prompt: typeof stored?.prompt === 'string' ? stored.prompt : '',
    withAudio: Boolean(job?.withAudio ?? stored?.withAudio ?? false),
    audioPrompt: typeof stored?.audioPrompt === 'string' ? stored.audioPrompt : '',
    duration: typeof stored?.duration === 'number' ? stored.duration : 5,
    durationReason: typeof stored?.durationReason === 'string' ? stored.durationReason : '',
    directions,
    addons,
    warnings,
    saveToGallery: Boolean(stored?.saveToGallery),
    sendToChat: Boolean(stored?.sendToChat),
    generating: Boolean(job),
    problem: '',
    result: null,
    controller: null,
    runSeq: 1,
    jobId: job?.jobId ?? null,
  };
  sessions.set(token, session);
  snapshots.set(token, snapshotOf(session));
  return session;
}

export function subscribeBelovedVideoSession(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getVideoSession(token: string | undefined): BelovedVideoSessionSnapshot | null {
  if (!token) return null;
  if (!snapshots.has(token)) restoreSession(token);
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
  const prev = sessions.get(token) ?? restoreSession(token) ?? undefined;
  prev?.controller?.abort();
  clearActiveJob(token);
  patchPlace(token, { studioOpen: true });
  syncUiState(token, { studio_open: true, active_job: null });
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
    addons: [],
    warnings: [],
    saveToGallery: false,
    sendToChat: false,
    generating: false,
    problem: '',
    result: null,
    controller: null,
    runSeq: (prev?.runSeq ?? 0) + 1,
    jobId: null,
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
    | 'addons'
    | 'warnings'
    | 'saveToGallery'
    | 'sendToChat'
    | 'problem'
    | 'result'
  >>,
): void {
  const current = sessions.get(token) ?? restoreSession(token);
  if (!current) return;
  publish(token, { ...current, ...patch });
}

export function moveVideoPhoto(token: string, from: number, to: number): void {
  const current = sessions.get(token) ?? restoreSession(token);
  if (!current) return;
  if (to < 0 || to >= current.sequence.length || from === to) return;
  const nextSeq = [...current.sequence];
  nextSeq.splice(to, 0, ...nextSeq.splice(from, 1));
  publish(token, { ...current, sequence: nextSeq });
}

export function removeVideoPhoto(token: string, id: number): void {
  const current = sessions.get(token) ?? restoreSession(token);
  if (!current) return;
  const nextRefs = current.photoRefs.filter((ref) => ref.id !== id);
  if (!nextRefs.length) return;
  const nextMode: BelovedVideoMode = current.mode === 'keyframes' && nextRefs.length < 2 ? 'reference' : current.mode;
  const nextSeq = current.sequence.filter((at) => at !== id);
  publish(token, { ...current, photoRefs: nextRefs, sequence: nextSeq, mode: nextMode });
}

function addonsFromJob(job: VideoJobResult): BelovedVideoAddon[] | null {
  if (Array.isArray(job.lora_details) && job.lora_details.length > 0) {
    return job.lora_details
      .filter((item) => item && typeof item.name === 'string')
      .map((item) => ({
        name: item.name,
        label: item.label || item.name.replace(/[_-]+/g, ' '),
        about: item.about,
        strength: item.strength,
        words: item.words,
      }));
  }
  if (Array.isArray(job.lora)) {
    return job.lora.map((name) => ({ name, label: name.replace(/[_-]+/g, ' ') }));
  }
  return null;
}

async function finishVideoJob(
  token: string,
  controller: AbortController,
  runSeq: number,
  job: VideoJobResult,
  options: { outputFormat: BelovedVideoOutputFormat; withAudio: boolean },
): Promise<void> {
  const latest = sessions.get(token);
  if (controller.signal.aborted || !latest || latest.runSeq !== runSeq) return;
  const jobAddons = addonsFromJob(job);
  const jobWarnings = Array.isArray(job.warnings) ? job.warnings.filter((item): item is string => typeof item === 'string') : null;
  if (job.status !== 'SUCCESS' || !job.data?.[0]?.b64_json) {
    clearActiveJob(token);
    publish(token, {
      ...latest,
      generating: false,
      controller: null,
      jobId: null,
      problem: job.message || 'The clip could not be made.',
      ...(jobAddons ? { addons: jobAddons } : {}),
      ...(jobWarnings ? { warnings: jobWarnings } : {}),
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
    ...(jobAddons ? { addons: jobAddons } : {}),
    ...(jobWarnings ? { warnings: jobWarnings } : {}),
  });
}

export async function startVideoGeneration(
  token: string,
  payload: Parameters<typeof api.createVideoJob>[0],
  options: { outputFormat: BelovedVideoOutputFormat; withAudio: boolean },
): Promise<void> {
  const current = sessions.get(token) ?? restoreSession(token);
  if (!current || current.generating) return;

  clearActiveJob(token);
  const controller = new AbortController();
  const runSeq = current.runSeq + 1;
  patchPlace(token, { studioOpen: true });
  syncUiState(token, { studio_open: true, active_job: null });
  publish(token, {
    ...current,
    open: true,
    generating: true,
    problem: '',
    saveToGallery: false,
    sendToChat: false,
    controller,
    runSeq,
    jobId: null,
  });

  try {
    const job: VideoJobResult = await api.createVideoJob(payload, {
      signal: controller.signal,
      onJobStarted: (jobId) => {
        const latest = sessions.get(token);
        if (!latest || latest.runSeq !== runSeq || controller.signal.aborted) return;
        latest.jobId = jobId;
        const record = persistActiveJob(token, { jobId, outputFormat: options.outputFormat, withAudio: options.withAudio });
        syncUiState(token, { studio_open: true, active_job: serverJob(record) });
      },
    });
    await finishVideoJob(token, controller, runSeq, job, options);
  } catch (error) {
    const latest = sessions.get(token);
    if (!latest || latest.runSeq !== runSeq || controller.signal.aborted) return;
    clearActiveJob(token);
    publish(token, {
      ...latest,
      generating: false,
      controller: null,
      jobId: null,
      problem: error instanceof Error ? error.message : 'The clip could not be made.',
    });
  }
}

/** Reattach to a job that was still running when the page reloaded or signed in again. */
export function resumeVideoSession(token: string): void {
  const current = sessions.get(token) ?? restoreSession(token);
  if (!current || !current.open || !current.generating || !current.jobId || current.controller) return;
  const controller = new AbortController();
  const runSeq = current.runSeq + 1;
  const jobId = current.jobId;
  const options = { outputFormat: current.outputFormat, withAudio: current.withAudio };
  publish(token, { ...current, controller, runSeq, generating: true });
  void waitForVideoJob(api.fetchVideoJob, jobId, { signal: controller.signal })
    .then((job) => finishVideoJob(token, controller, runSeq, job, options))
    .catch((error) => {
      const latest = sessions.get(token);
      if (!latest || latest.runSeq !== runSeq || controller.signal.aborted) return;
      clearActiveJob(token);
      publish(token, {
        ...latest,
        generating: false,
        controller: null,
        jobId: null,
        problem: error instanceof Error ? error.message : 'The clip could not be made.',
      });
    });
}

export function stopVideoGeneration(token: string): void {
  const current = sessions.get(token);
  if (!current) return;
  current.controller?.abort();
  clearActiveJob(token);
  syncUiState(token, { active_job: null });
  publish(token, { ...current, generating: false, controller: null, jobId: null });
}

export function clearVideoSession(token: string): void {
  const current = sessions.get(token);
  if (current) {
    current.controller?.abort();
    sessions.delete(token);
    snapshots.delete(token);
  }
  dropSnapshot(token);
  clearActiveJob(token);
  patchPlace(token, { studioOpen: false });
  syncUiState(token, { studio_open: false, active_job: null });
  if (current) emit();
}

export function setGallerySpotOpen(token: string, open: boolean): void {
  if (open) galleryOpenSpot.set(token, true);
  else galleryOpenSpot.delete(token);
  patchPlace(token, { galleryOpen: open ? true : undefined });
  syncUiState(token, { gallery_open: open });
}

export function isGallerySpotOpen(token: string): boolean {
  return Boolean(galleryOpenSpot.get(token) || readPlace(token).galleryOpen || hasOpenVideoSession(token));
}

export function setBelovedTabSpot(token: string, tab: string): void {
  belovedTabSpot.set(token, tab);
  patchPlace(token, { tab });
  syncUiState(token, { tab });
}

export function getBelovedTabSpot(token: string): string | null {
  return belovedTabSpot.get(token) ?? readPlace(token).tab ?? null;
}

export interface ServerBelovedUiState {
  tab: string | null;
  gallery_open: boolean;
  studio_open: boolean;
  active_job: {
    job_id: string;
    output_format: 'video' | 'gif';
    with_audio: boolean;
    started_at: number;
  } | null;
}

/** Fold the server-saved place and job id into this device's session on page open. */
export function applyServerBelovedUiState(token: string, state: ServerBelovedUiState): void {
  const storage = localStore();
  const map = readMap(storage, PLACE_KEY);
  const tag = tokenTag(token);
  const current = map[tag] && typeof map[tag] === 'object' ? (map[tag] as PersistedPlace) : {};
  const place: PersistedPlace = {
    ...current,
    galleryOpen: Boolean(state.gallery_open),
    studioOpen: Boolean(state.studio_open || state.active_job),
  };
  if (state.tab) place.tab = state.tab;
  else delete place.tab;
  if (!place.galleryOpen) delete place.galleryOpen;
  if (!place.studioOpen) delete place.studioOpen;
  if (Object.keys(place).length === 0) delete map[tag];
  else map[tag] = place;
  writeMap(storage, PLACE_KEY, map);

  if (state.tab) belovedTabSpot.set(token, state.tab);
  else belovedTabSpot.delete(token);
  if (state.gallery_open || state.active_job) galleryOpenSpot.set(token, true);
  else galleryOpenSpot.delete(token);

  if (state.active_job) {
    const startedAt = Math.floor(state.active_job.started_at * 1000);
    const local = readActiveJob(token);
    if (!local || startedAt >= local.startedAt) {
      persistActiveJobRecord(token, {
        jobId: state.active_job.job_id,
        outputFormat: state.active_job.output_format === 'gif' ? 'gif' : 'video',
        withAudio: Boolean(state.active_job.with_audio),
        startedAt,
      });
    }
  }
  const existing = sessions.get(token);
  if (existing && !existing.generating && !existing.result) {
    sessions.delete(token);
    snapshots.delete(token);
  }
  restoreSession(token);
  emit();
}

/** Release decrypted sessions when the vault locks, keeping the place and active job for sign-in. */
export function lockVideoSessions(): void {
  for (const session of sessions.values()) {
    session.controller?.abort();
  }
  const hadAny = sessions.size > 0;
  sessions.clear();
  snapshots.clear();
  if (hadAny) emit();
}

/** Wipe all video sessions and saved places (tests, or an explicit local clear). */
export function clearAllVideoSessions(): void {
  for (const session of sessions.values()) {
    session.controller?.abort();
  }
  const hadAny = sessions.size > 0;
  sessions.clear();
  snapshots.clear();
  galleryOpenSpot.clear();
  belovedTabSpot.clear();
  clearPersistedEverything();
  if (hadAny) emit();
}
