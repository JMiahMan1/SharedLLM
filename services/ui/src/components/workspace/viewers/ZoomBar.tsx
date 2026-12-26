import { Minus, Plus } from 'lucide-react';

const button = 'flex h-11 min-w-11 items-center justify-center rounded-lg text-slate-200 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-indigo-400';

/** Smaller, larger, and back to the size that fits. */
export function ZoomBar({ zoom, onZoom, min, max }: { zoom: number; onZoom: (zoom: number) => void; min: number; max: number }) {
  return (
    <div className="absolute bottom-3 left-1/2 z-10 flex -translate-x-1/2 items-center rounded-xl border border-white/10 bg-slate-950/90 px-1 shadow-lg shadow-black/40" onPointerDown={(e) => e.stopPropagation()}>
      <button type="button" aria-label="Smaller" disabled={zoom <= min} onClick={() => onZoom(Math.max(min, zoom / 1.25))} className={button}><Minus size={18} /></button>
      <button type="button" aria-label="Fit to the screen" onClick={() => onZoom(1)} className={`${button} px-2 text-sm tabular-nums`}>{Math.round(zoom * 100)}%</button>
      <button type="button" aria-label="Larger" disabled={zoom >= max} onClick={() => onZoom(Math.min(max, zoom * 1.25))} className={button}><Plus size={18} /></button>
    </div>
  );
}
