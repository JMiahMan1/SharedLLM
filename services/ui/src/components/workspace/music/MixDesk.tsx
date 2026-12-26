import { useState } from 'react';
import { Loader2, Plus, SlidersHorizontal, Trash2 } from 'lucide-react';
import { freshTrack, songName, type MixFormat, type MixTrack, type WorkspaceSong } from '../../../lib/songs';

type Knob = 'start_s' | 'from_s' | 'gain_db' | 'pan' | 'fade_in_s' | 'fade_out_s' | 'tempo' | 'semitones' | 'bass_db' | 'treble_db' | 'room';

const signed = (value: number, unit: string) => `${value > 0 ? '+' : ''}${value}${unit}`;

const MORE: { id: Knob; label: string; min: number; max: number; step: number; say: (value: number) => string }[] = [
  { id: 'pan', label: 'Left or right', min: -1, max: 1, step: 0.1, say: (v) => (v === 0 ? 'middle' : `${Math.round(Math.abs(v) * 100)} % ${v < 0 ? 'left' : 'right'}`) },
  { id: 'fade_in_s', label: 'Fade in', min: 0, max: 15, step: 0.5, say: (v) => `${v} s` },
  { id: 'fade_out_s', label: 'Fade out', min: 0, max: 15, step: 0.5, say: (v) => `${v} s` },
  { id: 'semitones', label: 'Higher or lower', min: -12, max: 12, step: 1, say: (v) => signed(v, v === 1 || v === -1 ? ' half step' : ' half steps') },
  { id: 'tempo', label: 'Speed', min: 0.5, max: 2, step: 0.05, say: (v) => `${Math.round(v * 100)} %` },
  { id: 'bass_db', label: 'Bass', min: -12, max: 12, step: 1, say: (v) => signed(v, ' dB') },
  { id: 'treble_db', label: 'Treble', min: -12, max: 12, step: 1, say: (v) => signed(v, ' dB') },
  { id: 'room', label: 'Room', min: 0, max: 1, step: 0.1, say: (v) => (v === 0 ? 'dry' : `${Math.round(v * 100)} %`) },
];

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';

function Slide({ label, value, min, max, step, say, onChange }: {
  label: string; value: number; min: number; max: number; step: number; say: string; onChange: (value: number) => void;
}) {
  return (
    <label className="block text-sm text-slate-300">
      <span className="flex justify-between gap-2"><span>{label}</span><span className="tabular-nums text-slate-400">{say}</span></span>
      <input type="range" min={min} max={max} step={step} value={value} aria-label={label} onChange={(event) => onChange(Number(event.target.value))} className="min-h-11 w-full" />
    </label>
  );
}

/** The mixing desk: put voices and instruments together, or cut and convert one song. */
export default function MixDesk({ songs, first, busy, onMix }: {
  songs: WorkspaceSong[];
  first: string;
  busy: boolean;
  onMix: (tracks: MixTrack[], name: string, format: MixFormat) => void;
}) {
  const [tracks, setTracks] = useState<MixTrack[]>(() => [freshTrack(first)]);
  const [open, setOpen] = useState<number | null>(null);
  const [name, setName] = useState(`${songName(first)} mix`);
  const [format, setFormat] = useState<MixFormat>('wav');
  const change = (at: number, news: Partial<MixTrack>) =>
    setTracks((before) => before.map((track, index) => (index === at ? { ...track, ...news } : track)));

  return (
    <div className="space-y-3" data-testid="mix-desk">
      <p className="text-sm text-slate-400">Put voices and instruments together, cut a song, or save it as MP3. The originals stay as they are.</p>
      {tracks.map((track, at) => (
        <div key={at} className="space-y-2 rounded-2xl border border-white/10 bg-white/5 p-3" data-testid="mix-track">
          <div className="flex items-center gap-2">
            <select value={track.path} onChange={(event) => change(at, { path: event.target.value })} aria-label={`Sound of track ${at + 1}`} className={box}>
              {songs.map((song) => <option key={song.path} value={song.path}>{songName(song.path)}</option>)}
            </select>
            {tracks.length > 1 && (
              <button type="button" onClick={() => setTracks((before) => before.filter((_, index) => index !== at))} aria-label={`Take track ${at + 1} out`} className="grid h-11 w-11 shrink-0 place-items-center rounded-xl text-slate-400 hover:text-rose-300">
                <Trash2 size={18} />
              </button>
            )}
          </div>
          <Slide label="Volume" value={track.gain_db} min={-30} max={12} step={1} say={signed(track.gain_db, ' dB')} onChange={(value) => change(at, { gain_db: value })} />
          <button type="button" aria-expanded={open === at} onClick={() => setOpen(open === at ? null : at)} className="flex min-h-11 items-center gap-2 text-sm text-indigo-300">
            <SlidersHorizontal size={16} /> {open === at ? 'Fewer settings' : 'Cut, move, sound'}
          </button>
          {open === at && (
            <>
              <div className="grid grid-cols-1 gap-2 min-[420px]:grid-cols-3">
                {([['start_s', 'Starts at (s)'], ['from_s', 'Cut from (s)'], ['to_s', 'Cut to (s)']] as const).map(([id, label]) => (
                  <label key={id} className="block text-sm text-slate-300">
                    {label}
                    <input type="number" inputMode="decimal" min={0} step="any" value={track[id] ?? ''} placeholder={id === 'to_s' ? 'end' : undefined}
                      onChange={(event) => change(at, { [id]: event.target.value === '' ? (id === 'to_s' ? undefined : 0) : Number(event.target.value) })} className={`${box} mt-1`} />
                  </label>
                ))}
              </div>
              <div className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
                {MORE.map((knob) => (
                  <Slide key={knob.id} label={knob.label} value={track[knob.id]} min={knob.min} max={knob.max} step={knob.step} say={knob.say(track[knob.id])} onChange={(value) => change(at, { [knob.id]: value })} />
                ))}
              </div>
            </>
          )}
        </div>
      ))}
      <button type="button" onClick={() => setTracks((before) => [...before, freshTrack(songs.find((song) => !before.some((track) => track.path === song.path))?.path ?? first)])} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm">
        <Plus size={16} /> Add a track
      </button>
      <div className="grid gap-2 sm:grid-cols-[1fr_auto]">
        <label className="block text-sm text-slate-300">Name<input value={name} onChange={(event) => setName(event.target.value)} className={`${box} mt-1`} /></label>
        <label className="block text-sm text-slate-300">
          File
          <select value={format} onChange={(event) => setFormat(event.target.value as MixFormat)} className={`${box} mt-1`}>
            <option value="wav">WAV, best quality</option>
            <option value="flac">FLAC, best quality, smaller</option>
            <option value="mp3">MP3, for sending</option>
          </select>
        </label>
      </div>
      <button type="button" disabled={busy || !name.trim()} onClick={() => onMix(tracks, name.trim(), format)} className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50">
        {busy ? <Loader2 size={18} className="animate-spin" /> : <SlidersHorizontal size={18} />} Mix
      </button>
    </div>
  );
}
