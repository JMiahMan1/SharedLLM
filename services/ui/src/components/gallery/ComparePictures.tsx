import { useCallback, useEffect, useRef, useState } from 'react';
import { X, ZoomIn, ZoomOut } from 'lucide-react';

interface CompareItem {
  src: string;
  label: string;
}

interface Props {
  left: CompareItem;
  right: CompareItem;
  onClose: () => void;
}

/**
 * Two pictures next to each other (above each other on an upright screen, so
 * each is as large as it can be) with linked zoom and pan. No imports from beloved/
 * or private* so any gallery can use it.
 */
export default function ComparePictures({ left, right, onClose }: Props) {
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const pinch = useRef<{ dist: number; scale: number } | null>(null);

  const clampScale = (value: number) => Math.min(6, Math.max(1, value));
  const zoomBy = useCallback((factor: number) => {
    setScale((current) => {
      const next = clampScale(current * factor);
      if (next === 1) setOffset({ x: 0, y: 0 });
      return next;
    });
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
      if (event.key === '+' || event.key === '=') zoomBy(1.2);
      if (event.key === '-') zoomBy(1 / 1.2);
      if (event.key === '0') {
        setScale(1);
        setOffset({ x: 0, y: 0 });
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose, zoomBy]);

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { dist: Math.hypot(a.x - b.x, a.y - b.y), scale };
      drag.current = null;
      return;
    }
    drag.current = { x: event.clientX, y: event.clientY, ox: offset.x, oy: offset.y };
  };

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!pointers.current.has(event.pointerId)) return;
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.current.size === 2 && pinch.current) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      const next = clampScale(pinch.current.scale * (dist / Math.max(1, pinch.current.dist)));
      setScale(next);
      if (next === 1) setOffset({ x: 0, y: 0 });
      return;
    }
    if (!drag.current || scale === 1) return;
    setOffset({ x: drag.current.ox + (event.clientX - drag.current.x), y: drag.current.oy + (event.clientY - drag.current.y) });
  };

  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(event.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (pointers.current.size === 0) drag.current = null;
  };

  const onWheel = (event: React.WheelEvent<HTMLDivElement>) => {
    event.preventDefault();
    zoomBy(event.deltaY < 0 ? 1.12 : 1 / 1.12);
  };

  const pane = (item: CompareItem, testId: string) => (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-testid={testId}>
      <p className="max-h-20 overflow-y-auto break-words px-2 py-1 text-center text-xs font-medium text-slate-300">{item.label}</p>
      <div
        className="relative min-h-0 flex-1 overflow-hidden bg-black/30 touch-none"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onWheel={onWheel}
      >
        <img
          src={item.src}
          alt={item.label}
          draggable={false}
          className="absolute inset-0 h-full w-full select-none object-contain"
          style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${scale})`, transformOrigin: 'center center' }}
        />
      </div>
    </div>
  );

  return (
    <div className="fixed inset-0 z-[95] flex flex-col bg-slate-950" role="dialog" aria-modal="true" aria-label="Compare pictures" data-testid="private-gallery-compare">
      <div className="flex shrink-0 items-center gap-2 border-b border-white/10 px-2 pb-2 pt-[max(0.5rem,var(--safe-top))]">
        <button type="button" onClick={onClose} aria-label="Close compare" data-testid="private-gallery-compare-close" className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10">
          <X size={20} aria-hidden />
        </button>
        <h2 className="min-w-0 flex-1 text-base font-bold leading-tight text-white">Compare pictures</h2>
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => zoomBy(1 / 1.2)} aria-label="Zoom out" data-testid="private-gallery-compare-zoom-out" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10">
            <ZoomOut size={18} aria-hidden />
          </button>
          <span className="min-w-[3.5rem] text-center text-xs tabular-nums text-slate-300" data-testid="private-gallery-compare-zoom-label">{Math.round(scale * 100)}%</span>
          <button type="button" onClick={() => zoomBy(1.2)} aria-label="Zoom in" data-testid="private-gallery-compare-zoom-in" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-200 hover:bg-white/10">
            <ZoomIn size={18} aria-hidden />
          </button>
        </div>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-px bg-white/10 landscape:flex-row">
        {pane(left, 'private-gallery-compare-left')}
        {pane(right, 'private-gallery-compare-right')}
      </div>
      <p className="shrink-0 px-3 pb-[max(0.75rem,var(--safe-bottom))] pt-2 text-center text-xs text-slate-400">Zoom or drag either picture. Both move together.</p>
    </div>
  );
}
