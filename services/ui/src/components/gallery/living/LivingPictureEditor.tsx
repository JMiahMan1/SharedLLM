/**
 * Bring photos to life: choose a style, put the pictures in order, set length,
 * pace, repeat, shape and a caption, and watch the result while choosing.
 * Takes pictures and callbacks only, so any gallery can use it with its own
 * data. The maths and the saving live in src/lib/livingPicture/.
 * No import from beloved/ or private*.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Film, Images, Layers, Loader2, Pause, Play, Sparkles, X } from 'lucide-react';
import { useBackCloses } from '../../../hooks/useBackCloses';
import { drawCaption } from '../../../lib/livingPicture/caption';
import {
  MAX_DURATION_S, MIN_DURATION_S, momentsCanFlow, outputDimensions, phaseAt, prepareLivingPicture, type PreparedFilm,
} from '../../../lib/livingPicture/film';
import { planeToBytes, resizeRgbaCover, type RgbaPlane } from '../../../lib/livingPicture/image';
import type { SaveResult } from '../../../lib/livingPicture/saveLivingPicture';
import type { LivingPictureOptions, LivingPictureStyle } from '../../../lib/livingPicture/types';

export type LivingPictureResult = SaveResult;

export interface LivingPictureEditorProps {
  /** The pictures to bring to life, in the order they were taken. */
  images: RgbaPlane[];
  /** Where the finished film goes, said above the button. */
  note?: string;
  /** Called when the person closes the editor without making a picture. */
  onCancel: () => void;
  /** Receives the finished film. The editor stays busy until it resolves, and shows its error. */
  onMake: (result: LivingPictureResult) => void | Promise<void>;
}

/** Longest side of the preview and of the pictures the style is judged by. */
const PREVIEW_SIDE = 320;
const TEXT_LIMIT = 80;

const STYLES: Array<{ id: LivingPictureStyle; name: string; hint: string; Icon: typeof Film }> = [
  { id: 'moments', name: 'Moments', hint: 'Shots taken seconds apart flow into each other', Icon: Sparkles },
  { id: 'memory', name: 'Memory film', hint: 'Slow camera moves and soft fades, for any pictures', Icon: Images },
  { id: 'depth', name: 'Depth', hint: 'One view that sways gently, from shots taken side by side', Icon: Layers },
];
const PACES = [[0.5, 'Calm'], [1, 'Natural'], [2, 'Lively']] as const;
const LOOPS = [['back-and-forth', 'There and back'], ['round', 'Start again']] as const;
const SHAPES = [['as-taken', 'As taken'], ['square', 'Square'], ['tall', 'Tall'], ['wide', 'Wide']] as const;

