/**
 * Create an AI short video or GIF from chosen photos.
 *
 * Options: reference photos or keyframes (2+ ordered), output format
 * (Short Video or GIF), a description of the scene or moment to recreate, an
 * optional audio prompt (video only), and the clip length. The generation is an ephemeral gateway job;
 * this component asks the api, shows the finished clip's preview, and lets the
 * person choose whether to add it to the gallery, send it to the chat, both,
 * download it locally, or close without storing it.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Download, Loader2, Sparkles, X } from 'lucide-react';
import { useBackCloses } from '../../hooks/useBackCloses';
import { api, type VideoJobResult } from '../../services/api';
import { fromBase64 } from '../../lib/privateChatCrypto';
import { readClip } from '../../lib/privateVideoMedia';
import { prepareVideoRequest } from '../../lib/belovedVideoRequest';
import {
  clearVideoSession,
  moveVideoPhoto,
  removeVideoPhoto,
  startVideoGeneration,
  stopVideoGeneration,
  updateVideoSession,
  useBelovedVideoSession,
  type BelovedVideoAddon,
  type BelovedVideoCast,
  type BelovedVideoDirection,
  type BelovedVideoFinish,
  type BelovedVideoMode,
  type BelovedVideoOutputFormat,
  type BelovedVideoResult,
  type BelovedVideoRomanceLevel,
} from '../../lib/belovedVideoSession';

/** A chosen photo: a data URL of a decrypted photo. */
export interface BelovedVideoPhoto {
  /** Optional stable ID matching a persisted session's photoRef. */
  id?: number;
  url: string;
  name: string;
}

interface WorkingPhoto {
  /** Stable identity for the session, so a removed photo cannot be moved. */
  id: number;
  url: string;
  name: string;
}

export type { BelovedVideoMode, BelovedVideoOutputFormat, BelovedVideoResult };

/** Where the person chose to store the finished clip (nothing is chosen automatically). */
export interface BelovedVideoDestination {
  gallery: boolean;
  chat: boolean;
}

export interface BelovedVideoStudioProps {
  /** Optional chat token: when set, studio state & in-flight generation survive vault lock/unlock. */
  token?: string;
  /** The chosen photos, as data URLs. */
  photos: BelovedVideoPhoto[];
  /** The couple's two saved face profile groups (one per spouse, 1-4 photos
   *  each) as data URLs. Both are required for every scene. */
  faceProfiles?: string[][];
  /** True while saved face profiles are still opening; keeps Make disabled. */
  faceProfilesLoading?: boolean;
  /** The couple's display names, wife first, for the cast picker. */
  spouseNames?: string[];
  /** Called when the person closes the studio without saving the clip. */
  onCancel: () => void;
  /** Receives the finished clip and the chosen destination(s). */
  onMake: (result: BelovedVideoResult, destination: BelovedVideoDestination) => void | Promise<void>;
}

const MIN_SECONDS = 1;
const MAX_SECONDS = 10;

const ROMANCE_LEVEL_KEY = 'beloved-video-romance-level';
const ROMANCE_LEVELS: ReadonlyArray<{ id: BelovedVideoRomanceLevel; name: string; hint: string }> = [
  { id: 1, name: 'Gentle moment', hint: 'Warm, everyday closeness and easy affection.' },
  { id: 2, name: 'Playful moment', hint: 'Playful, affectionate moments with a light romantic spark.' },
  { id: 3, name: 'Warm moment', hint: 'A close, expressive romantic moment.' },
  { id: 4, name: 'Tender moment', hint: 'A slow, natural moment of closeness.' },
  { id: 5, name: 'Close moment', hint: "The couple's closest, most connected scene." },
  { id: 6, name: 'Quiet moment', hint: 'A quiet, tender moment together.' },
];

function readRomanceLevel(): BelovedVideoRomanceLevel {
  try {
    const saved = typeof window === 'undefined' ? null : window.localStorage.getItem(ROMANCE_LEVEL_KEY);
    const parsed = saved === null ? NaN : Number(saved);
    if (parsed >= 1 && parsed <= 6 && Number.isInteger(parsed)) return parsed as BelovedVideoRomanceLevel;
  } catch {
    // storage unavailable
  }
  return 1;
}

const SCENE_IDEAS: ReadonlyArray<{ id: string; name: string; finish: BelovedVideoFinish; level: BelovedVideoRomanceLevel; prompt: string }> = [
  {
    id: 'warm-arrival',
    level: 1,
    name: 'Warm arrival',
    finish: 'smooth',
    prompt: 'A warm cinematic evening scene of the married couple (one woman and one man, husband and wife) arriving home together, smiling at each other as they step inside. Soft lamp light, relaxed natural movement, realistic faces and hands, fully clothed, grounded waist-up framing; exactly these two people and no one else.',
  },
  {
    id: 'soft-kiss',
    level: 3,
    name: 'Soft kiss',
    finish: 'tender',
    prompt: 'A tender romantic moment of the married couple (one woman and one man, husband and wife) sharing a gentle kiss, close and affectionate, with natural hand movement and soft smiles. Warm cinematic lighting, realistic faces and anatomy, fully clothed, grounded waist-up framing; exactly these two people, no one else, no duplicate people.',
  },
  {
    id: 'close-embrace',
    level: 2,
    name: 'Close embrace',
    finish: 'tender',
    prompt: 'A cozy embrace between the married couple (one woman and one man, husband and wife) arms around each other, foreheads close, soft smiles and natural breathing. Warm evening window light, realistic faces and hands, fully clothed, grounded waist-up framing; exactly these two people and no one else.',
  },
  {
    id: 'walk-together',
    level: 1,
    name: 'Walk together',
    finish: 'smooth',
    prompt: 'A relaxed walk together through a warm, inviting room by the married couple (one woman and one man, husband and wife) arm in arm, natural posture and easy smiles. Soft interior lighting, realistic faces and movement, fully clothed, grounded framing; exactly these two people and no one else.',
  },
  {
    id: 'couch-cuddle',
    level: 2,
    name: 'Couch cuddle',
    finish: 'tender',
    prompt: 'A peaceful cuddle on a comfortable sofa between the married couple (one woman and one man, husband and wife) under a soft throw blanket, gentle smiles and natural closeness. Cozy warm lamp light, realistic faces and hands, fully clothed, grounded framing; exactly these two people and no one else.',
  },
  {
    id: 'quiet-moment',
    level: 1,
    name: 'Quiet moment',
    finish: 'tender',
    prompt: 'A quiet affectionate moment at home between the married couple (one woman and one man, husband and wife) close and comfortable, sharing a gentle smile with natural movement and soft breathing. Warm cinematic light, realistic faces and hands, fully clothed, grounded framing; exactly these two people and no one else.',
  },
];

