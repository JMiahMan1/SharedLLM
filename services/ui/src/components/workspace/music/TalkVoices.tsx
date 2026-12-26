import { Plus, X } from 'lucide-react';
import { VOICES, type TalkVoice } from '../../../lib/songs';

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';

/** Who speaks in a podcast, and how each one sounds. */
export default function TalkVoices({ voices, onChange, mayGo = () => true }: {
  voices: TalkVoice[]; onChange: (voices: TalkVoice[]) => void;
  /** Whether this person can be taken out; not while they still say something. */
  mayGo?: (id: number) => boolean;
}) {
  const change = (id: number, part: Partial<TalkVoice>) => onChange(voices.map((one) => (one.id === id ? { ...one, ...part } : one)));
  return (
    <fieldset className="space-y-3">
      <legend className="mb-1 text-sm text-slate-300">Who speaks?</legend>
      {voices.map((voice) => (
        <div key={voice.id} className="space-y-2 rounded-2xl border border-white/10 p-3" data-testid="talk-voice">
          <div className="flex items-end gap-2">
            <label className="block min-w-0 flex-1 text-sm text-slate-300">Name<input value={voice.name} onChange={(event) => change(voice.id, { name: event.target.value })} className={`${box} mt-1`} /></label>
            {voices.length > 1 && mayGo(voice.id) && (
              <button type="button" onClick={() => onChange(voices.filter((one) => one.id !== voice.id))} aria-label={`Take ${voice.name || 'this person'} out`} className="grid h-11 w-11 shrink-0 place-items-center text-slate-400 hover:text-white"><X size={18} /></button>
            )}
          </div>
          <label className="block text-sm text-slate-300">
            Voice
            <select value={VOICES.find((one) => one.how === voice.how)?.label ?? ''} onChange={(event) => change(voice.id, { how: VOICES.find((one) => one.label === event.target.value)?.how ?? '' })} className={`${box} mt-1`}>
              {VOICES.map((one) => <option key={one.label} value={one.label}>{one.label}</option>)}
              <option value="">In my own words</option>
            </select>
          </label>
          <label className="block text-sm text-slate-300">
            How the voice sounds
            <textarea value={voice.how} onChange={(event) => change(voice.id, { how: event.target.value })} rows={3} placeholder="Age, warmth, pace, accent" className={`${box} mt-1`} />
          </label>
        </div>
      ))}
      {voices.length < 12 && (
        <button type="button" onClick={() => onChange([...voices, { id: Math.max(...voices.map((one) => one.id)) + 1, name: '', how: VOICES[voices.length % VOICES.length].how }])} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm"><Plus size={18} /> One more person</button>
      )}
    </fieldset>
  );
}