const chip = (selected: boolean) =>
  `min-h-11 rounded-xl px-3 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;

function Choice<T extends string | number>({ title, options, value, onChange, testId }: {
  title: string; options: ReadonlyArray<readonly [T, string]>; value: T; onChange: (value: T) => void; testId: string;
}) {
  return (
    <Section title={title}>
      <div className="flex flex-wrap gap-2" role="group" aria-label={title}>
        {options.map(([id, name]) => (
          <button key={id} type="button" aria-pressed={value === id} onClick={() => onChange(id)} className={chip(value === id)} data-testid={`${testId}-${id}`}>
            {name}
          </button>
        ))}
      </div>
    </Section>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-5">
      <h3 className="mb-2 text-sm font-semibold text-rose-100">{title}</h3>
      {children}
    </section>
  );
}

function Thumb({ image }: { image: RgbaPlane }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    ref.current?.getContext('2d')?.putImageData(new ImageData(planeToBytes(image), image.width, image.height), 0, 0);
  }, [image]);
  return <canvas ref={ref} width={image.width} height={image.height} className="h-24 w-24 rounded-xl object-cover" aria-hidden />;
}

interface Judged { order: number[]; moments: boolean; depth: boolean }

export function LivingPictureEditor({ images, note, onCancel, onMake }: LivingPictureEditorProps) {
  const reduced = useMemo(() => typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches, []);
  const small = useMemo(() => images.map((image) => {
    const { width, height } = outputDimensions(image.width, image.height, 'as-taken', PREVIEW_SIDE);
    return resizeRgbaCover(image, width, height);
  }), [images]);
  const [order, setOrder] = useState(() => images.map((_, i) => i));
  const [options, setOptions] = useState<LivingPictureOptions>({
    style: 'memory', duration: 6, speed: 1, loop: 'back-and-forth', shape: 'as-taken', text: '', date: '',
  });
  const [styleChosen, setStyleChosen] = useState(false);
  const [judged, setJudged] = useState<Judged | null>(null);
  const [film, setFilm] = useState<PreparedFilm | null>(null);
  const [playing, setPlaying] = useState(!reduced);
  const [progress, setProgress] = useState<number | null>(null);
  const [problem, setProblem] = useState('');
  const [dragged, setDragged] = useState<number | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const atRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const change = (next: Partial<LivingPictureOptions>) => setOptions((now) => ({ ...now, ...next }));
  const saving = progress !== null;
  const { style, shape } = options;
  const judging = judged?.order !== order;

  // What these pictures can carry. It takes a moment, so the editor is on the screen first.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const sequence = order.map((i) => small[i]);
      const { width, height } = sequence[0];
      const moments = momentsCanFlow(sequence.map((image) => resizeRgbaCover(image, width, height))).ok;
      const depth = !prepareLivingPicture(sequence, { style: 'depth', duration: 4, speed: 1, loop: 'round', shape: 'as-taken' }, width, height).unavailableReason;
      setJudged({ order, moments, depth });
      setOptions((now) => {
        const wanted = !styleChosen && moments ? 'moments' : now.style;
        const possible = wanted === 'moments' ? moments : wanted === 'depth' ? depth : true;
        return { ...now, style: possible ? wanted : 'memory' };
      });
    }, 30);
    return () => window.clearTimeout(timer);
  }, [order, small, styleChosen]);

  useEffect(() => {
    if (judging) return undefined;
    const timer = window.setTimeout(() => {
      const sequence = order.map((i) => small[i]);
      const { width, height } = outputDimensions(sequence[0].width, sequence[0].height, shape, PREVIEW_SIDE);
      const next = prepareLivingPicture(sequence, { style, shape, duration: 4, speed: 1, loop: 'round' }, width, height);
      setFilm(next.unavailableReason ? null : next);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [judging, order, small, style, shape]);

  // Play the preview, or show the frame it was stopped at.
  useEffect(() => {
    const ctx = canvasRef.current?.getContext('2d');
    if (!film || !ctx) return undefined;
    const draw = () => {
      const plane = film.renderAt(phaseAt(atRef.current, { ...options, style: film.style }, order.length));
      ctx.putImageData(new ImageData(planeToBytes(plane), plane.width, plane.height), 0, 0);
      drawCaption(ctx, plane.width, plane.height, options);
    };
    draw();
    if (!playing || saving) return undefined;
    let frame = 0;
    let last = performance.now();
    const step = (now: number) => {
      if (now - last >= 40) {
        atRef.current = (atRef.current + (now - last) / 1000 / options.duration) % 1;
        last = now;
        draw();
      }
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [film, options, order.length, playing, saving]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const move = (from: number, to: number) => {
    if (to < 0 || to >= order.length || from === to) return;
    const next = [...order];
    next.splice(to, 0, ...next.splice(from, 1));
    setOrder(next);
  };

  const cancel = () => {
    if (abortRef.current) abortRef.current.abort();
    else onCancel();
  };

  useBackCloses(onCancel);

  const make = async () => {
    const controller = new AbortController();
    abortRef.current = controller;
    setProblem('');
    setProgress(0);
    try {
      const { runSaving } = await import('../../../lib/livingPicture/saveLivingPicture');
      const result = await runSaving(order.map((i) => images[i]), options, controller.signal, setProgress);
      if (controller.signal.aborted) return;
      // From here it is being stored; that is not interrupted half-way.
      abortRef.current = null;
      await onMake(result);
    } catch (error) {
      if (!controller.signal.aborted) setProblem(error instanceof Error ? error.message : 'The living picture could not be made.');
    } finally {
      abortRef.current = null;
      setProgress(null);
    }
  };

  const possible = (id: LivingPictureStyle) => id === 'memory' || Boolean(judged?.[id]);
  const busy = judging || !film;

  return (
    <div className="fixed inset-0 z-[96] flex items-end justify-center bg-black/70 sm:items-center sm:p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Bring to life"
        data-testid="living-picture-editor"
        className="flex h-[100dvh] w-full flex-col overflow-hidden bg-slate-950 text-white shadow-2xl sm:h-[94dvh] sm:max-w-md sm:rounded-3xl sm:border sm:border-white/10 lg:h-auto lg:max-h-[94dvh] lg:max-w-4xl"
      >
        <header className="flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-[max(0.75rem,var(--safe-top))]">
          <h2 className="text-lg font-bold">Bring to life</h2>
          <button
            type="button" onClick={cancel} aria-label="Close" data-testid="living-picture-editor-close"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-300 hover:bg-white/10"
          >
            <X size={20} aria-hidden />
          </button>
        </header>
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <div className="relative mx-4 flex shrink-0 items-center justify-center overflow-hidden rounded-2xl bg-black lg:mb-4 lg:w-1/2 lg:self-stretch">
            <canvas
              ref={canvasRef}
              width={film?.width ?? 320}
              height={film?.height ?? 240}
              data-testid="living-picture-preview"
              aria-label="Preview of the living picture"
              role="img"
              className="h-[34dvh] max-w-full object-contain lg:h-[56dvh]"
            />
            {busy && (
              <p className="absolute inset-0 flex items-center justify-center gap-2 bg-black/50 text-sm" role="status">
                <Loader2 size={18} className="animate-spin" aria-hidden /> Looking at your pictures
              </p>
            )}
            <button
              type="button" onClick={() => setPlaying((now) => !now)} disabled={busy || saving}
              aria-pressed={playing} aria-label={playing ? 'Pause preview' : 'Play preview'} data-testid="living-picture-editor-play-preview"
              className="absolute right-2 top-2 flex h-11 w-11 items-center justify-center rounded-full bg-black/60 hover:bg-black/80 disabled:opacity-50"
            >
              {playing ? <Pause size={18} className="fill-current" aria-hidden /> : <Play size={18} className="fill-current" aria-hidden />}
            </button>
          </div>
          <fieldset disabled={saving} className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-4 disabled:opacity-60 lg:pt-0 [&>section:first-of-type]:mt-3 lg:[&>section:first-of-type]:mt-0">
            <Section title="Style">
              <div className="space-y-2" role="group" aria-label="Style">
                {STYLES.map(({ id, name, hint, Icon }) => (
                  <button
                    key={id} type="button" aria-pressed={style === id} disabled={!possible(id)} data-testid={`living-picture-editor-style-${id}`}
                    onClick={() => { setStyleChosen(true); change({ style: id }); }}
                    className={`flex min-h-14 w-full items-center gap-3 rounded-2xl border px-3 py-2 text-left transition disabled:opacity-55 ${style === id ? 'border-rose-400 bg-rose-500/20' : 'border-white/10 bg-white/5 hover:bg-white/10'}`}
                  >
                    <Icon size={20} className="shrink-0 text-rose-200" aria-hidden />
                    <span className="min-w-0">
                      <span className="block text-sm font-semibold">{name}</span>
                      <span className="block text-xs text-slate-300">
                        {!judged || possible(id) ? hint : id === 'moments' ? 'These pictures are too different for this one' : 'These pictures do not show enough depth'}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </Section>
            <Section title={`Order of the ${order.length} pictures`}>
              <ol className="flex gap-3 overflow-x-auto pb-2" data-testid="living-picture-editor-order">
                {order.map((index, at) => (
                  <li
                    key={index} draggable={!saving}
                    onDragStart={() => setDragged(at)} onDragEnd={() => setDragged(null)}
                    onDragOver={(event) => event.preventDefault()}
                    onDrop={(event) => { event.preventDefault(); if (dragged !== null) move(dragged, at); setDragged(null); }}
                    className={`shrink-0 ${dragged === at ? 'opacity-50' : ''}`}
                  >
                    <div className="relative">
                      <Thumb image={small[index]} />
                      <span className="absolute left-1.5 top-1.5 rounded-full bg-black/70 px-2 text-xs font-semibold">{at + 1}</span>
                    </div>
                    <div className="mt-1 flex justify-between">
                      <button type="button" disabled={at === 0} onClick={() => move(at, at - 1)} aria-label={`Move picture ${at + 1} earlier`} className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/10 hover:bg-white/15 disabled:opacity-30">
                        <ArrowLeft size={16} aria-hidden />
                      </button>
                      <button type="button" disabled={at === order.length - 1} onClick={() => move(at, at + 1)} aria-label={`Move picture ${at + 1} later`} className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/10 hover:bg-white/15 disabled:opacity-30">
                        <ArrowRight size={16} aria-hidden />
                      </button>
                    </div>
                  </li>
                ))}
              </ol>
            </Section>
            <Section title="Length">
              <label className="flex min-h-11 items-center gap-3">
                <input
                  type="range" min={MIN_DURATION_S} max={MAX_DURATION_S} step={1} value={options.duration} data-testid="living-picture-editor-length"
                  onChange={(event) => change({ duration: Number(event.target.value) })}
                  aria-label="Length in seconds" className="h-11 min-w-0 flex-1 accent-rose-500"
                />
                <span className="w-24 text-right text-sm tabular-nums">{options.duration} seconds</span>
              </label>
            </Section>
            {style !== 'memory' && (
              <Choice title="Pace" options={PACES} value={options.speed} onChange={(speed) => change({ speed })} testId="living-picture-editor-pace" />
            )}
            <Choice title="Repeat" options={LOOPS} value={options.loop} onChange={(loop) => change({ loop })} testId="living-picture-editor-loop" />
            <Choice title="Shape" options={SHAPES} value={options.shape} onChange={(next) => change({ shape: next })} testId="living-picture-editor-shape" />
            <Section title="Caption">
              <input
                type="text" value={options.text} maxLength={TEXT_LIMIT} placeholder="A line of text, if you like" aria-label="Text on the picture"
                data-testid="living-picture-editor-text" onChange={(event) => change({ text: event.target.value })}
                className="min-h-11 w-full rounded-xl bg-white/10 px-3 text-base text-white placeholder:text-slate-400"
              />
              <label className="mt-2 flex min-h-11 items-center gap-3 rounded-xl bg-white/10 px-3 text-sm">
                <span>Date</span>
                <input
                  type="date" value={options.date} onChange={(event) => change({ date: event.target.value })} aria-label="Date on the picture"
                  className="min-h-11 min-w-0 flex-1 bg-transparent text-base text-white [color-scheme:dark]"
                />
              </label>
            </Section>
          </fieldset>
        </div>
        <footer className="shrink-0 border-t border-white/10 px-4 pb-[max(0.75rem,var(--safe-bottom))] pt-3">
          {problem && <p role="alert" className="mb-2 text-sm text-rose-200">{problem}</p>}
          {saving ? (
            <div className="flex items-center gap-3">
              <div className="min-w-0 flex-1" role="status">
                <p className="text-sm">{progress < 1 ? `Making your film, ${Math.round(progress * 100)}%` : 'Keeping it safe in the gallery'}</p>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-white/15">
                  <div className="h-full rounded-full bg-rose-500 transition-[width]" style={{ width: `${progress * 100}%` }} />
                </div>
              </div>
              <button type="button" disabled={progress >= 1} onClick={cancel} data-testid="living-picture-editor-stop" className="min-h-11 rounded-2xl bg-white/10 px-4 text-sm font-semibold hover:bg-white/15 disabled:opacity-40">Stop</button>
            </div>
          ) : (
            <>
            {note && <p className="mb-2 text-center text-xs text-slate-300">{note}</p>}
            <button
              type="button" onClick={() => void make()} disabled={busy} data-testid="living-picture-editor-make"
              className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-rose-600 text-lg font-bold shadow-lg shadow-rose-900/30 transition hover:bg-rose-500 disabled:opacity-50"
            >
              <Film size={20} aria-hidden /> Make it
            </button>
            </>
          )}
        </footer>
      </div>
    </div>
  );
}