const chip = (selected: boolean) =>
  `min-h-11 rounded-xl px-3 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;

/** The face-swap add-on rides with every clip; the render job adds it itself. */
const FACE_SWAP_LORA = 'studio_face_swap_ltx';
const isFaceSwapName = (name: string) => name.trim().toLowerCase() === FACE_SWAP_LORA;
/** Two add-ons of your own, plus the always-on face swap, per clip. */
const MAX_OWN_ADDONS = 2;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-5">
      <h3 className="mb-2 text-sm font-semibold text-rose-100">{title}</h3>
      {children}
    </section>
  );
}

function Choice({ title, options, value, onChange, testId, disabled }: {
  title: string;
  options: ReadonlyArray<{ id: string; name: string; disabled?: boolean }>;
  value: string;
  onChange: (id: string) => void;
  testId: string;
  disabled?: boolean;
}) {
  return (
    <Section title={title}>
      <div className="flex flex-wrap gap-2" role="group" aria-label={title}>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            aria-pressed={value === option.id}
            disabled={disabled || Boolean(option.disabled)}
            onClick={() => {
              if (!disabled && !option.disabled) onChange(option.id);
            }}
            className={chip(value === option.id)}
            data-testid={`${testId}-${option.id}`}
          >
            {option.name}
          </button>
        ))}
      </div>
    </Section>
  );
}

export function BelovedVideoStudio({ token, photos, faceProfiles, faceProfilesLoading = false, spouseNames = [], onCancel, onMake }: BelovedVideoStudioProps) {
  const session = useBelovedVideoSession(token);
  const backed = Boolean(token && session);
  // Every scene must include both saved face profile groups.
  const hasRequiredFaces = (
    Array.isArray(faceProfiles)
    && faceProfiles.length === 2
    && faceProfiles.every((group) => Array.isArray(group) && group.length > 0)
  );

  const [castChoice, setCastChoiceState] = useState<BelovedVideoCast>('auto');
  const [castNames, setCastNames] = useState<string[]>([]);
  const [castBusy, setCastBusy] = useState(false);
  // Descriptions gathered while the photos imported, reused so a prompt
  // request skips the vision pass. Keyed by the photo set it described.
  const [photoAnalysis, setPhotoAnalysis] = useState<{ urls: string[]; descriptions: string[]; faceNotes: string[] } | null>(null);

  const [localMode, setLocalMode] = useState<BelovedVideoMode>('reference');
  const [startFromPhoto, setStartFromPhoto] = useState(true);
  const [localOutputFormat, setLocalOutputFormat] = useState<BelovedVideoOutputFormat>('video');
  const [localFinish, setLocalFinish] = useState<BelovedVideoFinish>('smooth');
  const [romanceLevel, setRomanceLevelState] = useState<BelovedVideoRomanceLevel>(readRomanceLevel);
  const [localPrompt, setLocalPrompt] = useState('');
  const [localWithAudio, setLocalWithAudio] = useState(false);
  const [localAudioPrompt, setLocalAudioPrompt] = useState('');
  const [localDuration, setLocalDuration] = useState(5);
  const [localDurationReason, setLocalDurationReason] = useState('');
  const [localDirections, setLocalDirections] = useState<BelovedVideoDirection[]>([]);
  const [localAddons, setLocalAddons] = useState<BelovedVideoAddon[]>([]);
  const [localWarnings, setLocalWarnings] = useState<string[]>([]);
  // Every add-on installed on the render host, so the picker can offer them all.
  const [catalog, setCatalog] = useState<BelovedVideoAddon[]>([]);
  const [suggesting, setSuggesting] = useState(false);
  const suggestAbortRef = useRef<AbortController | null>(null);
  const [localWorkingPhotos, setLocalWorkingPhotos] = useState<WorkingPhoto[]>(() =>
    photos.map((photo, idx) => ({ url: photo.url, name: photo.name, id: photo.id ?? idx })),
  );
  const [localSequence, setLocalSequence] = useState<number[]>(() =>
    photos.map((photo, idx) => photo.id ?? idx),
  );
  const [localGenerating, setLocalGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [localProblem, setLocalProblem] = useState('');
  const [localResult, setLocalResult] = useState<BelovedVideoResult | null>(null);
  const [localSaveToGallery, setLocalSaveToGallery] = useState(false);
  const [localSendToChat, setLocalSendToChat] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const mode = backed ? session!.mode : localMode;
  const outputFormat = backed ? session!.outputFormat : localOutputFormat;
  const finish = backed ? session!.finish : localFinish;
  const prompt = backed ? session!.prompt : localPrompt;
  const withAudio = backed ? session!.withAudio : localWithAudio;
  const audioPrompt = backed ? session!.audioPrompt : localAudioPrompt;
  const duration = backed ? session!.duration : localDuration;
  const durationReason = backed ? session!.durationReason : localDurationReason;
  const directions = backed ? session!.directions : localDirections;
  const addons = backed ? session!.addons : localAddons;
  const warnings = backed ? session!.warnings : localWarnings;
  const generating = backed ? session!.generating : localGenerating;
  const problem = backed ? session!.problem : localProblem;
  const result = backed ? session!.result : localResult;
  const saveToGallery = backed ? session!.saveToGallery : localSaveToGallery;
  const sendToChat = backed ? session!.sendToChat : localSendToChat;

  const workingPhotos: WorkingPhoto[] = useMemo(() => {
    if (!backed || !session) return localWorkingPhotos;
    const byId = new Map<number, BelovedVideoPhoto>();
    photos.forEach((photo, idx) => {
      byId.set(photo.id ?? idx, photo);
    });
    return session.photoRefs.map((ref) => ({
      id: ref.id,
      name: ref.name,
      url: byId.get(ref.id)?.url ?? '',
    }));
  }, [backed, session, photos, localWorkingPhotos]);

  const sequence = backed && session ? session.sequence : localSequence;

  // Who is in the photos, and what is happening in every photo? The saved
  // face profiles answer the first question and the vision model the second,
  // so the studio auto-selects the cast while the photos import and the
  // gathered descriptions are ready when a prompt is asked for. Photos carry
  // their gallery blob ids as stable keys, so the server reuses earlier
  // descriptions and the vision model never runs twice on the same picture.
  // The user can still change any option; nothing is stored anywhere else.
  const orderedPhotos: WorkingPhoto[] = useMemo(() => {
    const list = mode === 'keyframes'
      ? sequence.map((id) => workingPhotos.find((p) => p.id === id)).filter((p): p is WorkingPhoto => Boolean(p))
      : workingPhotos;
    return list;
  }, [mode, sequence, workingPhotos]);

  const orderedPairs: Array<{ url: string; key: string | null }> = useMemo(() => {
    const blobById = backed && session ? new Map(session.photoRefs.map((ref) => [ref.id, ref.blob])) : new Map<number, string>();
    return orderedPhotos
      .map((photo) => ({ url: photo.url, key: blobById.get(photo.id) ?? null }))
      .filter((pair) => pair.url);
  }, [backed, session, orderedPhotos]);

  const orderedUrls = useMemo(() => orderedPairs.map((pair) => pair.url), [orderedPairs]);
  const orderedKeys = useMemo(() => orderedPairs.map((pair) => pair.key), [orderedPairs]);

  useEffect(() => {
    if (!orderedUrls.length || !hasRequiredFaces || faceProfilesLoading || !Array.isArray(faceProfiles)) {
      setCastNames([]);
      return;
    }
    let live = true;
    setCastBusy(true);
    api.analyzeVideoPhotos({
      images: orderedUrls,
      keys: orderedKeys,
      face_profiles: faceProfiles as string[][],
    })
      .then((res) => {
        if (!live) return;
        const names = Array.isArray(res.names) ? res.names : [];
        setCastNames(names);
        // Auto-select the cast the photos show; the picker stays free.
        if (res.cast === 'solo1' || res.cast === 'solo2' || res.cast === 'couple') {
          setCastChoiceState(res.cast);
        } else {
          setCastChoiceState('auto');
        }
        const descriptions = orderedUrls.map((_, idx) => (Array.isArray(res.photos) ? res.photos[idx]?.description ?? '' : ''));
        const notes = Array.isArray(res.face_notes) ? res.face_notes.filter((n): n is string => Boolean(n)) : [];
        setPhotoAnalysis(descriptions.some(Boolean) ? { urls: orderedUrls, descriptions, faceNotes: notes } : null);
      })
      .catch(() => {
        if (live) setCastNames([]);
      })
      .finally(() => {
        if (live) setCastBusy(false);
      });
    return () => {
      live = false;
    };
  }, [orderedUrls, orderedKeys, hasRequiredFaces, faceProfilesLoading, faceProfiles]);

  const setMode = (next: BelovedVideoMode) => (backed && token ? updateVideoSession(token, { mode: next }) : setLocalMode(next));
  const setOutputFormat = (next: BelovedVideoOutputFormat) =>
    (backed && token ? updateVideoSession(token, { outputFormat: next }) : setLocalOutputFormat(next));
  const setFinish = (next: BelovedVideoFinish) =>
    (backed && token ? updateVideoSession(token, { finish: next }) : setLocalFinish(next));
  const setPrompt = (next: string) => (backed && token ? updateVideoSession(token, { prompt: next }) : setLocalPrompt(next));
  const setWithAudio = (next: boolean) => (backed && token ? updateVideoSession(token, { withAudio: next }) : setLocalWithAudio(next));
  const setAudioPrompt = (next: string) => (backed && token ? updateVideoSession(token, { audioPrompt: next }) : setLocalAudioPrompt(next));
  const setDuration = (next: number) => (backed && token ? updateVideoSession(token, { duration: next }) : setLocalDuration(next));
  const setDurationReason = (next: string) =>
    (backed && token ? updateVideoSession(token, { durationReason: next }) : setLocalDurationReason(next));
  const setDirections = (next: BelovedVideoDirection[]) =>
    (backed && token ? updateVideoSession(token, { directions: next }) : setLocalDirections(next));
  const setAddons = (next: BelovedVideoAddon[]) =>
    (backed && token ? updateVideoSession(token, { addons: next }) : setLocalAddons(next));
  const ownAddons = addons.filter((addon) => !isFaceSwapName(addon.name));
  const freeSlots = MAX_OWN_ADDONS - ownAddons.length;
  const toggleAddon = (addon: BelovedVideoAddon) => {
    const key = addon.name.toLowerCase();
    if (addons.some((one) => one.name.toLowerCase() === key)) {
      setAddons(ownAddons.filter((one) => one.name.toLowerCase() !== key));
    } else if (freeSlots > 0) {
      setAddons([...ownAddons, addon]);
    }
  };
  const pickerEntries = useMemo(() => {
    const seen = new Set<string>();
    const entries: BelovedVideoAddon[] = [];
    for (const addon of [...catalog, ...addons]) {
      const key = addon.name.toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      entries.push(addon);
    }
    return entries;
  }, [catalog, addons]);
  useEffect(() => {
    let live = true;
    api.getVideoLoras()
      .then((res) => {
        if (!live) return;
        setCatalog(
          (Array.isArray(res.loras) ? res.loras : [])
            .filter((entry) => entry && typeof entry.name === 'string' && entry.name.trim())
            .map((entry) => ({
              name: entry.name.trim(),
              label: (entry.label || entry.name).replace(/[_-]+/g, ' '),
              about: entry.about || '',
            })),
        );
      })
      .catch(() => { /* the picker simply stays empty; suggest still offers add-ons */ });
    return () => {
      live = false;
    };
  }, []);
  const setWarnings = (next: string[]) =>
    (backed && token ? updateVideoSession(token, { warnings: next }) : setLocalWarnings(next));
  const setProblemMessage = (next: string) =>
    (backed && token ? updateVideoSession(token, { problem: next }) : setLocalProblem(next));
  const setSaveToGallery = (next: boolean) =>
    (backed && token ? updateVideoSession(token, { saveToGallery: next }) : setLocalSaveToGallery(next));
  const setSendToChat = (next: boolean) =>
    (backed && token ? updateVideoSession(token, { sendToChat: next }) : setLocalSendToChat(next));

  const previewUrl = useMemo(() => (result ? URL.createObjectURL(result.blob) : undefined), [result]);
  const posterUrl = useMemo(() => (result && result.kind === 'video' && result.poster ? URL.createObjectURL(new Blob([result.poster], { type: 'image/jpeg' })) : undefined), [result]);

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    if (posterUrl) URL.revokeObjectURL(posterUrl);
  }, [previewUrl, posterUrl]);

  // Stop only ends the generation; explicit close also ends and clears the session.
  // Unmounting due to a vault lock does NOT abort a token-backed generation.
  const stop = () => {
    if (backed && token) stopVideoGeneration(token);
    else abortRef.current?.abort();
  };
  const close = () => {
    if (saving) return;
    suggestAbortRef.current?.abort();
    if (backed && token) clearVideoSession(token);
    else abortRef.current?.abort();
    onCancel();
  };
  useBackCloses(close);

  const photosReady = workingPhotos.length > 0 && workingPhotos.every((photo) => Boolean(photo.url));
  const canMake = (
    photosReady
    && !faceProfilesLoading
    && hasRequiredFaces
    && prompt.trim().length > 0
    && (mode === 'reference' || workingPhotos.length >= 2)
  );
  const modeOptions = [
    { id: 'reference', name: workingPhotos.length >= 2 ? 'Combine into one scene' : 'Animate this photo' },
    { id: 'keyframes', name: 'Stitch motion across photos', disabled: workingPhotos.length < 2 },
  ];
  const modeHint = mode === 'keyframes'
    ? 'Transitions smoothly from one photo to the next in order.'
    : workingPhotos.length >= 2
      ? 'Combines people, places, or things from your photos into one living memory.'
      : startFromPhoto
        ? 'Opens on this exact photo and lets the moment move naturally.'
        : 'Reimagines this photo as a fresh scene with you two at its heart.';
  const formatOptions = [
    { id: 'video', name: 'Short Video' },
    { id: 'gif', name: 'GIF' },
  ];
  const finishOptions = [
    { id: 'standard', name: 'Standard' },
    { id: 'smooth', name: 'Smooth' },
    { id: 'tender', name: 'Tender' },
  ];
  const finishHint = finish === 'tender'
    ? 'A softer, closer mood with gentle movement.'
    : finish === 'smooth'
      ? 'Smoother movement for hands, hair, and posture.'
      : 'Default motion and the quickest render.';
  const romanceOptions = ROMANCE_LEVELS.map(({ id, name }) => ({ id: String(id), name }));
  const romanceHint = ROMANCE_LEVELS.find((level) => level.id === romanceLevel)?.hint ?? '';
  const [firstName, secondName] = spouseNames;
  const castOptions = [
    { id: 'auto', name: 'Follow the photo' },
    { id: 'couple', name: 'Both of us' },
    { id: 'solo1', name: firstName ? `Just ${firstName}` : 'Just the first of us' },
    { id: 'solo2', name: secondName ? `Just ${secondName}` : 'Just the second of us' },
  ];
  const castHint = castBusy
    ? 'Reading your photos: who is in them and what is happening...'
    : castChoice === 'auto'
      ? castNames.length <= 1
        ? (castNames.length && firstName && castNames[0] === 'spouse2' && secondName
            ? `The opening photo reads as just ${secondName}, so the scene holds just ${secondName}.`
            : firstName
              ? `The opening photo reads as just ${firstName}, so the scene holds just ${firstName}.`
              : 'The opening photo reads as one of us alone, so the scene holds just that one person.')
        : firstName && secondName
          ? `You are both in the opening photo, so the scene holds ${firstName} and ${secondName}.`
          : 'Both of you are in the opening photo, so the scene holds you both.'
      : 'The scene holds exactly who you picked, whatever the photo shows.';
  const setRomanceLevel = (next: BelovedVideoRomanceLevel) => {
    setRomanceLevelState(next);
    try {
      window.localStorage.setItem(ROMANCE_LEVEL_KEY, String(next));
    } catch {
      // storage unavailable
    }
  };

  const move = (from: number, to: number) => {
    if (backed && token) {
      moveVideoPhoto(token, from, to);
      return;
    }
    if (to < 0 || to >= sequence.length || from === to) return;
    const next = [...sequence];
    next.splice(to, 0, ...next.splice(from, 1));
    setLocalSequence(next);
  };

  const remove = (id: number) => {
    if (backed && token) {
      removeVideoPhoto(token, id);
      return;
    }
    const next = localWorkingPhotos.filter((photo) => photo.id !== id);
    if (!next.length) return;
    if (localMode === 'keyframes' && next.length < 2) setLocalMode('reference');
    setLocalWorkingPhotos(next);
    setLocalSequence((current) => current.filter((at) => at !== id));
  };

  const hasDestination = saveToGallery || sendToChat;

  const saveLabel = saveToGallery && sendToChat
    ? 'Add to gallery & send to chat'
    : saveToGallery
      ? 'Add to gallery'
      : sendToChat
        ? 'Send to chat'
        : 'Choose gallery or chat';

  const download = () => {
    if (!result || !previewUrl) return;
    const ext = result.kind === 'gif' ? 'gif' : result.mime === 'video/webm' ? 'webm' : 'mp4';
    const link = document.createElement('a');
    link.href = previewUrl;
    link.download = `ai-clip.${ext}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const save = async () => {
    if (!result || saving || !hasDestination) return;
    setSaving(true);
    try {
      await onMake(result, { gallery: saveToGallery, chat: sendToChat });
    } finally {
      setSaving(false);
    }
  };

  const suggestPrompt = async () => {
    if (!photosReady || !hasRequiredFaces || faceProfilesLoading || generating || suggesting) return;
    suggestAbortRef.current?.abort();
    const controller = new AbortController();
    suggestAbortRef.current = controller;
    setSuggesting(true);
    setProblemMessage('');
    try {
      const orderedUrls = mode === 'keyframes'
        ? sequence.map((id) => workingPhotos.find((p) => p.id === id)?.url ?? '').filter(Boolean)
        : workingPhotos.map((photo) => photo.url).filter(Boolean);
      // Reuse the import-time descriptions only when they describe exactly
      // this photo set; otherwise the suggester reads the photos itself.
      const analysis = photoAnalysis
        && photoAnalysis.urls.length === orderedUrls.length
        && photoAnalysis.urls.every((url, index) => url === orderedUrls[index])
        ? photoAnalysis
        : null;
      const res = await api.suggestVideoPrompt(
        {
          mode,
          images: orderedUrls,
          current_prompt: prompt.trim() || undefined,
          output_format: outputFormat,
          with_audio: outputFormat === 'video' && withAudio,
          romance_level: romanceLevel,
          finish,
          face_profiles: faceProfiles as string[][],
          scene_cast: castChoice,
          ...(analysis ? { photo_descriptions: analysis.descriptions, face_notes: analysis.faceNotes } : {}),
        },
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      if (res.status !== 'SUCCESS' || !res.prompt) {
        setProblemMessage(res.message || 'Could not generate a prompt right now.');
        return;
      }
      setPrompt(res.prompt);
      if (typeof res.suggested_duration === 'number' && Number.isFinite(res.suggested_duration)) {
        const clamped = Math.max(MIN_SECONDS, Math.min(MAX_SECONDS, Math.round(res.suggested_duration)));
        setDuration(clamped);
      }
      setDurationReason(res.duration_reason || '');
      setDirections(Array.isArray(res.directions) ? res.directions : []);
      const nextAddons: BelovedVideoAddon[] = Array.isArray(res.lora_details) && res.lora_details.length > 0
        ? res.lora_details
            .filter((item) => item && typeof item.name === 'string')
            .map((item) => ({
              name: item.name,
              label: item.label || item.name.replace(/[_-]+/g, ' '),
              about: item.about,
              strength: item.strength,
              words: item.words,
            }))
        : Array.isArray(res.lora)
          ? res.lora.map((name) => ({ name, label: name.replace(/[_-]+/g, ' ') }))
          : [];
      // Face swap is never picked here: the render job puts it on every clip.
      setAddons(nextAddons.filter((addon) => !isFaceSwapName(addon.name)));
      setWarnings(Array.isArray(res.warnings) ? res.warnings.filter((item): item is string => typeof item === 'string') : []);
      if (outputFormat === 'video' && withAudio && res.audio_prompt && !audioPrompt.trim()) {
        setAudioPrompt(res.audio_prompt);
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setProblemMessage(error instanceof Error ? error.message : 'Could not generate a prompt right now.');
      }
    } finally {
      setSuggesting(false);
      if (suggestAbortRef.current === controller) suggestAbortRef.current = null;
    }
  };

  const make = async () => {
    if (!canMake || generating) return;
    const payload: Parameters<typeof api.createVideoJob>[0] = {
      mode,
      prompt: prompt.trim(),
      output_format: outputFormat,
      duration_seconds: duration,
      finish,
      // Clips stay private: this render exists only here and is never kept
      // unless it is saved into the encrypted gallery on purpose.
      ephemeral: true,
    };
    if (mode === 'keyframes') payload.keyframes = sequence.map((id) => workingPhotos.find((p) => p.id === id)!.url);
    else if (workingPhotos.length === 1 && startFromPhoto) payload.start_image = workingPhotos[0].url;
    else payload.ref_images = workingPhotos.map((photo) => photo.url);
    payload.face_profiles = faceProfiles as string[][];
    if (addons.length > 0) payload.lora = addons.map((addon) => addon.name);
    if (outputFormat === 'video' && withAudio) {
      payload.with_audio = true;
      if (audioPrompt.trim()) payload.audio_prompt = audioPrompt.trim();
    }
    const prepared = prepareVideoRequest(payload);
    if (!prepared.ok) {
      setProblemMessage(prepared.message);
      return;
    }

    if (backed && token) {
      await startVideoGeneration(token, prepared.payload, { outputFormat, withAudio });
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setLocalGenerating(true);
    setLocalProblem('');
    setLocalSaveToGallery(false);
    setLocalSendToChat(false);
    try {
      const job: VideoJobResult = await api.createVideoJob(prepared.payload, { signal: controller.signal });
      if (controller.signal.aborted) return;
      const jobAddons: BelovedVideoAddon[] = Array.isArray(job.lora_details) && job.lora_details.length > 0
        ? job.lora_details
            .filter((item) => item && typeof item.name === 'string')
            .map((item) => ({
              name: item.name,
              label: item.label || item.name.replace(/[_-]+/g, ' '),
              about: item.about,
              strength: item.strength,
              words: item.words,
            }))
        : Array.isArray(job.lora)
          ? job.lora.map((name) => ({ name, label: name.replace(/[_-]+/g, ' ') }))
          : [];
      if (Array.isArray(job.lora_details) || Array.isArray(job.lora)) setLocalAddons(jobAddons);
      if (Array.isArray(job.warnings)) {
        setLocalWarnings(job.warnings.filter((item): item is string => typeof item === 'string'));
      }
      if (job.status !== 'SUCCESS' || !job.data?.[0]?.b64_json) {
        setLocalProblem(job.message || 'The clip could not be made.');
        return;
      }
      const bytes = fromBase64(job.data[0].b64_json);
      const mime = job.mime || (outputFormat === 'gif' ? 'image/gif' : 'video/mp4');
      const blob = new Blob([bytes], { type: mime });
      if (outputFormat === 'video') {
        const facts = await readClip(blob);
        setLocalResult({
          kind: 'video',
          blob,
          mime,
          hasAudio: withAudio,
          duration: facts.duration,
          width: facts.width,
          height: facts.height,
          poster: facts.poster,
        });
      } else {
        setLocalResult({ kind: 'gif', blob, mime });
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setLocalProblem(error instanceof Error ? error.message : 'The clip could not be made.');
      }
    } finally {
      setLocalGenerating(false);
      abortRef.current = null;
    }
  };

  return (
    <div className="fixed inset-0 z-[96] flex items-end justify-center bg-black/70 sm:items-center sm:p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Create scene from photos"
        data-testid="beloved-video-studio"
        className="flex h-[100dvh] w-full flex-col overflow-hidden bg-slate-950 text-white shadow-2xl sm:h-[94dvh] sm:max-w-md sm:rounded-3xl sm:border sm:border-white/10 lg:h-auto lg:max-h-[94dvh] lg:max-w-4xl"
      >
        <header className="flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-[max(0.75rem,var(--safe-top))]">
          <h2 className="text-lg font-bold">Create scene from photos</h2>
          <button
            type="button"
            onClick={close}
            aria-label="Close"
            disabled={saving}
            data-testid="beloved-video-close"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-300 hover:bg-white/10 disabled:opacity-40"
          >
            <X size={20} aria-hidden />
          </button>
        </header>
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <fieldset disabled={generating} className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-4 disabled:opacity-60">
            <Choice title="Mode" options={modeOptions} value={mode} onChange={(id) => setMode(id as BelovedVideoMode)} testId="beloved-video-mode" />
            <p className="mt-1.5 text-xs text-slate-400" data-testid="beloved-video-mode-hint">{modeHint}</p>
            <Choice title="Output" options={formatOptions} value={outputFormat} onChange={(id) => setOutputFormat(id as BelovedVideoOutputFormat)} testId="beloved-video-format" />
            <Choice title="Finish" options={finishOptions} value={finish} onChange={(id) => setFinish(id as BelovedVideoFinish)} testId="beloved-video-finish" />
            <p className="mt-1.5 text-xs text-slate-400" data-testid="beloved-video-finish-hint">{finishHint}</p>
            <Choice title="Romance level" options={romanceOptions} value={String(romanceLevel)} onChange={(id) => setRomanceLevel(Number(id) as BelovedVideoRomanceLevel)} testId="beloved-video-romance" />
            <p className="mt-1.5 text-xs text-slate-400" data-testid="beloved-video-romance-hint">{romanceHint}</p>
            {faceProfilesLoading ? (
              <p className="mt-5 text-xs text-slate-400" role="status" data-testid="beloved-video-faces-loading">
                Loading saved face photos...
              </p>
            ) : !hasRequiredFaces ? (
              <p className="mt-5 text-xs text-amber-200" role="status" data-testid="beloved-video-faces-required">
                Save both face profiles in Beloved to create a scene. Every scene uses both of you.
              </p>
            ) : (
              <>
                <p className="mt-5 text-xs text-slate-400" role="status" data-testid="beloved-video-faces-ready">
                  {castBusy
                    ? 'Checking who is in the opening photo...'
                    : castChoice === 'auto' && castNames.length <= 1
                      ? 'The opening photo reads as one of us alone; the scene can hold just that one person.'
                      : 'Both saved face profiles are ready; scenes follow the opening photo below.'}
                </p>
                <Choice title="Who is in the scene" options={castOptions} value={castChoice} onChange={(id) => setCastChoiceState(id as BelovedVideoCast)} testId="beloved-video-cast" />
                <p className="mt-1.5 text-xs text-slate-400" data-testid="beloved-video-cast-hint">{castHint}</p>
              </>
            )}
            <section className="mt-5">
              <div className="mb-2 flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-rose-100">The scene to recreate</h3>
                <button
                  type="button"
                  onClick={() => void suggestPrompt()}
                  disabled={!photosReady || !hasRequiredFaces || faceProfilesLoading || generating || suggesting}
                  data-testid="beloved-video-suggest"
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-white/10 px-3 text-xs font-semibold text-rose-100 transition hover:bg-white/15 disabled:opacity-40"
                >
                  {suggesting ? (
                    <Loader2 size={14} className="animate-spin motion-reduce:animate-none" aria-hidden />
                  ) : (
                    <Sparkles size={14} aria-hidden />
                  )}
                  {suggesting ? 'Writing ideas...' : 'Generate prompt ideas'}
                </button>
              </div>
              <textarea
                value={prompt}
                onChange={(event) => {
                  setPrompt(event.target.value);
                  if (addons.length > 0 || warnings.length > 0) {
                    setAddons([]);
                    setWarnings([]);
                  }
                }}
                placeholder="Describe the scene or moment to recreate, or Generate prompt ideas for suggestions"
                aria-label="Describe the scene or moment to recreate"
                data-testid="beloved-video-prompt"
                rows={3}
                className="min-h-14 w-full rounded-xl bg-white/10 px-3 py-2 text-base text-white placeholder:text-slate-400"
              />
              {(catalog.length > 0 || addons.length > 0) && (
                <div className="mt-2" data-testid="beloved-video-addons">
                  <span className="mb-1.5 block text-xs font-medium text-rose-100/80">Add-ons for this scene</span>
                  <div className="flex flex-wrap gap-1.5" data-testid="beloved-video-addon-picker">
                    {pickerEntries.map((addon) => {
                      const faceSwap = isFaceSwapName(addon.name);
                      const key = addon.name.toLowerCase();
                      const selected = addons.some((one) => one.name.toLowerCase() === key);
                      return (
                        <button
                          key={addon.name}
                          type="button"
                          aria-pressed={selected}
                          disabled={faceSwap || (!selected && freeSlots <= 0)}
                          onClick={() => toggleAddon(addon)}
                          title={addon.about || addon.label}
                          data-testid={`beloved-video-addon-${addon.name}`}
                          className={chip(selected)}
                        >
                          {addon.label}{faceSwap ? ' · always on' : ''}
                        </button>
                      );
                    })}
                  </div>
                  <p className="mt-1 text-xs text-slate-400">
                    A clip carries three add-ons at most, and face swap is always one of them.
                  </p>
                </div>
              )}
              {warnings.length > 0 && (
                <ul className="mt-2 space-y-1 text-xs text-amber-200" role="status" data-testid="beloved-video-addon-warnings">
                  {warnings.map((warning, idx) => <li key={`${idx}-${warning}`}>{warning}</li>)}
                </ul>
              )}
              <div className="mt-2" role="group" aria-label="Scene ideas" data-testid="beloved-video-ideas">
                <span className="mb-1.5 block text-xs font-medium text-rose-100/80">Scene ideas</span>
                <div className="flex flex-wrap gap-1.5">
                  {SCENE_IDEAS.map((idea) => (
                    <button
                      key={idea.id}
                      type="button"
                      aria-pressed={prompt.trim() === idea.prompt}
                      onClick={() => {
                        setPrompt(idea.prompt);
                        setFinish(idea.finish);
                        setRomanceLevel(idea.level);
                        setAddons([]);
                        setWarnings([]);
                      }}
                      data-testid={`beloved-video-idea-${idea.id}`}
                      className={chip(prompt.trim() === idea.prompt)}
                    >
                      {idea.name}
                    </button>
                  ))}
                </div>
              </div>
              {directions.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label="Scene directions" data-testid="beloved-video-directions">
                  {directions.map((dir, idx) => (
                    <button
                      key={`${dir.label}-${idx}`}
                      type="button"
                      onClick={() => setPrompt(dir.prompt)}
                      data-testid={`beloved-video-direction-${idx}`}
                      className={chip(prompt.trim() === dir.prompt.trim())}
                    >
                      {dir.label}
                    </button>
                  ))}
                </div>
              )}
            </section>
            {outputFormat === 'video' && (
              <Section title="Audio">
                <label className="flex min-h-11 items-center gap-3">
                  <input
                    type="checkbox"
                    checked={withAudio}
                    onChange={(event) => setWithAudio(event.target.checked)}
                    className="h-5 w-5 shrink-0 accent-rose-500"
                    aria-label="Add audio"
                    data-testid="beloved-video-audio"
                  />
                  <span className="text-sm">Add audio</span>
                </label>
                {withAudio && (
                  <input
                    type="text"
                    value={audioPrompt}
                    onChange={(event) => setAudioPrompt(event.target.value)}
                    placeholder="What should the voice say?"
                    aria-label="Audio prompt"
                    data-testid="beloved-video-audio-prompt"
                    className="mt-2 min-h-11 w-full rounded-xl bg-white/10 px-3 text-base text-white placeholder:text-slate-400"
                  />
                )}
              </Section>
            )}
            <Section title="Clip length">
              <label className="flex min-h-11 items-center gap-3">
                <input
                  type="range"
                  min={MIN_SECONDS}
                  max={MAX_SECONDS}
                  step={1}
                  value={duration}
                  onChange={(event) => setDuration(Number(event.target.value))}
                  aria-label="Clip length in seconds"
                  data-testid="beloved-video-length"
                  className="h-11 min-w-0 flex-1 accent-rose-500"
                />
                <span className="w-20 text-right text-sm tabular-nums">{duration} seconds</span>
              </label>
              {durationReason && (
                <p className="mt-1 text-xs text-rose-200/80" data-testid="beloved-video-duration-reason">
                  {durationReason}
                </p>
              )}
            </Section>
            {mode === 'keyframes' && (
              <Section title={`Order of the ${sequence.length} photos`}>
                <ol className="flex gap-3 overflow-x-auto pb-2" data-testid="beloved-video-order">
                  {sequence.map((id, at) => {
                    const photo = workingPhotos.find((p) => p.id === id)!;
                    return (
                      <li key={id} className="shrink-0">
                        <div className="relative">
                          {photo.url ? (
                            <img src={photo.url} alt={photo.name} className="h-20 w-20 rounded-xl object-cover" />
                          ) : (
                            <div className="h-20 w-20 animate-pulse rounded-xl bg-white/10" aria-label={photo.name} />
                          )}
                          <span className="absolute left-1.5 top-1.5 rounded-full bg-black/70 px-2 text-xs font-semibold">{at + 1}</span>
                        </div>
                        <div className="mt-1 flex justify-between gap-1">
                          <button
                            type="button"
                            disabled={at === 0}
                            onClick={() => move(at, at - 1)}
                            aria-label={`Move picture ${at + 1} earlier`}
                            className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/10 hover:bg-white/15 disabled:opacity-30"
                          >
                            <ArrowLeft size={16} aria-hidden />
                          </button>
                          <button
                            type="button"
                            disabled={at === sequence.length - 1}
                            onClick={() => move(at, at + 1)}
                            aria-label={`Move picture ${at + 1} later`}
                            className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/10 hover:bg-white/15 disabled:opacity-30"
                          >
                            <ArrowRight size={16} aria-hidden />
                          </button>
                          <button
                            type="button"
                            disabled={sequence.length <= 2}
                            onClick={() => remove(id)}
                            aria-label={`Remove ${photo.name}`}
                            className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/10 text-slate-300 hover:bg-rose-600 hover:text-white disabled:opacity-30"
                          >
                            <X size={16} aria-hidden />
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </Section>
            )}
            {mode === 'reference' && (
              <Section title={`Reference photos (${workingPhotos.length})`}>
                {workingPhotos.length === 1 && (
                  <div className="mb-3 rounded-2xl border border-rose-400/20 bg-rose-500/10 p-3">
                    <label className="flex min-h-11 items-center gap-3">
                      <input
                        type="checkbox"
                        checked={startFromPhoto}
                        onChange={(event) => setStartFromPhoto(event.target.checked)}
                        className="h-5 w-5 shrink-0 accent-rose-500"
                        data-testid="beloved-video-start-from-photo"
                      />
                      <span className="text-sm font-semibold text-rose-50">Start from this exact photo</span>
                    </label>
                    <p className="mt-1 text-xs text-slate-300" data-testid="beloved-video-start-from-photo-hint">
                      {startFromPhoto
                        ? 'The scene opens on this photo and brings the moment to life.'
                        : 'Reimagine this photo as a fresh scene instead.'}
                    </p>
                  </div>
                )}
                <ul className="flex gap-3 overflow-x-auto pb-2" data-testid="beloved-video-reference-photos">
                  {workingPhotos.map((photo) => (
                    <li key={photo.id} className="shrink-0">
                      {photo.url ? (
                        <img src={photo.url} alt={photo.name} className="h-20 w-20 rounded-xl object-cover" />
                      ) : (
                        <div className="h-20 w-20 animate-pulse rounded-xl bg-white/10" aria-label={photo.name} />
                      )}
                      <button
                        type="button"
                        disabled={workingPhotos.length <= 1}
                        onClick={() => remove(photo.id)}
                        aria-label={`Remove ${photo.name}`}
                        className="mt-1 flex h-11 w-full items-center justify-center gap-1.5 rounded-xl bg-white/10 text-xs font-semibold text-slate-300 hover:bg-rose-600 hover:text-white disabled:opacity-30"
                      >
                        <X size={14} aria-hidden />
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
            {result && (
              <Section title="Your scene">
                {result.kind === 'video' ? (
                  <video controls playsInline preload="metadata" poster={posterUrl} src={previewUrl ?? undefined} className="w-full rounded-xl" data-testid="beloved-video-preview" />
                ) : (
                  <img src={previewUrl ?? undefined} alt="Your scene as a GIF" className="w-full rounded-xl" data-testid="beloved-video-preview" />
                )}
                <div className="mt-3 rounded-2xl border border-white/10 bg-white/5 p-3" data-testid="beloved-video-destinations">
                  <p className="text-xs text-slate-300">
                    Nothing is added automatically. Choose where to keep this scene, download it, or close to discard it.
                  </p>
                  <div className="mt-2 flex flex-col gap-1">
                    <label className="flex min-h-11 items-center gap-3">
                      <input
                        type="checkbox"
                        checked={saveToGallery}
                        onChange={(event) => setSaveToGallery(event.target.checked)}
                        className="h-5 w-5 shrink-0 accent-rose-500"
                        data-testid="beloved-video-dest-gallery"
                      />
                      <span className="text-sm font-medium text-white">Add to gallery</span>
                    </label>
                    <label className="flex min-h-11 items-center gap-3">
                      <input
                        type="checkbox"
                        checked={sendToChat}
                        onChange={(event) => setSendToChat(event.target.checked)}
                        className="h-5 w-5 shrink-0 accent-rose-500"
                        data-testid="beloved-video-dest-chat"
                      />
                      <span className="text-sm font-medium text-white">Send to chat</span>
                    </label>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={download}
                      data-testid="beloved-video-download"
                      className="flex min-h-11 items-center justify-center gap-2 rounded-xl bg-white/10 px-3 text-sm font-semibold text-white hover:bg-white/15"
                    >
                      <Download size={16} aria-hidden /> Download
                    </button>
                    <button
                      type="button"
                      onClick={() => void make()}
                      disabled={!canMake || saving}
                      data-testid="beloved-video-remake"
                      className="flex min-h-11 items-center justify-center rounded-xl bg-white/10 px-3 text-sm font-semibold text-slate-200 hover:bg-white/15 disabled:opacity-40"
                    >
                      Create another
                    </button>
                  </div>
                </div>
              </Section>
            )}
          </fieldset>
        </div>
        <footer className="shrink-0 border-t border-white/10 px-4 pb-[max(0.75rem,var(--safe-bottom))] pt-3">
          {problem && <p role="alert" className="mb-2 text-sm text-rose-200">{problem}</p>}
          {generating ? (
            <div className="flex items-center gap-3">
              <div className="min-w-0 flex-1" role="status">
                <p className="flex items-center gap-2 text-sm">
                  <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Creating your scene...
                </p>
                {backed && (
                  <p className="mt-0.5 text-xs text-slate-400">
                    You can switch tabs while this renders; unlocking brings you right back here.
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={stop}
                data-testid="beloved-video-stop"
                className="min-h-11 rounded-2xl bg-white/10 px-4 text-sm font-semibold hover:bg-white/15"
              >
                Stop
              </button>
            </div>
          ) : result ? (
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving || !hasDestination}
              data-testid="beloved-video-save"
              className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-rose-600 px-3 text-base font-bold shadow-lg shadow-rose-900/30 transition hover:bg-rose-500 disabled:opacity-50"
            >
              {saving && <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden />}
              {saveLabel}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void make()}
              disabled={!canMake}
              data-testid="beloved-video-make"
              className="flex min-h-14 w-full items-center justify-center rounded-2xl bg-rose-600 text-lg font-bold shadow-lg shadow-rose-900/30 transition hover:bg-rose-500 disabled:opacity-50"
            >
              Create scene
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}

export default BelovedVideoStudio;
