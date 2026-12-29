import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { ArrowLeft, ArrowRight, BringToFront, Check, GripHorizontal, ImagePlus, Loader2, Plus, SendToBack, Sparkles, Trash2, X, ZoomIn } from 'lucide-react';
import { useBackCloses } from '../../../hooks/useBackCloses';
import { drawCollage, type CollagePicture } from '../../../lib/collage/render';
import { firstOrder, movePosition, swapPositions } from '../../../lib/collage/order';
import { getLayout, layoutsForCount } from '../../../lib/collage/layouts';
import {
  COLLAGE_STICKERS,
  OVERLAY_ROTATION_RANGE,
  OVERLAY_SCALE_RANGE,
  TEXT_COLOURS,
  bringOverlayForward,
  overlayAtPoint,
  sendOverlayBack,
  withOverlayMoved,
  withOverlayUpdated,
} from '../../../lib/collage/overlays';
import {
  BORDER_COLOURS,
  BORDER_RANGE,
  CENTRED_CROP,
  DEFAULT_LOOK,
  RADIUS_RANGE,
  ZOOM_RANGE,
  type CollageCrop,
  type CollageLook,
  type CollageOrientation,
  type CollageOverlay,
} from '../../../lib/collage/types';

export interface CollageEditorPicture {
  /** A local image URL (object URL or data URL). It stays on this device. */
  url: string;
  /** A name read aloud for the picture. */
  name: string;
}

export interface CollageSaveResult {
  blob: Blob;
  mime: string;
  width: number;
  height: number;
}

export interface CollageEditorProps {
  /** The pictures to arrange. The editor never uploads them. */
  pictures: CollageEditorPicture[];
  /** Called when the person closes without saving. */
  onCancel: () => void;
  /** Stores the finished collage. The editor stays busy until it resolves. */
  onSave: (result: CollageSaveResult) => void | Promise<void>;
}

/** Longest side of the live preview. */
const PREVIEW_SIDE = 720;
/** Longest side of the saved picture. */
const SAVE_SIDE = 1600;

const chip = (selected: boolean) =>
  `min-h-11 rounded-xl px-3 text-sm font-semibold transition ${selected ? 'bg-rose-600 text-white' : 'bg-white/10 text-white/80 hover:bg-white/15'}`;

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('A picture could not be opened.'));
    image.src = url;
  });
}

function frameSize(orientation: CollageOrientation, side: number): { width: number; height: number } {
  if (orientation === 'square') return { width: side, height: side };
  const long = side;
  const short = Math.round(side * 0.72);
  return orientation === 'portrait' ? { width: short, height: long } : { width: long, height: short };
}

function clamp01(n: number): number {
  return Math.min(1, Math.max(0, n));
}

/** Ids for text and sticker overlays, one after another in the order they were added. */
let nextOverlayNumber = 1;
function newOverlayId(): string {
  nextOverlayNumber += 1;
  return `overlay-${nextOverlayNumber}`;
}

