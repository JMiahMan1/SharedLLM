import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Loader2, Music } from 'lucide-react';
import toast from 'react-hot-toast';
import NumberField from '../../ui/NumberField';
import { errorText } from '../../../lib/errorText';
import { MAX_SECONDS, clock } from '../../../lib/songs';
import { api } from '../../../services/api';
import { box, chip, main } from './look';

const KEYS = ['major', 'minor'].flatMap((mode) => ['C', 'Db', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B'].map((note) => `${note} ${mode}`));

const STYLES = [
  { label: 'Folk with harmonies', prompt: 'warm acoustic folk ballad, close three-part vocal harmonies, fingerpicked acoustic guitar, violin, clear vocals' },
  { label: 'Worship', prompt: 'uplifting acoustic worship song, piano and guitar, choir in the chorus, hopeful, clear vocals' },
  { label: 'Hymn', prompt: 'reverent traditional hymn, four-part choir, pipe organ, slow and majestic' },
  { label: 'Children', prompt: "cheerful children's song, ukulele, hand claps, children's choir, simple catchy melody" },
  { label: 'Quiet piano', prompt: 'calm solo piano, soft and warm, no vocals' },
];

/** A new song: how it sounds, what is sung, and for those who want to, key, tempo and several versions. */
export default function NewSong({ onOrdered, workspaceId }: { workspaceId: string; onOrdered: () => void }) {
  const [name, setName] = useState('');
  const [prompt, setPrompt] = useState('');
  const [sung, setSung] = useState<'own' | 'auto' | 'none'>('own');
  const [lyrics, setLyrics] = useState('');
  const [seconds, setSeconds] = useState(180);
  const [key, setKey] = useState('');
  const [bpm, setBpm] = useState<number | null>(null);
  const [seed, setSeed] = useState<number | null>(null);
  const [versions, setVersions] = useState(1);
  const order = useMutation({
    mutationFn: () => api.orderWorkspaceSong(workspaceId, {
      prompt: prompt.trim(), name: name.trim() || 'song', seconds, lyrics: sung === 'own' ? lyrics.trim() : sung === 'auto' ? 'auto' : '',
      ...(key ? { key } : {}), ...(bpm ? { bpm } : {}), ...(seed !== null ? { seed } : {}), ...(versions > 1 ? { versions } : {}),
    }),
    onSuccess: () => {
      toast.success(versions > 1 ? `${versions} versions are being made. You can close this page.` : 'The song is being made. You can close this page.');
      onOrdered();
    },
    onError: (error) => toast.error(errorText(error, 'The song could not be ordered')),
  });
  const send = (event: FormEvent) => {
    event.preventDefault();
    order.mutate();
  };
  return (
    <form onSubmit={send} className="space-y-4" data-testid="new-song">
      <h2 className="text-xl font-semibold text-white">New song</h2>
      <label className="block text-sm text-slate-300">Name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="Coming home" className={`${box} mt-1`} /></label>
      <div>
        <label className="block text-sm text-slate-300">
          How should it sound?
          <textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} rows={3} placeholder="Style, voice, instruments, mood" className={`${box} mt-1`} />
        </label>
        <div className="mt-2 flex flex-wrap gap-2">
          {STYLES.map((style) => <button key={style.label} type="button" onClick={() => setPrompt(style.prompt)} className={chip(prompt === style.prompt)}>{style.label}</button>)}
        </div>
      </div>
      <div role="radiogroup" aria-label="Words" className="flex flex-wrap gap-2">
        {([['own', 'My own words'], ['auto', 'Write words for me'], ['none', 'No singing']] as const).map(([id, label]) => (
          <button key={id} type="button" role="radio" aria-checked={sung === id} onClick={() => setSung(id)} className={chip(sung === id)}>{label}</button>
        ))}
      </div>
      {sung === 'own' && (
        <label className="block text-sm text-slate-300">
          Words
          <textarea value={lyrics} onChange={(event) => setLyrics(event.target.value)} rows={12} placeholder={'[Verse 1]\n...\n\n[Chorus]\n...'} className={`${box} mt-1`} />
          <span className="mt-1 block text-slate-400">Lines like [Verse 1], [Chorus] and [Bridge] say which part it is.</span>
        </label>
      )}
      <label className="block text-sm text-slate-300">
        <span className="flex justify-between"><span>Length</span><span className="tabular-nums">{clock(seconds)}</span></span>
        <input type="range" min={10} max={MAX_SECONDS} step={5} value={seconds} onChange={(event) => setSeconds(Number(event.target.value))} aria-label="Length" className="min-h-11 w-full" />
      </label>
      <label className="block text-sm text-slate-300">
        Versions
        <select value={versions} onChange={(event) => setVersions(Number(event.target.value))} className={`${box} mt-1`}>
          {[1, 2, 3, 4].map((count) => <option key={count} value={count}>{count === 1 ? 'One' : `${count} to choose from`}</option>)}
        </select>
        <span className="mt-1 block text-slate-400">Each one is sung differently. The list says how many of the words can be made out in each.</span>
      </label>
      <details className="rounded-2xl border border-white/10 p-3">
        <summary className="flex min-h-11 cursor-pointer items-center text-slate-200">Key, tempo and seed</summary>
        <div className="grid gap-3 pt-3 sm:grid-cols-3">
          <label className="block text-sm text-slate-300">
            Key
            <select value={key} onChange={(event) => setKey(event.target.value)} className={`${box} mt-1`}>
              <option value="">Whatever fits</option>
              {KEYS.map((one) => <option key={one} value={one}>{one}</option>)}
            </select>
          </label>
          <label className="block text-sm text-slate-300">Beats a minute<NumberField value={bpm} onValue={setBpm} inputMode="numeric" placeholder="Whatever fits" className={`${box} mt-1`} /></label>
          <label className="block text-sm text-slate-300">Seed<NumberField value={seed} onValue={setSeed} inputMode="numeric" placeholder="Any" className={`${box} mt-1`} /></label>
        </div>
        <p className="mt-2 text-sm text-slate-400">The same seed with the same words and settings gives the same song again.</p>
      </details>
      <button type="submit" disabled={order.isPending || !prompt.trim() || (sung === 'own' && !lyrics.trim())} className={main}>
        {order.isPending ? <Loader2 size={18} className="animate-spin" /> : <Music size={18} />} Make the song
      </button>
    </form>
  );
}
