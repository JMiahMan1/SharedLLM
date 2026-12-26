import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, ChevronDown, Loader2, Mic, Music, Pause, Play, Plus, RotateCcw, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import NumberField from '../../ui/NumberField';
import { errorText } from '../../../lib/errorText';
import { clock, songName, type SongDetails, type WorkspaceSong } from '../../../lib/songs';
import { LINE_CHARS, isNew, linesProblem, openTalk, talkName, talkText, type EditedLine } from '../../../lib/talkLines';
import { api } from '../../../services/api';
import TakesChoice from './TakesChoice';
import TalkVoices from './TalkVoices';

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';
const small = 'glass-button flex min-h-11 min-w-11 items-center justify-center gap-2 px-3 text-sm disabled:opacity-40';

/** Plays one line out of the finished podcast. */
function useOneLine(sound: Blob | undefined) {
  const player = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<number | null>(null);
  useEffect(() => {
    if (!sound) return;
    const url = URL.createObjectURL(sound);
    const audio = new Audio(url);
    player.current = audio;
    return () => {
      audio.pause();
      player.current = null;
      URL.revokeObjectURL(url);
    };
  }, [sound]);
  const toggle = (line: EditedLine) => {
    const audio = player.current;
    if (!audio || line.was?.start_s === undefined || line.was.end_s === undefined) return;
    audio.pause();
    if (playing === line.id) {
      setPlaying(null);
      return;
    }
    const end = line.was.end_s;
    audio.currentTime = line.was.start_s;
    audio.ontimeupdate = () => {
      if (audio.currentTime < end) return;
      audio.pause();
      setPlaying(null);
    };
    audio.onended = () => setPlaying(null);
    setPlaying(line.id);
    audio.play().catch((error) => {
      setPlaying(null);
      toast.error(errorText(error, 'The line could not be played'));
    });
  };
  return { playing, toggle };
}

