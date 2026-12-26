import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Loader2, Mic, Plus, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../../lib/errorText';
import { VOICES, talkProblem, type TalkVoice } from '../../../lib/songs';
import { api } from '../../../services/api';

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';

/** A podcast, an interview or a scene: who speaks, how each one sounds, and what they say. */
export default function NewTalk({ workspaceId, onOrdered }: { workspaceId: string; onOrdered: () => void }) {
  const [name, setName] = useState('');
  const [voices, setVoices] = useState<TalkVoice[]>([
    { id: 0, name: 'Host', how: VOICES[0].how },
    { id: 1, name: 'Guest', how: VOICES[1].how },
  ]);
  const [text, setText] = useState('');
  const order = useMutation({
    mutationFn: () => api.orderWorkspaceTalk(workspaceId, {
      name: name.trim() || 'conversation', text: text.trim(), voices: Object.fromEntries(voices.map((voice) => [voice.name.trim(), voice.how.trim()])),
    }),
    onSuccess: () => {
      toast.success('The conversation is being recorded. You can close this page.');
      onOrdered();
    },
    onError: (error) => toast.error(errorText(error, 'The conversation could not be ordered')),
  });
  const change = (id: number, part: Partial<TalkVoice>) => setVoices((all) => all.map((one) => (one.id === id ? { ...one, ...part } : one)));
  const problem = talkProblem(voices, text);
  const send = (event: FormEvent) => {
    event.preventDefault();
    order.mutate();
  };
  return (
    <form onSubmit={send} className="space-y-4" data-testid="new-talk">
      <h2 className="text-xl font-semibold text-white">New podcast</h2>
      <label className="block text-sm text-slate-300">Name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="On the porch" className={`${box} mt-1`} /></label>
      <fieldset className="space-y-3">
        <legend className="mb-1 text-sm text-slate-300">Who speaks?</legend>
        {voices.map((voice) => (
          <div key={voice.id} className="space-y-2 rounded-2xl border border-white/10 p-3" data-testid="talk-voice">
            <div className="flex items-end gap-2">
              <label className="block min-w-0 flex-1 text-sm text-slate-300">Name<input value={voice.name} onChange={(event) => change(voice.id, { name: event.target.value })} className={`${box} mt-1`} /></label>
              {voices.length > 1 && (
                <button type="button" onClick={() => setVoices((all) => all.filter((one) => one.id !== voice.id))} aria-label={`Take ${voice.name || 'this person'} out`} className="grid h-11 w-11 shrink-0 place-items-center text-slate-400 hover:text-white"><X size={18} /></button>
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
          <button type="button" onClick={() => setVoices((all) => [...all, { id: Math.max(...all.map((one) => one.id)) + 1, name: '', how: VOICES[all.length % VOICES.length].how }])} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm"><Plus size={18} /> One more person</button>
        )}
      </fieldset>
      <label className="block text-sm text-slate-300">
        What they say
        <textarea value={text} onChange={(event) => setText(event.target.value)} rows={12} placeholder={'Host: Welcome to the porch.\nGuest (amused): (laugh) Thank you!'} className={`${box} mt-1`} />
        <span className="mt-1 block text-slate-400">Each line begins with a name. A mood may follow in brackets, and (laugh) or (sigh) may stand in the words.</span>
      </label>
      {text.trim() && problem && <p role="alert" className="text-sm text-amber-300">{problem}</p>}
      <button type="submit" disabled={order.isPending || !!problem} className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50">
        {order.isPending ? <Loader2 size={18} className="animate-spin" /> : <Mic size={18} />} Record it
      </button>
    </form>
  );
}