export function CollageEditor({ pictures, onCancel, onSave }: CollageEditorProps) {
  const count = Math.min(9, Math.max(2, pictures.length)) as 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;
  const options = useMemo(() => layoutsForCount(count), [count]);
  const [layoutId, setLayoutId] = useState(() => options[0]?.id ?? '2x1');
  const [orientation, setOrientation] = useState<CollageOrientation>(() => options[0]?.orientation ?? 'square');
  const [look, setLook] = useState<CollageLook>(DEFAULT_LOOK);
  const [overlays, setOverlays] = useState<CollageOverlay[]>([]);
  const [activeOverlayId, setActiveOverlayId] = useState<string | null>(null);
  const [newTextContent, setNewTextContent] = useState('');
  const [order, setOrder] = useState(() => firstOrder(count));
  const [crops, setCrops] = useState<CollageCrop[]>(() => Array.from({ length: count }, () => ({ ...CENTRED_CROP })));
  const [selected, setSelected] = useState(0);
  const [loaded, setLoaded] = useState<CollagePicture[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [dragged, setDragged] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState<number | null>(null);
  const previewRef = useRef<HTMLCanvasElement>(null);
  const dragRef = useRef<{ index: number; pointerId: number; startX: number; startY: number; crop: CollageCrop } | null>(null);
  const overlayDragRef = useRef<{ id: string; pointerId: number; startX: number; startY: number; x: number; y: number } | null>(null);

  useBackCloses(onCancel);

  // Keep the chosen layout valid when the picture count changes.
  useEffect(() => {
    const available = layoutsForCount(count);
    if (!available.some((entry) => entry.id === layoutId)) {
      queueMicrotask(() => {
        setLayoutId(available[0]?.id ?? '2x1');
        setOrientation(available[0]?.orientation ?? 'square');
      });
    }
  }, [count, layoutId]);

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setLoaded(null);
      setLoadError('');
    });
    Promise.all(pictures.slice(0, count).map((picture) => loadImage(picture.url)))
      .then((images) => {
        if (cancelled) return;
        setLoaded(images.map((image) => ({ image, width: image.naturalWidth, height: image.naturalHeight })));
      })
      .catch((error) => {
        if (!cancelled) setLoadError(error instanceof Error ? error.message : 'A picture could not be opened.');
      });
    return () => {
      cancelled = true;
    };
  }, [pictures, count]);

  const { width, height } = useMemo(() => frameSize(orientation, PREVIEW_SIDE), [count, orientation]);
  const layout = useMemo(() => getLayout(layoutId, width, height, look.border), [layoutId, width, height, look.border]);

  // Pictures in the current order, ready to draw.
  const orderedPictures = useMemo(() => {
    if (!loaded) return null;
    return order.map((sourceIndex) => loaded[sourceIndex]).filter(Boolean) as CollagePicture[];
  }, [loaded, order]);

  // Zoom and position belong to the picture, so they come along when it changes places.
  const orderedCrops = useMemo(() => order.map((sourceIndex) => crops[sourceIndex] ?? CENTRED_CROP), [order, crops]);

  // Draw the live preview whenever the choices change.
  useEffect(() => {
    const canvas = previewRef.current;
    if (!canvas || !orderedPictures) return;
    canvas.width = layout.width;
    canvas.height = layout.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    drawCollage(ctx, layout, orderedPictures, orderedCrops, look, overlays);
  }, [layout, orderedPictures, orderedCrops, look, overlays]);

  const moveCrop = (cellIndex: number, next: Partial<CollageCrop>) => {
    setCrops((current) => {
      const copy = current.slice();
      const sourceIndex = order[cellIndex];
      copy[sourceIndex] = { ...(copy[sourceIndex] ?? CENTRED_CROP), ...next };
      return copy;
    });
  };

  const addTextOverlay = () => {
    if (!newTextContent.trim()) return;
    const overlay: CollageOverlay = {
      id: newOverlayId(),
      type: 'text',
      x: 0.5,
      y: 0.5,
      scale: 1,
      rotation: 0,
      content: newTextContent.trim(),
      // Pick a colour that reads against the chosen border colour.
      colour: look.colour === '#ffffff' ? '#0f172a' : '#ffffff',
    };
    setOverlays((curr) => [...curr, overlay]);
    setActiveOverlayId(overlay.id);
    setNewTextContent('');
  };

  const addStickerOverlay = (sticker: string) => {
    const overlay: CollageOverlay = {
      id: newOverlayId(),
      type: 'sticker',
      x: 0.5,
      y: 0.5,
      scale: 1,
      rotation: 0,
      content: sticker,
    };
    setOverlays((curr) => [...curr, overlay]);
    setActiveOverlayId(overlay.id);
  };

  const removeOverlay = (id: string) => {
    setOverlays((curr) => curr.filter((o) => o.id !== id));
    if (activeOverlayId === id) setActiveOverlayId(null);
  };

  const updateOverlay = (id: string, patch: Partial<CollageOverlay>) => {
    setOverlays((curr) => withOverlayUpdated(curr, id, patch));
  };

  const onPreviewPointerDown = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const canvas = previewRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const nx = (event.clientX - rect.left) / rect.width;
    const ny = (event.clientY - rect.top) / rect.height;
    // A text or sticker under the finger is dragged first, above the pictures.
    const hit = overlayAtPoint(overlays, nx, ny);
    if (hit) {
      setActiveOverlayId(hit.id);
      overlayDragRef.current = { id: hit.id, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, x: hit.x, y: hit.y };
      canvas.setPointerCapture(event.pointerId);
      return;
    }
    const x = nx * layout.width;
    const y = ny * layout.height;
    // Find the topmost cell under the pointer (last drawn wins for corners, but cells don't overlap).
    const cell = [...layout.cells].reverse().find((entry) => x >= entry.x && x < entry.x + entry.width && y >= entry.y && y < entry.y + entry.height);
    if (!cell) return;
    setSelected(cell.index);
    const base = orderedCrops[cell.index] ?? { ...CENTRED_CROP };
    dragRef.current = { index: cell.index, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, crop: base };
    canvas.setPointerCapture(event.pointerId);
  };

  const onPreviewPointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const canvas = previewRef.current;
    const overlayDrag = overlayDragRef.current;
    if (overlayDrag && canvas && overlayDrag.pointerId === event.pointerId) {
      const rect = canvas.getBoundingClientRect();
      const dx = (event.clientX - overlayDrag.startX) / rect.width;
      const dy = (event.clientY - overlayDrag.startY) / rect.height;
      setOverlays((curr) => withOverlayMoved(curr, overlayDrag.id, dx, dy));
      return;
    }
    const drag = dragRef.current;
    if (!drag || !canvas || drag.pointerId !== event.pointerId) return;
    const cell = layout.cells.find((entry) => entry.index === drag.index);
    const picture = loaded?.[order[drag.index]];
    if (!cell || !picture) return;
    const rect = canvas.getBoundingClientRect();
    const dx = (event.clientX - drag.startX) / rect.width;
    const dy = (event.clientY - drag.startY) / rect.height;
    // Moving the picture right means the crop centre moves left.
    const scale = Math.max(cell.width / picture.width, cell.height / picture.height) * drag.crop.zoom;
    moveCrop(drag.index, {
      x: clamp01(drag.crop.x - (dx * layout.width) / scale / picture.width),
      y: clamp01(drag.crop.y - (dy * layout.height) / scale / picture.height),
    });
  };

  const endDrag = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (dragRef.current?.pointerId === event.pointerId) dragRef.current = null;
    if (overlayDragRef.current?.pointerId === event.pointerId) overlayDragRef.current = null;
  };

  const swap = (a: number, b: number) => {
    setOrder((current) => swapPositions(current, a, b));
    setSelected(b);
  };

  const doSave = async () => {
    if (!loaded) return;
    setSaving(true);
    setSaveError('');
    try {
      const out = frameSize(orientation, SAVE_SIDE);
      const outLayout = getLayout(layoutId, out.width, out.height, Math.round((look.border / layout.width) * out.width));
      const canvas = document.createElement('canvas');
      canvas.width = outLayout.width;
      canvas.height = outLayout.height;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Could not prepare the collage.');
      const ordered = order.map((sourceIndex) => loaded[sourceIndex]).filter(Boolean) as CollagePicture[];
      drawCollage(ctx, outLayout, ordered, orderedCrops, { ...look, border: outLayout.cells.length ? Math.round((look.border / layout.width) * out.width) : look.border, radius: Math.round((look.radius / layout.width) * out.width) }, overlays);
      const blob = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob((value) => {
          if (value) resolve(value);
          else reject(new Error('Could not make the collage picture.'));
        }, 'image/jpeg', 0.92);
      });
      await onSave({ blob, mime: 'image/jpeg', width: outLayout.width, height: outLayout.height });
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : 'The collage could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  const selectedCrop = orderedCrops[selected] ?? CENTRED_CROP;
  const activeOverlay = overlays.find((overlay) => overlay.id === activeOverlayId) ?? null;

  return (
    <div className="fixed inset-0 z-[96] flex items-end justify-center bg-black/70 sm:items-center sm:p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Make a collage"
        data-testid="collage-editor"
        className="flex h-[100dvh] w-full flex-col overflow-hidden bg-slate-950 text-white shadow-2xl sm:h-[94dvh] sm:max-w-md sm:rounded-3xl sm:border sm:border-white/10 lg:h-auto lg:max-h-[94dvh] lg:max-w-5xl"
      >
        <header className="flex shrink-0 items-center justify-between gap-2 px-4 pb-2 pt-[max(0.75rem,var(--safe-top))]">
          <h2 className="text-lg font-bold">Make a collage</h2>
          <button
            type="button"
            onClick={onCancel}
            aria-label="Close"
            data-testid="collage-editor-close"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-300 hover:bg-white/10"
          >
            <X size={20} aria-hidden />
          </button>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <div className="mx-4 flex shrink-0 flex-col items-center justify-center overflow-hidden rounded-2xl bg-black/60 p-2 lg:mb-4 lg:w-[58%] lg:self-stretch">
            {!loaded && !loadError && (
              <p className="flex items-center gap-2 py-16 text-sm text-slate-200" role="status">
                <Loader2 size={18} className="animate-spin" aria-hidden /> Getting your pictures ready
              </p>
            )}
            {loadError && <p className="px-3 py-10 text-center text-sm text-rose-200" role="alert">{loadError}</p>}
            {loaded && (
              <canvas
                ref={previewRef}
                data-testid="collage-preview"
                aria-label="Collage preview. Drag a picture to move it inside its frame, or drag a text or sticker to move it."
                role="img"
                className="max-h-[38dvh] w-auto max-w-full touch-none rounded-lg object-contain lg:max-h-[62dvh]"
                onPointerDown={onPreviewPointerDown}
                onPointerMove={onPreviewPointerMove}
                onPointerUp={endDrag}
                onPointerCancel={endDrag}
              />
            )}
            <p className="mt-2 text-center text-xs text-slate-300">Drag a picture or a text or sticker to place it. Use the zoom below for the selected picture.</p>
          </div>

          <div className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-4">
            <section className="mt-3">
              <h3 className="mb-2 text-sm font-semibold text-rose-100">Layout</h3>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Layout">
                {options.map((entry) => (
                  <button
                    key={`${entry.id}-${entry.orientation}-${entry.name}`}
                    type="button"
                    aria-pressed={layoutId === entry.id && orientation === entry.orientation}
                    onClick={() => { setLayoutId(entry.id); setOrientation(entry.orientation); }}
                    className={chip(layoutId === entry.id && orientation === entry.orientation)}
                    data-testid={`collage-layout-${entry.id}-${entry.orientation}`}
                  >
                    {entry.name}
                  </button>
                ))}
              </div>
            </section>

            <section className="mt-5">
              <h3 className="mb-2 text-sm font-semibold text-rose-100">Pictures</h3>
              <p className="mb-2 text-xs text-slate-300">Drag to swap places, or use the arrows. Tap a picture to zoom it.</p>
              <div className="flex flex-wrap gap-2" role="list" aria-label="Pictures in this collage">
                {order.map((sourceIndex, position) => {
                  const picture = pictures[sourceIndex];
                  const isSelected = position === selected;
                  const isOver = dragOver === position && dragged !== null && dragged !== position;
                  return (
                    <div
                      key={`${sourceIndex}-${position}`}
                      role="listitem"
                      className={`relative flex items-center gap-1 rounded-2xl border p-1 transition ${isSelected ? 'border-rose-400 bg-rose-500/15' : 'border-white/10 bg-white/5'} ${isOver ? 'ring-2 ring-rose-300' : ''}`}
                      draggable
                      onDragStart={() => setDragged(position)}
                      onDragOver={(event) => { event.preventDefault(); setDragOver(position); }}
                      onDrop={(event) => { event.preventDefault(); if (dragged !== null) swap(dragged, position); setDragged(null); setDragOver(null); }}
                      onDragEnd={() => { setDragged(null); setDragOver(null); }}
                    >
                      <button
                        type="button"
                        onClick={() => setSelected(position)}
                        aria-label={`Select picture ${position + 1}: ${picture?.name || 'Picture'}`}
                        aria-pressed={isSelected}
                        data-testid={`collage-picture-${position}`}
                        className="relative h-14 w-14 overflow-hidden rounded-xl"
                      >
                        {picture ? <img src={picture.url} alt={picture.name || `Picture ${position + 1}`} className="h-full w-full object-cover" draggable={false} /> : <span className="flex h-full w-full items-center justify-center bg-white/10"><ImagePlus size={16} aria-hidden /></span>}
                        <span className="absolute bottom-0 left-0 rounded-tr-lg bg-black/70 px-1.5 text-[11px] font-semibold text-white">{position + 1}</span>
                      </button>
                      <div className="flex flex-col">
                        <button type="button" className="flex h-11 w-11 items-center justify-center rounded-lg text-slate-200 hover:bg-white/10 disabled:opacity-40" aria-label={`Move picture ${position + 1} earlier`} data-testid={`collage-move-left-${position}`} onClick={() => { setOrder((current) => movePosition(current, position, position - 1)); setSelected(Math.max(0, position - 1)); }} disabled={position === 0}>
                          <ArrowLeft size={14} aria-hidden />
                        </button>
                        <button type="button" className="flex h-11 w-11 items-center justify-center rounded-lg text-slate-200 hover:bg-white/10 disabled:opacity-40" aria-label={`Move picture ${position + 1} later`} data-testid={`collage-move-right-${position}`} onClick={() => { setOrder((current) => movePosition(current, position, position + 1)); setSelected(Math.min(order.length - 1, position + 1)); }} disabled={position === order.length - 1}>
                          <ArrowRight size={14} aria-hidden />
                        </button>
                      </div>
                      <GripHorizontal size={14} className="mr-1 text-slate-400" aria-hidden />
                    </div>
                  );
                })}
              </div>
            </section>

            <section className="mt-5">
              <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-rose-100"><ZoomIn size={16} aria-hidden /> Zoom selected picture</h3>
              <p className="mb-2 text-xs text-slate-300">Picture {selected + 1} of {order.length}. Drag the preview to move it.</p>
              <label className="flex items-center gap-3">
                <span className="w-12 text-xs text-slate-300">Zoom</span>
                <input
                  type="range"
                  min={ZOOM_RANGE.min}
                  max={ZOOM_RANGE.max}
                  step={0.05}
                  value={selectedCrop.zoom}
                  onChange={(event) => moveCrop(selected, { zoom: Number(event.target.value) })}
                  className="h-11 w-full accent-rose-500"
                  aria-label="Zoom selected picture"
                  data-testid="collage-zoom"
                />
                <span className="w-12 text-right text-xs text-slate-300">{Math.round(selectedCrop.zoom * 100)}%</span>
              </label>
              <button
                type="button"
                className="mt-2 min-h-11 rounded-xl bg-white/10 px-3 text-sm font-semibold text-white hover:bg-white/15"
                onClick={() => moveCrop(selected, { ...CENTRED_CROP })}
                data-testid="collage-reset-crop"
              >
                Put back in the middle
              </button>
            </section>

            <section className="mt-5">
              <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-rose-100"><Sparkles size={16} aria-hidden /> Text and stickers</h3>
              <p className="mb-2 text-xs text-slate-300">Add text or a sticker, then drag it on the picture to place it.</p>
              <div className="mb-3 flex gap-2">
                <input
                  type="text"
                  placeholder="Write something..."
                  aria-label="Text to add to the collage"
                  value={newTextContent}
                  onChange={(event) => setNewTextContent(event.target.value)}
                  className="min-h-11 min-w-0 flex-1 rounded-xl border border-white/10 bg-white/10 px-3 text-sm text-white placeholder-slate-400 focus:outline-none focus:border-rose-400"
                  data-testid="collage-text-input"
                />
                <button
                  type="button"
                  onClick={addTextOverlay}
                  data-testid="collage-add-text"
                  className="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white hover:bg-rose-500"
                >
                  <Plus size={16} aria-hidden /> Add text
                </button>
              </div>
              <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Stickers">
                {COLLAGE_STICKERS.map((sticker, index) => (
                  <button
                    key={sticker}
                    type="button"
                    onClick={() => addStickerOverlay(sticker)}
                    data-testid={`collage-sticker-${index}`}
                    className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/10 bg-white/10 text-lg hover:bg-white/15"
                    aria-label={`Add the ${sticker} sticker`}
                  >
                    {sticker}
                  </button>
                ))}
              </div>
              {overlays.length > 0 && (
                <div className="space-y-2">
                  <p className="text-xs text-slate-300">Added ({overlays.length}). Tap one to change it.</p>
                  <div className="flex flex-wrap gap-2">
                    {overlays.map((ov, index) => (
                      <div
                        key={ov.id}
                        className={`flex items-center rounded-xl border text-sm ${activeOverlayId === ov.id ? 'border-rose-400 bg-rose-500/20' : 'border-white/10 bg-white/5'}`}
                      >
                        <button
                          type="button"
                          onClick={() => setActiveOverlayId(ov.id)}
                          aria-pressed={activeOverlayId === ov.id}
                          aria-label={ov.type === 'text' ? `Change the text ${ov.content}` : `Change the ${ov.content} sticker`}
                          data-testid={`collage-overlay-chip-${index}`}
                          className="min-h-11 max-w-[150px] truncate px-3 text-start font-semibold text-white"
                        >
                          {ov.content}
                        </button>
                        <button
                          type="button"
                          onClick={() => removeOverlay(ov.id)}
                          aria-label={ov.type === 'text' ? `Remove the text ${ov.content}` : `Remove the ${ov.content} sticker`}
                          data-testid={`collage-overlay-remove-${index}`}
                          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10 hover:text-rose-300"
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {activeOverlay && (
                <div className="mt-3 rounded-2xl border border-rose-400/50 bg-white/5 p-3" role="group" aria-label={activeOverlay.type === 'text' ? 'Selected text' : 'Selected sticker'} data-testid="collage-overlay-editor">
                  <p className="mb-2 text-xs font-semibold text-rose-100">{activeOverlay.type === 'text' ? 'Selected text' : `Selected sticker ${activeOverlay.content}`}</p>
                  {activeOverlay.type === 'text' && (
                    <>
                      <label className="flex items-center gap-3">
                        <span className="w-12 text-xs text-slate-300">Text</span>
                        <input
                          type="text"
                          value={activeOverlay.content}
                          onChange={(event) => updateOverlay(activeOverlay.id, { content: event.target.value })}
                          aria-label="Text of the selected overlay"
                          className="min-h-11 min-w-0 flex-1 rounded-xl border border-white/10 bg-white/10 px-3 text-sm text-white focus:outline-none focus:border-rose-400"
                          data-testid="collage-overlay-text"
                        />
                      </label>
                      <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Text colour">
                        {TEXT_COLOURS.map(([value, name], index) => (
                          <button
                            key={value}
                            type="button"
                            aria-label={`Text colour ${name}`}
                            aria-pressed={(activeOverlay.colour ?? '#0f172a') === value}
                            onClick={() => updateOverlay(activeOverlay.id, { colour: value })}
                            data-testid={`collage-overlay-colour-${index}`}
                            className={`flex h-11 min-w-11 items-center justify-center rounded-full border-2 px-3 text-xs font-semibold transition ${(activeOverlay.colour ?? '#0f172a') === value ? 'border-rose-400 ring-2 ring-rose-400/40' : 'border-white/20'}`}
                            style={{ backgroundColor: value, color: value === '#0f172a' ? '#ffffff' : '#1f2937' }}
                          >
                            {(activeOverlay.colour ?? '#0f172a') === value ? <Check size={14} aria-hidden /> : null}
                            <span className="ml-1">{name}</span>
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                  <label className="mt-2 flex items-center gap-3">
                    <span className="w-12 text-xs text-slate-300">Size</span>
                    <input
                      type="range"
                      min={OVERLAY_SCALE_RANGE.min}
                      max={OVERLAY_SCALE_RANGE.max}
                      step={0.05}
                      value={activeOverlay.scale}
                      onChange={(event) => updateOverlay(activeOverlay.id, { scale: Number(event.target.value) })}
                      className="h-11 w-full accent-rose-500"
                      aria-label={activeOverlay.type === 'text' ? 'Text size' : 'Sticker size'}
                      data-testid="collage-overlay-size"
                    />
                    <span className="w-12 text-right text-xs text-slate-300">{Math.round(activeOverlay.scale * 100)}%</span>
                  </label>
                  <label className="mt-1 flex items-center gap-3">
                    <span className="w-12 text-xs text-slate-300">Turn</span>
                    <input
                      type="range"
                      min={OVERLAY_ROTATION_RANGE.min}
                      max={OVERLAY_ROTATION_RANGE.max}
                      step={5}
                      value={activeOverlay.rotation}
                      onChange={(event) => updateOverlay(activeOverlay.id, { rotation: Number(event.target.value) })}
                      className="h-11 w-full accent-rose-500"
                      aria-label={activeOverlay.type === 'text' ? 'Text turn' : 'Sticker turn'}
                      data-testid="collage-overlay-rotate"
                    />
                    <span className="w-12 text-right text-xs text-slate-300">{activeOverlay.rotation}°</span>
                  </label>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => setOverlays((curr) => bringOverlayForward(curr, activeOverlay.id))}
                      className="inline-flex min-h-11 items-center gap-1 rounded-xl bg-white/10 px-3 text-sm font-semibold text-white hover:bg-white/15"
                      data-testid="collage-overlay-forward"
                    >
                      <BringToFront size={14} aria-hidden /> Bring forward
                    </button>
                    <button
                      type="button"
                      onClick={() => setOverlays((curr) => sendOverlayBack(curr, activeOverlay.id))}
                      className="inline-flex min-h-11 items-center gap-1 rounded-xl bg-white/10 px-3 text-sm font-semibold text-white hover:bg-white/15"
                      data-testid="collage-overlay-back"
                    >
                      <SendToBack size={14} aria-hidden /> Send back
                    </button>
                    <button
                      type="button"
                      onClick={() => removeOverlay(activeOverlay.id)}
                      className="inline-flex min-h-11 items-center gap-1 rounded-xl bg-white/10 px-3 text-sm font-semibold text-rose-200 hover:bg-white/15"
                      data-testid="collage-overlay-delete"
                    >
                      <Trash2 size={14} aria-hidden /> Remove
                    </button>
                  </div>
                </div>
              )}
            </section>

            <section className="mt-5">
              <h3 className="mb-2 text-sm font-semibold text-rose-100">Border and corners</h3>
              <label className="flex items-center gap-3">
                <span className="w-16 text-xs text-slate-300">Border</span>
                <input
                  type="range"
                  min={BORDER_RANGE.min}
                  max={BORDER_RANGE.max}
                  step={1}
                  value={look.border}
                  onChange={(event) => setLook((current) => ({ ...current, border: Number(event.target.value) }))}
                  className="h-11 w-full accent-rose-500"
                  aria-label="Border width"
                  data-testid="collage-border"
                />
                <span className="w-10 text-right text-xs text-slate-300">{look.border}</span>
              </label>
              <label className="mt-2 flex items-center gap-3">
                <span className="w-16 text-xs text-slate-300">Corners</span>
                <input
                  type="range"
                  min={RADIUS_RANGE.min}
                  max={RADIUS_RANGE.max}
                  step={1}
                  value={look.radius}
                  onChange={(event) => setLook((current) => ({ ...current, radius: Number(event.target.value) }))}
                  className="h-11 w-full accent-rose-500"
                  aria-label="Corner roundness"
                  data-testid="collage-radius"
                />
                <span className="w-10 text-right text-xs text-slate-300">{look.radius}</span>
              </label>
              <div className="mt-3">
                <p className="mb-2 text-xs text-slate-300">Border colour</p>
                <div className="flex flex-wrap gap-2" role="group" aria-label="Border colour">
                  {BORDER_COLOURS.map(([value, name]) => (
                    <button
                      key={value}
                      type="button"
                      aria-label={name}
                      aria-pressed={look.colour === value}
                      onClick={() => setLook((current) => ({ ...current, colour: value }))}
                      data-testid={`collage-colour-${name.toLowerCase().replace(/\s+/g, '-')}`}
                      className={`flex h-11 min-w-11 items-center justify-center rounded-full border-2 px-3 text-xs font-semibold transition ${look.colour === value ? 'border-rose-400 ring-2 ring-rose-400/40' : 'border-white/20'}`}
                      style={{ backgroundColor: value, color: value === '#111827' || value === '#0f172a' || value === '#7c6a5d' ? '#ffffff' : '#1f2937' }}
                    >
                      {look.colour === value ? <Check size={14} aria-hidden /> : null}
                      <span className="ml-1">{name}</span>
                    </button>
                  ))}
                </div>
              </div>
            </section>

            {saveError && <p className="mt-4 rounded-xl bg-rose-500/10 px-3 py-2 text-sm text-rose-200" role="alert">{saveError}</p>}

            <div className="mt-6 flex flex-wrap gap-3 pb-[max(0.75rem,var(--safe-bottom))]">
              <button
                type="button"
                onClick={() => void doSave()}
                disabled={saving || !loaded || !!loadError}
                data-testid="collage-save"
                className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                {saving ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <Check size={16} aria-hidden />}
                {saving ? 'Saving...' : 'Save to gallery'}
              </button>
              <button
                type="button"
                onClick={onCancel}
                disabled={saving}
                data-testid="collage-cancel"
                className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-5 py-2.5 text-sm font-semibold text-white hover:bg-white/15 disabled:opacity-60"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
