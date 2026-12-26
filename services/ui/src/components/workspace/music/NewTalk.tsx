import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Loader2, Mic, Music } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../../lib/errorText';
import { VOICES, songName, talkProblem, type TalkVoice, type WorkspaceSong } from '../../../lib/songs';
import { api } from '../../../services/api';
import TakesChoice from './TakesChoice';
import TalkVoices from './TalkVoices';

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';

/** A podcast, an interview or a scene: who speaks, how each one sounds, and what they say. */
export default function NewTalk({ workspaceId, songs, onOrdered }: { workspaceId: string; songs: WorkspaceSong[]; onOrdered: () => void }) {
  const [name, setName] = useState('');
  const [voices, setVoices] = useState<TalkVoice[]>([
    { id: 0, name: 'Host', how: VOICES[0].how },
    { id: 1, name: 'Guest', how: VOICES[1].how },
  ]);
  const [text, setText] = useState('');
  const [takes, setTakes] = useState(3);
  const [tune, setTune] = useState('');
  const order = useMutation({
    mutationFn: () => api.orderWorkspaceTalk(workspaceId, {
      name: name.trim() || 'conversation', text: text.trim(), voices: Object.fromEntries(voices.map((voice) => [voice.name.trim(), voice.how.trim()])), takes,
    }),
    onSuccess: () => {
      toast.success('The conversation is being recorded. You can close this page.');
      onOrdered();
    },
    onError: (error) => toast.error(errorText(error, 'The conversation could not be ordered')),
  });
  const problem = talkProblem(voices, text);
  const send = (event: FormEvent) => {
    event.preventDefault();
    order.mutate();
  };
  return (
    <form onSubmit={send} className="space-y-4" data-testid="new-talk">
      <h2 className="text-xl font-semibold text-white">New podcast</h2>
      <label className="block text-sm text-slate-300">Name<input value={name} onChange={(event) => setName(event.target.value)} placeholder="On the porch" className={`${box} mt-1`} /></label>
      <TalkVoices voices={voices} onChange={setVoices} />
      <label className="block text-sm text-slate-300">
        What they say
        <textarea value={text} onChange={(event) => setText(event.target.value)} rows={12} placeholder={'Host: Welcome to the porch.\nGuest (amused): (laugh) Thank you!'} className={`${box} mt-1`} />
        <span className="mt-1 block text-slate-400">Each line begins with a name. A mood may follow in brackets, and (laugh) or (sigh) may stand in the words.</span>
      </label>
      {songs.length > 0 && (
        <div className="space-y-2 rounded-2xl border border-white/10 p-3">
          <label className="block text-sm text-slate-300">
            Music from this workspace
            <select value={tune} onChange={(event) => setTune(event.target.value)} className={`${box} mt-1`}>
              <option value="">Choose a song</option>
              {songs.map((song) => <option key={song.path} value={song.path}>{songName(song.path)}</option>)}
            </select>
          </label>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={!tune} onClick={() => setText((now) => `[Music: ${tune} 0:00-0:14 under]\n${now}`)} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm disabled:opacity-50"><Music size={16} aria-hidden /> At the beginning</button>
            <button type="button" disabled={!tune} onClick={() => setText((now) => `${now.trimEnd()}\n[Music: ${tune} 0:00-0:10]\n`.trimStart())} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm disabled:opacity-50"><Music size={16} aria-hidden /> After the last line</button>
          </div>
          <p className="text-sm text-slate-400">It becomes a line of its own. The times say which part of the song is played, and the word under keeps it softly under the words.</p>
        </div>
      )}
      <TakesChoice value={takes} onChange={setTakes} />
      {text.trim() && problem && <p role="alert" className="text-sm text-amber-300">{problem}</p>}
      <button type="submit" disabled={order.isPending || !!problem} className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50">
        {order.isPending ? <Loader2 size={18} className="animate-spin" /> : <Mic size={18} />} Record it
      </button>
    </form>
  );
}
