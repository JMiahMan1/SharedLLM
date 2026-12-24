/**
 * Living picture editor: select style, order pictures, set duration/speed/loop/shape/text,
 * and preview/render a living picture from the camera photos.
 * Pure maths lives in services/ui/src/lib/livingPicture/; this component only
 * wires the UI and calls those functions.
 * No import from beloved/ or private*.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Pause, Play, X } from 'lucide-react';
import type { LivingPictureOptions, LivingPictureStyle, LivingPictureLoop, LivingPictureShape } from '../../../lib/livingPicture/types';
import { prepareLivingPicture, normaliseOptions, momentsCanFlow, type PreparedFilm } from '../../../lib/livingPicture/film';
import { planeToBytes } from '../../../lib/livingPicture/image';
import type { RgbaPlane } from '../../../lib/livingPicture/image';

export interface LivingPictureResult {
  blob: Blob;
  mime: string;
  width: number;
  height: number;
  duration: number;
  mode: 'mp4' | 'webm' | 'gif';
}

export interface LivingPictureEditorProps {
  /** Pictures to merge, already resized to the same size and brightness-evened. */
  images: RgbaPlane[];
  /** Called when the user closes the editor without making a picture. */
  onCancel: () => void;
  /** Called when the user clicks "Make it". Receives the encoded film. */
  onMake: (result: LivingPictureResult) => void | Promise<void>;
}

/** Touch target floor: 44 px. */
const TOUCH = 'min-h-[44px] min-w-[44px]';

