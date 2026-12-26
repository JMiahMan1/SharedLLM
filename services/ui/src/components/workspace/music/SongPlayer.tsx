import { useEffect, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import { clock, peaks } from '../../../lib/songs';

const BARS = 180;

export interface Marked {
  from: number;
  to: number;
}

/**
 * One song with its shape. Tapping jumps; with `marked` set, dragging over the
 * shape marks the part that is to be changed.
 */
export default function SongPlayer({ sound, name, marked, onMark, onLength }: {
  sound: Blob;
  name: string;
  marked?: Marked | null;
  onMark?: (part: Marked) => void;
  onLength?: (seconds: number) => void;
}) {
  const audio = useRef<HTMLAudioElement | null>(null);
  const shape = useRef<HTMLDivElement | null>(null);
  const [bars, setBars] = useState<number[]>([]);
  const [length, setLength] = useState(0);
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(false);
  const pressed = useRef<number | null>(null);
  useEffect(() => {
    const url = URL.createObjectURL(sound);
    if (audio.current) audio.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [sound]);

  useEffect(() => {
    let gone = false;
    const context = typeof AudioContext === 'undefined' ? null : new AudioContext();
    void sound.arrayBuffer()
      .then((data) => context?.decodeAudioData(data))
      .then((decoded) => {
        if (!gone && decoded) setBars(peaks(decoded.getChannelData(0), BARS));
      })
      .catch(() => undefined) // The song still plays, only its shape stays flat.
      .finally(() => void context?.close());
    return () => {
      gone = true;
    };
  }, [sound]);

  const secondAt = (clientX: number) => {
    const box = shape.current?.getBoundingClientRect();
    return box ? Math.min(1, Math.max(0, (clientX - box.left) / box.width)) * length : 0;
  };
  const jump = (seconds: number) => {
    if (audio.current) audio.current.currentTime = seconds;
    setAt(seconds);
  };
  const toggle = () => {
    if (playing) audio.current?.pause();
    else void audio.current?.play().catch(() => setPlaying(false));
  };
  const drawn = bars.length ? bars : Array.from({ length: BARS }, () => 0.12);

  return (
    <div className="flex items-center gap-3">
      <audio
        ref={audio}
        onLoadedMetadata={(event) => {
          setLength(event.currentTarget.duration);
          onLength?.(event.currentTarget.duration);
        }}
        onTimeUpdate={(event) => setAt(event.currentTarget.currentTime)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
      />
      <button
        type="button"
        onClick={toggle}
        aria-label={playing ? `Pause ${name}` : `Play ${name}`}
        className="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-indigo-600 text-white hover:bg-indigo-500"
      >
        {playing ? <Pause size={24} /> : <Play size={24} className="translate-x-0.5" />}
      </button>
      <div className="min-w-0 flex-1">
        <div
          ref={shape}
          role="slider"
          tabIndex={0}
          aria-label="Position in the song"
          aria-valuemin={0}
          aria-valuemax={Math.round(length)}
          aria-valuenow={Math.round(at)}
          aria-valuetext={`${clock(at)} of ${clock(length)}`}
          className="relative flex h-20 cursor-pointer touch-pan-y select-none items-center gap-px"
          onKeyDown={(event) => {
            const step = { ArrowRight: 5, ArrowLeft: -5 }[event.key];
            if (step) jump(Math.min(length, Math.max(0, at + step)));
          }}
          onPointerDown={(event) => {
            pressed.current = secondAt(event.clientX);
            event.currentTarget.setPointerCapture?.(event.pointerId);
          }}
          onPointerMove={(event) => {
            const start = pressed.current;
            const now = secondAt(event.clientX);
            if (start !== null && onMark && Math.abs(now - start) > 1) onMark({ from: Math.min(start, now), to: Math.max(start, now) });
          }}
          onPointerUp={(event) => {
            const start = pressed.current;
            pressed.current = null;
            const now = secondAt(event.clientX);
            if (start !== null && (!onMark || Math.abs(now - start) <= 1)) jump(now);
          }}
          onPointerCancel={() => {
            pressed.current = null;
          }}
        >
          {marked && length > 0 && (
            <span
              data-testid="marked-part"
              className="pointer-events-none absolute inset-y-0 rounded-lg border-x-2 border-amber-400 bg-amber-400/20"
              style={{ left: `${(marked.from / length) * 100}%`, width: `${((marked.to - marked.from) / length) * 100}%` }}
            />
          )}
          {drawn.map((bar, index) => (
            <span
              key={index}
              className={`pointer-events-none min-w-0 flex-1 rounded-full ${length && index / BARS < at / length ? 'bg-indigo-400' : 'bg-slate-500/50'}`}
              style={{ height: `${Math.max(6, bar * 100)}%` }}
            />
          ))}
        </div>
        <div className="mt-1 flex justify-between text-xs tabular-nums text-slate-400">
          <span>{clock(at)}</span>
          <span>{clock(length)}</span>
        </div>
      </div>
    </div>
  );
}
