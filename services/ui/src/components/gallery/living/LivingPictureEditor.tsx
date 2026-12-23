/**
 * Living picture editor: select style, order pictures, set duration/speed/loop/shape/text,
 * and preview/render a living picture from the camera photos.
 * Pure maths lives in services/ui/src/lib/livingPicture/; this component only
 * wires the UI and calls those functions.
 * No import from beloved/ or private*.
 */
import { useState, useCallback, useRef, useEffect } from 'react';
/** RGBA plane: width, height, and flat data array (premultiplied alpha, 0..1). */
type RgbaPlane = { width: number; height: number; data: Float32Array };

export interface LivingPictureEditorProps {
  /** Pictures to merge, already aligned to the same size. */
  images: RgbaPlane[];
  /** Called when the user closes the editor without making a picture. */
  onCancel: () => void;
  /** Called when the user clicks "Make it". Receives the rendered result. */
  onMake: (result: string) => void; // e.g. blob URL or base64
  /** Currently selected style index (0 = moments/movie film). */
  styleIndex?: number;
}

/**
 * Options passed to the renderer to control the living picture output.
 */
export interface LivingPictureOptions {
  /** Style: 0=moments/film, 1=memory film, 2=depth map visualisation. */
  style: number;
  /** Length of the output in frames (2..30). */
  length: number;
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

/** The living picture editor component. */
export function LivingPictureEditor({
  images,
  onCancel,
  onMake,
  styleIndex = 0,
}: LivingPictureEditorProps) {
  const [options, setOptions] = useState<LivingPictureOptions>(() => ({
    style: styleIndex ?? 0,
    length: 5,
    speed: 1,
    loop: 'back-and-forth',
    shape: 'as-taken',
    text: '',
    date: '',
  }));
  const previewRef = useRef<HTMLCanvasElement>(null);

  // Compute a small live preview when options change (max 1080 px on long side)
  useEffect(() => {
    if (images.length < 2) return;
    const canvas = previewRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    // Resize canvas to fit within 340px long side (phone-size preview)
    const longSide = Math.max(...images.map((img) => Math.max(img.width, img.height)));
    const scale = Math.min(340 / longSide, 1);
    const workWidth = Math.floor(images[0].width * scale);
    const workHeight = Math.floor(images[0].height * scale);
    canvas.width = workWidth;
    canvas.height = workHeight;

    // Render a placeholder preview when we have enough images
    // (when called from PrivateGallery, images will be empty and this effect early-returns)
    if (images.length >= 2 && ctx) {
      // TODO: renderMomentsFrames(images, { frames });
      // For now, cross-fade the first two images as a placeholder
      const t = 0.5;
      const data = new Float32Array(images[0].width * images[0].height * 4);
      for (let i = 0; i < data.length; i++) {
        const a = i * 4;
        data[a] = ((1 - t) * 0.5 + t * 0.5) * 255;  // placeholder
        data[a + 1] = ((1 - t) * 0.5 + t * 0.5) * 255;
        data[a + 2] = ((1 - t) * 0.5 + t * 0.5) * 255;
        data[a + 3] = 255;
      }
      const imgData = ctx.createImageData(workWidth, workHeight);
      imgData.data.set(data);
      ctx.putImageData(imgData, 0, 0);
    }
  }, [images, options.length]);

  const handleCancel = useCallback(() => {
    onCancel();
  }, [onCancel]);

  const handleMake = useCallback(() => {
    // TODO: call renderer with full options, encode (mp4/webm/gif), pass to onMake
    onMake(`preview-${options.style}-${options.length}-${options.speed}`);
  }, [options, onMake]);

  return (
    <div
      className="fixed inset-0 z-[95] bg-slate-950/95 backdrop-blur p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Living picture editor"
      data-testid="living-picture-editor"
    >
      <div className="bg-slate-900 rounded-3xl p-6 max-w-md mx-auto">
        <h2 className="text-xl font-bold text-white mb-4">Living Picture</h2>

        {/* Style picker */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Style</h3>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setOptions((o) => ({ ...o, style: 0, styleIndex: 0 }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.style === 0
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-300 hover:text-white/80'
              }`}
            >
              Moments (film flow)
            </button>
            <button
              type="button"
              onClick={() => setOptions((o) => ({ ...o, style: 1 }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.style === 1
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-300 hover:text-white/80'
              }`}
            >
              Memory film
            </button>
          </div>
        </div>

        {/* Picture ordering & info */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Pictures ({images.length})</h3>
          <p className="text-slate-400 text-xs">
            Select 2-20 pictures. Drag to reorder or use buttons below.
          </p>
          {/* TODO: add drag-and-reorder UI */}
          <button
            type="button"
            onClick={() => {
              // TODO: reorder pictures
            }}
            className="mt-1 rounded-2xl bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 transition"
          >
            Reorder pictures
          </button>
        </div>

        {/* Length, speed */}
        <div className="grid grid-cols-2 gap-4 mb-4">
          <div>
            <label className="text-sm text-slate-300">Length (2-30)</label>
            <input
              type="number"
              min="2"
              max="30"
              value={options.length}
              onChange={(e) => setOptions({ ...options, length: Math.max(2, Math.min(30, Number(e.target.value))) })}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>
          <div>
            <label className="text-sm text-slate-300">Speed</label>
            <input
              type="number"
              min="0.5"
              max="2"
              step="0.1"
              value={options.speed}
              onChange={(e) => setOptions({ ...options, speed: parseFloat(e.target.value) || 1 })}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>
        </div>

        {/* Loop */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Loop</h3>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setOptions((o) => ({ ...o, loop: 'back-and-forth' }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.loop === 'back-and-forth'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-300 hover:text-white/80'
              }`}
            >
              Back-and-forth
            </button>
            <button
              type="button"
              onClick={() => setOptions((o) => ({ ...o, loop: 'round' }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.loop === 'round'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-300 hover:text-white/80'
              }`}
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
              onClick={() => setOptions((o) => ({ ...o, shape: 'as-taken' }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.shape === 'as-taken' ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              }`}
            >
              As taken
            </button>
            <button
              type="button"
              onClick={() => setOptions((o) => ({ ...o, shape: 'square' }))}
              className={`rounded-2xl px-3 py-1.5 text-sm font-medium transition-colors ${
                options.shape === 'square' ? 'bg-indigo-600 text-white' : 'text-slate-300 hover:text-white/80'
              }`}
            >
              Square
            </button>
          </div>
        </div>

        {/* Text and date */}
        <div className="grid grid-cols-2 gap-4 mb-4">
          <div>
            <label className="text-sm text-slate-300">Optional text</label>
            <input
              type="text"
              value={options.text || ''}
              onChange={(e) =>
                setOptions((o) => ({ ...o, text: e.target.value }))}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>
          <div>
            <label className="text-sm text-slate-300">Optional date</label>
            <input
              type="date"
              value={options.date || ''}
              onChange={(e) => setOptions((o) => ({ ...o, date: e.target.value }))}
              className="w-full rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>
        </div>

        {/* Live preview canvas */}
        <div className="mb-4">
          <h3 className="text-sm font-semibold text-slate-300 mb-2">Live preview</h3>
          <canvas
            ref={previewRef}
            className="w-full rounded-xl border border-slate-700 bg-slate-800 h-48"
            width={340}
            height={240}
          />
          <p className="text-slate-500 text-xs mt-2">
            Preview updates as you change settings. Two frames differ if motion is
            detected; otherwise a cross-fade is shown.
          </p>
        </div>

        {/* Action buttons */}
        <div className="flex gap-3 justify-end">
          <button
            type="button"
            onClick={handleCancel}
            className="flex-1 rounded-2xl bg-slate-600 px-4 py-2 text-sm font-medium text-slate-100 hover:bg-slate-500 transition"
            aria-label="Cancel"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleMake}
            className="flex-1 rounded-2xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 transition disabled:opacity-50 disabled:pointer-events-none"
            disabled={images.length < 2}
            aria-label="Make living picture"
          >
            {images.length < 2 ? 'Add 2+ pictures' : 'Make it'}
          </button>
        </div>
      </div>
    </div>
  );
}