/** The living picture editor component. */
export function LivingPictureEditor({
  images: imagesIn,
  onCancel,
  onMake,
}: LivingPictureEditorProps) {
  const [order, setOrder] = useState<number[]>(imagesIn.map((_, i) => i));
  const prefersReduced = useMemo(
    () => typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches,
    [],
  );
  const [previewPlaying, setPreviewPlaying] = useState(!prefersReduced);
  const [saving, setSaving] = useState(false);
  const previewRef = useRef<HTMLCanvasElement>(null);
  const frameRef = useRef<number>(0);
  const abortRef = useRef<AbortController | null>(null);

  const images = useMemo(() => order.map((i) => imagesIn[i]).filter(Boolean), [order, imagesIn]);

  const styleCaps = useMemo(() => {
    if (images.length < 2) return { moments: false, depth: images.length >= 2 };
    return { moments: momentsCanFlow(images).ok, depth: images.length >= 2 };
  }, [images]);

  const [options, setOptions] = useState<LivingPictureOptions>(() => {
    const canFlow = imagesIn.length >= 2 ? momentsCanFlow(imagesIn).ok : false;
    return normaliseOptions({
      style: canFlow ? 'moments' : 'memory',
      duration: 5,
      speed: 1,
      loop: 'back-and-forth',
      shape: 'as-taken',
      text: '',
      date: '',
    });
  });

  const effectiveStyle: LivingPictureStyle = (options.style === 'moments' && !styleCaps.moments) ? 'memory' : options.style;
  const effectiveOptions = useMemo(() => ({ ...options, style: effectiveStyle }), [options, effectiveStyle]);

  const previewFilm = useMemo(() => {
    if (images.length < 1) return null;
    const longSide = Math.max(...images.map((img) => Math.max(img.width, img.height)));
    const scale = Math.min(340 / Math.max(1, longSide), 1);
    const width = Math.max(2, Math.floor(images[0].width * scale / 2) * 2);
    const height = Math.max(2, Math.floor(images[0].height * scale / 2) * 2);
    return { film: prepareLivingPicture(images, effectiveOptions, width, height), width, height };
  }, [images, effectiveOptions]);
  const previewError = previewFilm?.film.unavailableReason || '';

  const playingRef = useRef(false);
  const startRef = useRef<number>(0);
  const optionsRef = useRef(options);
  useEffect(() => {
    optionsRef.current = options;
  }, [options]);

  useEffect(() => () => {
    abortRef.current?.abort();
  }, []);

  function drawFrame(canvas: HTMLCanvasElement, ctx: CanvasRenderingContext2D, film: PreparedFilm, phase: number): void {
    if (film.unavailableReason) {
      ctx.fillStyle = '#334155';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = '#94a3b8';
      ctx.font = '12px system-ui';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(film.unavailableReason, canvas.width / 2, canvas.height / 2);
      return;
    }
    const plane = film.renderAt(phase);
    const bytes = planeToBytes(plane);
    const imageData = new ImageData(bytes, plane.width, plane.height);
    ctx.putImageData(imageData, 0, 0);
  }

  const stopPreview = useCallback(() => {
    playingRef.current = false;
    setPreviewPlaying(false);
    if (frameRef.current) cancelAnimationFrame(frameRef.current);
  }, []);

  // Draw the preview film to the canvas (external system).
  useEffect(() => {
    if (!previewFilm) return;
    const canvas = previewRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    canvas.width = previewFilm.width;
    canvas.height = previewFilm.height;
    const film = previewFilm.film;

    const animate = () => {
      if (!playingRef.current) return;
      const now = Date.now();
      const opts = normaliseOptions(optionsRef.current);
      const duration = Math.max(0.1, opts.duration / opts.speed);
      const phase = (((now - startRef.current) / 1000) % duration) / duration;
      drawFrame(canvas, ctx, film, phase);
      frameRef.current = requestAnimationFrame(animate);
    };

    // Reduced motion: preview waits for Play.
    if (prefersReduced || !previewPlaying) {
      playingRef.current = false;
      cancelAnimationFrame(frameRef.current);
      drawFrame(canvas, ctx, film, 0);
      return () => {
        playingRef.current = false;
        cancelAnimationFrame(frameRef.current);
      };
    }
    playingRef.current = true;
    startRef.current = Date.now();
    animate();
    return () => {
      playingRef.current = false;
      cancelAnimationFrame(frameRef.current);
    };
  }, [previewFilm, prefersReduced, previewPlaying]);

  const handleStyle = useCallback((style: LivingPictureStyle) => {
    stopPreview();
    setOptions((o) => ({ ...o, style }));
  }, [stopPreview]);

  const handleLoop = useCallback((loop: LivingPictureLoop) => {
    stopPreview();
    setOptions((o) => ({ ...o, loop }));
  }, [stopPreview]);

  const handleShape = useCallback((shape: LivingPictureShape) => {
    stopPreview();
    setOptions((o) => ({ ...o, shape }));
  }, [stopPreview]);

  const handleDuration = useCallback((value: number) => {
    setOptions((o) => ({ ...o, duration: Math.max(2, Math.min(30, value)) }));
  }, []);

  const handleSpeed = useCallback((value: number) => {
    setOptions((o) => ({ ...o, speed: Math.max(0.5, Math.min(2, value)) }));
  }, []);

  const handleText = useCallback((value: string) => {
    setOptions((o) => ({ ...o, text: value }));
  }, []);

  const handleDate = useCallback((value: string) => {
    setOptions((o) => ({ ...o, date: value }));
  }, []);

  const movePicture = useCallback((from: number, to: number) => {
    stopPreview();
    setOrder((curr) => {
      const next = [...curr];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      return next;
    });
  }, [stopPreview]);

  const handleTogglePlay = useCallback(() => {
    if (!previewFilm || previewFilm.film.unavailableReason) return;
    if (previewPlaying) {
      stopPreview();
    } else {
      setPreviewPlaying(true);
    }
  }, [previewFilm, previewPlaying, stopPreview]);

  const handleCancel = useCallback(() => {
    if (saving) {
      abortRef.current?.abort();
      stopPreview();
      onCancel();
      return;
    }
    stopPreview();
    onCancel();
  }, [saving, stopPreview, onCancel]);

  const handleMake = useCallback(async () => {
    if (images.length < 2) return;
    stopPreview();
    setSaving(true);
    const controller = new AbortController();
    abortRef.current = controller;
    const onBeforeUnload = () => controller.abort();
    window.addEventListener('beforeunload', onBeforeUnload);
    try {
      const result = await new Promise<LivingPictureResult>((resolve, reject) => {
        const timeout = setTimeout(() => controller.abort(), 120_000);
        import('../../../lib/livingPicture/saveLivingPicture').then(({ runSaving }) => {
          void runSaving(images, effectiveOptions, controller.signal)
            .then((r) => {
              clearTimeout(timeout);
              const mime = r.blob.type || (r.mode === 'gif' ? 'image/gif' : r.mode === 'mp4' ? 'video/mp4' : 'video/webm');
              resolve({ blob: r.blob, mime, width: r.width, height: r.height, duration: r.duration, mode: r.mode });
            })
            .catch((error) => {
              clearTimeout(timeout);
              reject(error);
            });
        }).catch(reject);
      });
      await onMake(result);
    } catch (error) {
      if (controller.signal.aborted) {
        // Cancelled or page closing - leave quietly.
      } else {
        const message = error instanceof Error ? error.message : 'Something went wrong while making the living picture.';
        window.alert(`Could not make the living picture: ${message}`);
      }
    } finally {
      window.removeEventListener('beforeunload', onBeforeUnload);
      abortRef.current = null;
      setSaving(false);
    }
  }, [images, effectiveOptions, onMake, stopPreview]);

  useEffect(() => () => stopPreview(), [stopPreview]);

  const isMoments = effectiveStyle === 'moments';
  const styleSelected = (s: LivingPictureStyle) => effectiveStyle === s;
  const loopSelected = (l: LivingPictureLoop) => options.loop === l;
  const shapeSelected = (sh: LivingPictureShape) => options.shape === sh;

  return (
    <div
      className="fixed inset-0 z-[95] bg-slate-950/95 backdrop-blur overflow-y-auto overscroll-contain"
      role="dialog"
      aria-modal="true"
      aria-label="Living picture editor"
      data-testid="living-picture-editor"
    >
      <div className="min-h-full flex items-start sm:items-center justify-center p-4">
        <div className="bg-slate-900 rounded-3xl p-6 max-w-md w-full shadow-2xl">

        <div className="flex items-center justify-between mb-4">
          <h2 className="text-xl font-bold text-white">Living Picture</h2>
          <button
            type="button"
            onClick={handleCancel}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-300 hover:text-white hover:bg-slate-800 transition"
            aria-label="Close editor"
            data-testid="living-picture-editor-close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Style picker */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Style</h3>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => handleStyle('moments')}
              disabled={!styleCaps.moments || isMoments}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors disabled:opacity-50 disabled:pointer-events-none ${
                isMoments ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={isMoments}
              data-testid="living-picture-editor-style-moments"
            >
              Moments (film flow)
            </button>
            <button
              type="button"
              onClick={() => handleStyle('memory')}
              disabled={styleSelected('memory')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors disabled:opacity-50 disabled:pointer-events-none ${
                styleSelected('memory') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={styleSelected('memory')}
              data-testid="living-picture-editor-style-memory"
            >
              Memory film
            </button>
            <button
              type="button"
              onClick={() => handleStyle('depth')}
              disabled={!styleCaps.depth || styleSelected('depth')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors disabled:opacity-50 disabled:pointer-events-none ${
                styleSelected('depth') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={styleSelected('depth')}
              data-testid="living-picture-editor-style-depth"
            >
              Depth
            </button>
          </div>
          {!styleCaps.moments && images.length >= 2 && (
            <p className="text-slate-400 text-xs mt-1">Moments needs pictures taken seconds apart; memory film can still join them.</p>
          )}
        </div>

        {/* Picture ordering */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Pictures ({images.length})</h3>
          <p className="text-slate-400 text-xs mb-2">Drag to reorder or use the buttons below.</p>
          <div className="flex gap-2 mb-2">
            <button
              type="button"
              onClick={() => movePicture(0, order.length - 1)}
              className={`rounded-2xl px-3 py-2 text-sm font-medium text-slate-300 hover:text-white hover:bg-slate-800 transition ${TOUCH}`}
              aria-label="Move first picture to the end"
              data-testid="living-picture-editor-reorder-first-to-last"
            >
              Move first to end
            </button>
            <button
              type="button"
              onClick={() => movePicture(order.length - 1, 0)}
              className={`rounded-2xl px-3 py-2 text-sm font-medium text-slate-300 hover:text-white hover:bg-slate-800 transition ${TOUCH}`}
              aria-label="Move last picture to the start"
              data-testid="living-picture-editor-reorder-last-to-first"
            >
              Move last to front
            </button>
          </div>
        </div>

        {/* Length, speed */}
        <div className="grid grid-cols-2 gap-4 mb-4">
          <div>
            <label className="text-sm text-slate-300 block mb-1">Length (seconds)</label>
            <input
              type="number"
              min="2"
              max="30"
              value={options.duration}
              onChange={(e) => handleDuration(Number(e.target.value))}
              className={`w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500 ${TOUCH}`}
              aria-label="Film length in seconds"
            />
          </div>
          <div>
            <label className="text-sm text-slate-300 block mb-1">Speed</label>
            <input
              type="number"
              min="0.5"
              max="2"
              step="0.1"
              value={options.speed}
              onChange={(e) => handleSpeed(parseFloat(e.target.value) || 1)}
              className={`w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500 ${TOUCH}`}
              aria-label="Playback speed multiplier"
            />
          </div>
        </div>

        {/* Loop */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Loop</h3>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => handleLoop('back-and-forth')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                loopSelected('back-and-forth') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={loopSelected('back-and-forth')}
              data-testid="living-picture-editor-loop-back-and-forth"
            >
              Back-and-forth
            </button>
            <button
              type="button"
              onClick={() => handleLoop('round')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                loopSelected('round') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={loopSelected('round')}
              data-testid="living-picture-editor-loop-round"
            >
              Round
            </button>
          </div>
        </div>

        {/* Shape */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Shape</h3>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => handleShape('as-taken')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                shapeSelected('as-taken') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={shapeSelected('as-taken')}
              data-testid="living-picture-editor-shape-as-taken"
            >
              As taken
            </button>
            <button
              type="button"
              onClick={() => handleShape('square')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                shapeSelected('square') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={shapeSelected('square')}
              data-testid="living-picture-editor-shape-square"
            >
              Square
            </button>
            <button
              type="button"
              onClick={() => handleShape('tall')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                shapeSelected('tall') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={shapeSelected('tall')}
              data-testid="living-picture-editor-shape-tall"
            >
              Tall
            </button>
            <button
              type="button"
              onClick={() => handleShape('wide')}
              className={`rounded-2xl px-3 py-2 text-sm font-medium transition-colors ${
                shapeSelected('wide') ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              } ${TOUCH}`}
              aria-pressed={shapeSelected('wide')}
              data-testid="living-picture-editor-shape-wide"
            >
              Wide
            </button>
          </div>
        </div>

        {/* Text and date */}
        <div className="grid grid-cols-2 gap-4 mb-4">
          <div>
            <label className="text-sm text-slate-300 block mb-1">Optional text</label>
            <input
              type="text"
              value={options.text || ''}
              onChange={(e) => handleText(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
              aria-label="Optional text overlay"
            />
          </div>
          <div>
            <label className="text-sm text-slate-300 block mb-1">Optional date</label>
            <input
              type="date"
              value={options.date || ''}
              onChange={(e) => handleDate(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
              aria-label="Optional date label"
            />
          </div>
        </div>

        {/* Live preview */}
        <div className="mb-4">
          <div className="flex items-center justify-between mb-2">
            <h3 className="text-sm font-semibold text-slate-300">Live preview</h3>
            <button
              type="button"
              onClick={handleTogglePlay}
              className={`rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
                previewPlaying ? 'bg-indigo-600 text-white' : 'bg-slate-800 text-slate-300 hover:text-white hover:bg-slate-700'
              } ${TOUCH}`}
              aria-pressed={previewPlaying}
              aria-label={previewPlaying ? 'Pause preview' : 'Play preview'}
              data-testid="living-picture-editor-play-preview"
            >
              {previewPlaying ? <Pause className="w-4 h-4 fill-current" /> : <Play className="w-4 h-4 fill-current" />}
            </button>
          </div>
          <canvas
            ref={previewRef}
            className="w-full rounded-xl border border-slate-700 bg-slate-800 h-48"
            width={340}
            height={240}
          />
          {previewError && (
            <p className="text-rose-300 text-xs mt-2">{previewError}</p>
          )}
          {images.length < 2 && (
            <p className="text-slate-400 text-xs mt-2">Choose at least 2 pictures to make a living picture.</p>
          )}
        </div>

        {/* Action buttons */}
        <div className="flex gap-3 justify-end">
          <button
            type="button"
            onClick={handleCancel}
            className={`flex-1 rounded-xl bg-slate-600 px-4 py-2 text-sm font-medium text-slate-100 hover:bg-slate-500 transition ${TOUCH}`}
            aria-label="Cancel"
            data-testid="living-picture-editor-cancel"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleMake}
            disabled={images.length < 2 || saving}
            className={`flex-1 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 transition disabled:opacity-50 disabled:pointer-events-none ${TOUCH}`}
            aria-label="Make living picture"
            data-testid="living-picture-editor-make"
          >
            {saving ? 'Making...' : images.length < 2 ? 'Add 2+ pictures' : 'Make it'}
          </button>
        </div>
        </div>
      </div>
    </div>
  );
}
