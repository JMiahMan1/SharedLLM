/**
 * Create an AI short video or GIF from chosen photos.
 *
 * Options: reference photos or keyframes (2+ ordered), output format
 * (Short Video or GIF), a motion prompt, an optional audio prompt (video
 * only), and the clip length. The generation is an ephemeral gateway job;
 * this component asks the api, shows the finished clip's preview, and lets the
 * person choose whether to add it to the gallery, send it to the chat, both,
 * download it locally, or close without storing it.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Download, Loader2, X } from 'lucide-react';
import { useBackCloses } from '../../hooks/useBackCloses';
import { api, type VideoJobResult } from '../../services/api';
import { fromBase64 } from '../../lib/privateChatCrypto';
import { readClip } from '../../lib/privateVideoMedia';

/** A chosen photo: a data URL of a decrypted photo. */
export interface BelovedVideoPhoto {
  url: string;
  name: string;
}

interface WorkingPhoto extends BelovedVideoPhoto {
  /** Stable identity for the session, so a removed photo cannot be moved. */
  id: number;
}

export type BelovedVideoMode = 'reference' | 'keyframes';
export type BelovedVideoOutputFormat = 'video' | 'gif';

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

/** Where the person chose to store the finished clip (nothing is chosen automatically). */
export interface BelovedVideoDestination {
  gallery: boolean;
  chat: boolean;
}

export interface BelovedVideoStudioProps {
  /** The chosen photos, as data URLs. */
  photos: BelovedVideoPhoto[];
  /** Called when the person closes the studio without saving the clip. */
  onCancel: () => void;
  /** Receives the finished clip and the chosen destination(s). */
  onMake: (result: BelovedVideoResult, destination: BelovedVideoDestination) => void | Promise<void>;
}

const MIN_SECONDS = 1;
const MAX_SECONDS = 10;