/** A finished podcast, line by line: change words, mood, voice, order or music. Only what changed is spoken anew. */
export default function EditTalk({ workspaceId, song, details, songs, sound, onOrdered }: {
  workspaceId: string; song: WorkspaceSong; details: SongDetails; songs: WorkspaceSong[]; sound?: Blob; onOrdered: () => void;
}) {
  const begin = useMemo(() => openTalk(details), [details]);
  const [voices, setVoices] = useState(begin.voices);
  const [lines, setLines] = useState(begin.lines);
  const [takes, setTakes] = useState(details.takes ?? 3);
  const { playing, toggle } = useOneLine(sound);
  const before = details.voices ?? {};
  const kept = !!details.parts;
  const fresh = lines.filter((line) => line.voice !== null && (!kept || isNew(line, voices, before))).length;
  const text = talkText(voices, lines);
  const touched = lines.some((line) => line.again) || voices.some((voice) => before[voice.name.trim()] !== voice.how.trim()) || text !== talkText(begin.voices, begin.lines);
  const problem = linesProblem(voices, lines);
  const tunes = songs.filter((one) => !one.details?.voices);
  const order = useMutation({
    mutationFn: () => api.orderWorkspaceTalk(workspaceId, {
      name: talkName(song.path), text, takes, voices: Object.fromEntries(voices.map((voice) => [voice.name.trim(), voice.how.trim()])),
      ...(kept ? { path: song.path, again: lines.flatMap((line, at) => (line.again ? [at + 1] : [])) } : {}),
    }),
    onSuccess: () => {
      toast.success('The changed podcast is being made. The one you have stays.');
      onOrdered();
    },
    onError: (error) => toast.error(errorText(error, 'The podcast could not be changed')),
  });
  const change = (id: number, part: Partial<EditedLine>) => setLines((all) => all.map((one) => (one.id === id ? { ...one, ...part } : one)));
  const move = (at: number, by: number) => setLines((all) => {
    const next = [...all];
    [next[at], next[at + by]] = [next[at + by], next[at]];
    return next;
  });
  const add = (after: number, music: boolean) => setLines((all) => {
    const line: EditedLine = {
      id: Math.max(-1, ...all.map((one) => one.id)) + 1, voice: music ? null : all.slice(0, after + 1).findLast((one) => one.voice !== null)?.voice ?? voices[0].id,
      text: '', how: '', music: music ? tunes[0]?.path ?? '' : '', from: music ? 0 : null, to: music ? 10 : null, under: false, again: false,
    };
    return [...all.slice(0, after + 1), line, ...all.slice(after + 1)];
  });

  return (
    <div className="space-y-4" data-testid="edit-talk">
      <p className="text-sm text-slate-400">
        {kept ? 'Change words, mood, order or music. Only the lines you change are spoken again; all others stay exactly as they are.'
          : 'The single lines of this podcast were not kept, so all of it is spoken again when you change something.'}
      </p>
      <details className="group rounded-2xl border border-white/10 px-3 py-1">
        <summary className="flex min-h-11 cursor-pointer items-center justify-between gap-2 text-slate-200">
          <span className="min-w-0 break-words">Voices: {voices.map((voice) => voice.name || '?').join(', ')}</span>
          <ChevronDown size={18} aria-hidden className="shrink-0 text-slate-400 group-open:rotate-180" />
        </summary>
        <div className="py-2">
          <TalkVoices voices={voices} onChange={setVoices} mayGo={(id) => !lines.some((line) => line.voice === id)} />
          <p className="mt-2 text-sm text-slate-400">Whoever gets another voice says all their lines anew.</p>
        </div>
      </details>
      <ol className="space-y-3">
        {lines.map((line, at) => {
          const spoken = line.voice !== null;
          const anew = spoken && kept && isNew(line, voices, before);
          const missed = spoken && !anew && line.was?.words && (line.was.heard ?? 0) < line.was.words;
          return (
            <li key={line.id} className={`space-y-2 rounded-2xl border p-3 ${anew ? 'border-indigo-400/60 bg-indigo-500/10' : 'border-white/10'}`} data-testid="talk-line">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm text-slate-400">
                  Line {at + 1}{line.was?.start_s !== undefined ? ` at ${clock(line.was.start_s)}` : ''}{anew ? ' | will be spoken' : ''}
                </p>
                {line.was?.end_s !== undefined && (
                  <button type="button" onClick={() => toggle(line)} disabled={!sound} aria-label={playing === line.id ? `Stop line ${at + 1}` : `Play line ${at + 1}`} className={small}>{playing === line.id ? <Pause size={16} /> : <Play size={16} />}</button>
                )}
              </div>
              {spoken ? (
                <>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className="block text-sm text-slate-300">
                      Who
                      <select value={line.voice ?? ''} onChange={(event) => change(line.id, { voice: Number(event.target.value) })} className={`${box} mt-1`}>
                        {voices.map((voice) => <option key={voice.id} value={voice.id}>{voice.name || '?'}</option>)}
                      </select>
                    </label>
                    <label className="block text-sm text-slate-300">Mood<input value={line.how} maxLength={80} onChange={(event) => change(line.id, { how: event.target.value })} placeholder="amused" className={`${box} mt-1`} /></label>
                  </div>
                  <label className="block text-sm text-slate-300">
                    Words
                    <textarea value={line.text} maxLength={LINE_CHARS} onChange={(event) => change(line.id, { text: event.target.value })} rows={Math.min(8, Math.max(2, Math.ceil(line.text.length / 45)))} className={`${box} mt-1`} />
                  </label>
                  {missed ? <p className="text-sm text-amber-300">{line.was?.heard} of {line.was?.words} words can be made out{line.was?.missing?.length ? `. Not clear: ${line.was.missing.join(', ')}` : ''}.</p> : null}
                </>
              ) : (
                <>
                  <label className="block text-sm text-slate-300">
                    Music
                    <select value={line.music} onChange={(event) => change(line.id, { music: event.target.value })} className={`${box} mt-1`}>
                      {!tunes.some((one) => one.path === line.music) && <option value={line.music}>{line.music ? songName(line.music) : 'Choose a song'}</option>}
                      {tunes.map((one) => <option key={one.path} value={one.path}>{songName(one.path)}</option>)}
                    </select>
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="block text-sm text-slate-300">From second<NumberField value={line.from} onValue={(from) => change(line.id, { from })} className={`${box} mt-1`} /></label>
                    <label className="block text-sm text-slate-300">To second<NumberField value={line.to} onValue={(to) => change(line.id, { to })} placeholder="the end" className={`${box} mt-1`} /></label>
                  </div>
                  <label className="flex min-h-11 items-center gap-3 text-sm text-slate-300">
                    <input type="checkbox" checked={line.under} onChange={(event) => change(line.id, { under: event.target.checked })} className="h-5 w-5 shrink-0" />
                    Goes on softly under the words, for the beginning or the end
                  </label>
                </>
              )}
              <div className="flex flex-wrap gap-2">
                {spoken && kept && line.was?.text && (
                  <button type="button" aria-pressed={line.again} onClick={() => change(line.id, { again: !line.again })} className={`${small} ${line.again ? 'border-indigo-400/60 text-indigo-100' : ''}`}><RotateCcw size={16} aria-hidden /> Say it again</button>
                )}
                <button type="button" onClick={() => move(at, -1)} disabled={at === 0} aria-label={`Move line ${at + 1} up`} className={small}><ArrowUp size={16} /></button>
                <button type="button" onClick={() => move(at, 1)} disabled={at === lines.length - 1} aria-label={`Move line ${at + 1} down`} className={small}><ArrowDown size={16} /></button>
                <button type="button" onClick={() => setLines((all) => all.filter((one) => one.id !== line.id))} aria-label={`Delete line ${at + 1}`} className={small}><Trash2 size={16} /></button>
                <button type="button" onClick={() => add(at, false)} aria-label={`Add words after line ${at + 1}`} className={small}><Plus size={16} aria-hidden /> Words</button>
                <button type="button" onClick={() => add(at, true)} aria-label={`Add music after line ${at + 1}`} className={small}><Music size={16} aria-hidden /> Music</button>
              </div>
            </li>
          );
        })}
      </ol>
      {!lines.length && <button type="button" onClick={() => add(-1, false)} className={small}><Plus size={16} aria-hidden /> Add a line</button>}
      <TakesChoice value={takes} onChange={setTakes} />
      <div className={`-mx-1 space-y-2 rounded-2xl border border-white/10 bg-slate-900 p-2 ${touched ? 'sticky bottom-0' : ''}`}>
        <p className={`px-1 text-sm ${touched && problem ? 'text-amber-300' : 'text-slate-300'}`} role="status">
          {!touched ? 'Nothing is changed yet.' : problem || (fresh ? `${fresh} of ${lines.filter((line) => line.voice !== null).length} lines will be spoken.` : 'No line has to be spoken again, only put together.')}
        </p>
        <button type="button" disabled={!touched || !!problem || order.isPending} onClick={() => order.mutate()} className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50">
          {order.isPending ? <Loader2 size={18} className="animate-spin" /> : <Mic size={18} />} Make the changed podcast
        </button>
      </div>
    </div>
  );
}
