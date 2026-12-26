import { useEffect, useRef, useState } from 'react';
import { whyNotShown } from '../../../lib/filePreview';
import { NotShown } from './NotShown';
import { ZoomBar } from './ZoomBar';

const MIN = 0.5;
const MAX = 8;
const START = { zoom: 1, x: 0, y: 0 };

interface ImageViewerProps {
  url: string;
  name?: string;
}

/** A picture that first fits the screen; wheel, two fingers or the buttons zoom, one finger moves it. */
export function ImageViewer({ url, name = 'Picture' }: ImageViewerProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState(START);
  const [failed, setFailed] = useState(false);
  const fingers = useRef(new Map<number, { x: number; y: number }>());
  const zoomTo = (zoom: number) => setView((now) => (zoom <= 1 ? { ...START, zoom } : { ...now, zoom }));

  useEffect(() => {
    const box = boxRef.current;
    if (!box) return undefined;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      setView((now) => ({ ...now, zoom: Math.min(MAX, Math.max(MIN, now.zoom * (e.deltaY < 0 ? 1.1 : 0.9))) }));
    };
    box.addEventListener('wheel', wheel, { passive: false });
    return () => box.removeEventListener('wheel', wheel);
  }, [failed]);

  if (failed) return <NotShown>{/\.(png|jpe?g|gif|webp|bmp|svg|ico|avif)$/i.test(name) ? 'This picture is damaged or empty and can not be shown.' : whyNotShown(name)}</NotShown>;

  const move = (e: React.PointerEvent) => {
    const before = fingers.current.get(e.pointerId);
    if (!before) return;
    const now = { x: e.clientX, y: e.clientY };
    const other = [...fingers.current].find(([id]) => id !== e.pointerId)?.[1];
    fingers.current.set(e.pointerId, now);
    if (other) {
      const grown = Math.hypot(now.x - other.x, now.y - other.y) / Math.max(1, Math.hypot(before.x - other.x, before.y - other.y));
      setView((v) => ({ ...v, zoom: Math.min(MAX, Math.max(MIN, v.zoom * grown)) }));
    } else {
      setView((v) => ({ ...v, x: v.x + now.x - before.x, y: v.y + now.y - before.y }));
    }
  };
  const up = (e: React.PointerEvent) => { fingers.current.delete(e.pointerId); };

  return (
    <div
      ref={boxRef}
      className="relative flex h-full w-full touch-none items-center justify-center overflow-hidden bg-[#0b0f1a]"
      onPointerDown={(e) => {
        fingers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        e.currentTarget.setPointerCapture?.(e.pointerId);
      }}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
    >
      <img
        src={url}
        alt={name.split('/').pop()}
        draggable={false}
        onError={() => setFailed(true)}
        className="max-h-full max-w-full select-none object-contain"
        style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})` }}
      />
      <ZoomBar zoom={view.zoom} onZoom={zoomTo} min={MIN} max={MAX} />
    </div>
  );
}