const chip = (selected: boolean) =>
  `min-h-11 rounded-xl px-3 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;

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

export function BelovedVideoStudio({ photos, onCancel, onMake }: BelovedVideoStudioProps) {
  const [mode, setMode] = useState<BelovedVideoMode>('reference');
  const [outputFormat, setOutputFormat] = useState<BelovedVideoOutputFormat>('video');
  const [prompt, setPrompt] = useState('');
  const [withAudio, setWithAudio] = useState(false);
  const [audioPrompt, setAudioPrompt] = useState('');
  const [duration, setDuration] = useState(5);
  const [workingPhotos, setWorkingPhotos] = useState<WorkingPhoto[]>(() => photos.map((photo, id) => ({ ...photo, id })));
  const [sequence, setSequence] = useState<number[]>(() => photos.map((_, id) => id));
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const [result, setResult] = useState<BelovedVideoResult | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [saveToGallery, setSaveToGallery] = useState(false);
  const [sendToChat, setSendToChat] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  // Stop only ends the generation; closing the dialog also ends it.
  const stop = () => {
    abortRef.current?.abort();
  };
  const close = () => {
    if (saving) return;
    abortRef.current?.abort();
    onCancel();
  };
  useBackCloses(close);

  const canMake = prompt.trim().length > 0 && (mode === 'reference' || workingPhotos.length >= 2);
  const modeOptions = [
    { id: 'reference', name: 'From reference photos' },
    { id: 'keyframes', name: 'Stitch motion across photos', disabled: workingPhotos.length < 2 },
  ];
  const formatOptions = [
    { id: 'video', name: 'Short Video' },
    { id: 'gif', name: 'GIF' },
  ];

  const move = (from: number, to: number) => {
    if (to < 0 || to >= sequence.length || from === to) return;
    const next = [...sequence];
    next.splice(to, 0, ...next.splice(from, 1));
    setSequence(next);
  };

  const remove = (id: number) => {
    const next = workingPhotos.filter((photo) => photo.id !== id);
    if (!next.length) return;
    if (mode === 'keyframes' && next.length < 2) setMode('reference');
    setWorkingPhotos(next);
    setSequence((current) => current.filter((at) => at !== id));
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

  const make = async () => {
    if (!canMake || generating) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setGenerating(true);
    setProblem('');
    setSaveToGallery(false);
    setSendToChat(false);
    try {
      const payload: Parameters<typeof api.createVideoJob>[0] = {
        mode,
        prompt: prompt.trim(),
        output_format: outputFormat,
        duration_seconds: duration,
      };
      if (mode === 'keyframes') payload.keyframes = sequence.map((id) => workingPhotos.find((p) => p.id === id)!.url);
      else payload.ref_images = workingPhotos.map((photo) => photo.url);
      if (outputFormat === 'video' && withAudio) {
        payload.with_audio = true;
        if (audioPrompt.trim()) payload.audio_prompt = audioPrompt.trim();
      }
      const job: VideoJobResult = await api.createVideoJob(payload, { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (job.status !== 'SUCCESS' || !job.data?.[0]?.b64_json) {
        setProblem(job.message || 'The clip could not be made.');
        return;
      }
      const bytes = fromBase64(job.data[0].b64_json);
      const mime = job.mime || (outputFormat === 'gif' ? 'image/gif' : 'video/mp4');
      const blob = new Blob([bytes], { type: mime });
      if (outputFormat === 'video') {
        const facts = await readClip(blob);
        setResult({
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
        setResult({ kind: 'gif', blob, mime });
      }
      setPreviewUrl(URL.createObjectURL(blob));
    } catch (error) {
      if (!controller.signal.aborted) {
        setProblem(error instanceof Error ? error.message : 'The clip could not be made.');
      }
    } finally {
      setGenerating(false);
      abortRef.current = null;
    }
  };

  return (
    <div className="fixed inset-0 z-[96] flex items-end justify-center bg-black/70 sm:items-center sm:p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Create AI video or GIF"
        data-testid="beloved-video-studio"
        className="flex h-[100dvh] w-full flex-col overflow-hidden bg-slate-950 text-white shadow-2xl sm:h-[94dvh] sm:max-w-md sm:rounded-3xl sm:border sm:border-white/10 lg:h-auto lg:max-h-[94dvh] lg:max-w-4xl"
      >
        <header className="flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-[max(0.75rem,var(--safe-top))]">
          <h2 className="text-lg font-bold">Create AI video or GIF</h2>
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
            <Choice title="Output" options={formatOptions} value={outputFormat} onChange={(id) => setOutputFormat(id as BelovedVideoOutputFormat)} testId="beloved-video-format" />
            <Section title="Motion prompt">
              <textarea
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
                placeholder="Describe the motion or the look"
                aria-label="Motion prompt"
                data-testid="beloved-video-prompt"
                rows={3}
                className="min-h-14 w-full rounded-xl bg-white/10 px-3 py-2 text-base text-white placeholder:text-slate-400"
              />
            </Section>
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
            </Section>
            {mode === 'keyframes' && (
              <Section title={`Order of the ${sequence.length} photos`}>
                <ol className="flex gap-3 overflow-x-auto pb-2" data-testid="beloved-video-order">
                  {sequence.map((id, at) => {
                    const photo = workingPhotos.find((p) => p.id === id)!;
                    return (
                      <li key={id} className="shrink-0">
                        <div className="relative">
                          <img src={photo.url} alt={photo.name} className="h-20 w-20 rounded-xl object-cover" />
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
                <ul className="flex gap-3 overflow-x-auto pb-2" data-testid="beloved-video-reference-photos">
                  {workingPhotos.map((photo) => (
                    <li key={photo.id} className="shrink-0">
                      <img src={photo.url} alt={photo.name} className="h-20 w-20 rounded-xl object-cover" />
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
              <Section title="The clip">
                {result.kind === 'video' ? (
                  <video controls src={previewUrl ?? undefined} className="w-full rounded-xl" data-testid="beloved-video-preview" />
                ) : (
                  <img src={previewUrl ?? undefined} alt="The GIF the AI made" className="w-full rounded-xl" data-testid="beloved-video-preview" />
                )}
                <div className="mt-3 rounded-2xl border border-white/10 bg-white/5 p-3" data-testid="beloved-video-destinations">
                  <p className="text-xs text-slate-300">
                    Nothing is added automatically. Choose where to keep this clip, download it, or close to discard it.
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
                      Make another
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
                  <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Making your clip...
                </p>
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
              Make it
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}

export default BelovedVideoStudio;
