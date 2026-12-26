import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Download, Loader2, Mic, Music, Plus, X } from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../../ui/Modal';
import { errorText } from '../../../lib/errorText';
import {
  CHANGES, MAX_SECONDS, PARTS, TRACKS, clock, orderLine, songLine, songName,
  type MixFormat, type MixTrack, type SongChange, type SongChangeRequest, type SongSheet, type WorkspaceSong,
} from '../../../lib/songs';
import { saveBlob } from '../../../lib/saveFile';
import { api } from '../../../services/api';
import { box, chip, main } from './look';
import EditTalk from './EditTalk';
import MixDesk from './MixDesk';
import NewSong from './NewSong';
import NewTalk from './NewTalk';
import SongSheets from './SongSheets';
import SongSteps from './SongSteps';
import SongPlayer, { type Marked } from './SongPlayer';

/** Chosen instead of a path: the page for a new podcast. */
const TALK = ':talk';

function ChangeSong({ song, change, marked, length, busy, onMark, onChange }: {
  song: WorkspaceSong; change: SongChange; marked: Marked | null; length: number; busy: boolean;
  onMark: (part: Marked) => void; onChange: (request: SongChangeRequest) => void;
}) {
  const about = CHANGES.find((one) => one.id === change) ?? CHANGES[0];
  const room = Math.max(0, Math.floor(MAX_SECONDS - length));
  const [prompt, setPrompt] = useState(change === 'style' || !song.prompt || song.prompt.startsWith('mix of') ? '' : song.prompt);
  const [lyrics, setLyrics] = useState(song.details?.lyrics === '[Instrumental]' ? '' : song.details?.lyrics ?? '');
  const [track, setTrack] = useState(change === 'accompany' ? 'guitar' : change === 'add' ? 'backing_vocals' : 'vocals');
  const [closeness, setCloseness] = useState(0.4);
  const [seconds, setSeconds] = useState(30);
  const [at, setAt] = useState<'start' | 'end'>('end');
  const describes = change === 'style' || change === 'section' || change === 'longer';
  const usesTrack = change === 'add' || change === 'separate' || change === 'accompany';
  const ready = (!describes || prompt.trim()) && (change !== 'section' || (marked && marked.to - marked.from >= 1)) && (change !== 'longer' || room >= 5);
  const send = () => onChange({
    path: song.path, change, ...(change === 'sheets' ? {} : { prompt: prompt.trim() }),
    ...(change === 'separate' ? {} : { lyrics: lyrics.trim() }),
    ...(usesTrack ? { track } : {}),
    ...(change === 'style' ? { closeness } : {}),
    ...(change === 'section' && marked ? { from_s: Number(marked.from.toFixed(2)), to_s: Number(marked.to.toFixed(2)) } : {}),
    ...(change === 'longer' ? { seconds: Math.min(seconds, room), at } : {}),
  });
  return (
    <div className="space-y-4" data-testid={`change-${change}`}>
      <p className="text-sm text-slate-400">{about.help}</p>
      {change === 'section' && (
        <div className="grid grid-cols-2 gap-2">
          {(['from', 'to'] as const).map((side) => (
            <label key={side} className="block text-sm text-slate-300">
              {side === 'from' ? 'From second' : 'To second'}
              <input type="number" inputMode="decimal" min={0} max={Math.ceil(length)} step="any" value={marked ? Number(marked[side].toFixed(1)) : ''}
                onChange={(event) => {
                  const value = Math.min(length, Math.max(0, Number(event.target.value)));
                  const part = { from: marked?.from ?? 0, to: marked?.to ?? length, [side]: value };
                  onMark(part);
                }} className={`${box} mt-1`} />
            </label>
          ))}
        </div>
      )}
      {usesTrack && (
        <label className="block text-sm text-slate-300">
          {change === 'separate' ? 'What to take out' : 'What to add'}
          <select value={track} onChange={(event) => setTrack(event.target.value)} className={`${box} mt-1`}>
            {(change === 'separate' ? PARTS : TRACKS).map((one) => <option key={one.id} value={one.id}>{one.label}</option>)}
          </select>
        </label>
      )}
      {change !== 'separate' && change !== 'sheets' && (
        <label className="block text-sm text-slate-300">
          How should it sound?
          <textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} rows={2} placeholder="Style, voice, instruments, mood" className={`${box} mt-1`} />
        </label>
      )}
      {change === 'style' && (
        <label className="block text-sm text-slate-300">
          <span className="flex justify-between"><span>Close to the original</span><span className="tabular-nums">{Math.round(closeness * 100)} %</span></span>
          <input type="range" min={0} max={1} step={0.05} value={closeness} onChange={(event) => setCloseness(Number(event.target.value))} aria-label="Close to the original" className="min-h-11 w-full" />
        </label>
      )}
      {change === 'longer' && (room < 5 ? <p className="text-sm text-amber-300">This song already has the greatest length, {clock(MAX_SECONDS)}.</p> : (
        <>
          <div role="radiogroup" aria-label="Where" className="flex flex-wrap gap-2">
            {([['end', 'At the end'], ['start', 'At the beginning']] as const).map(([id, label]) => (
              <button key={id} type="button" role="radio" aria-checked={at === id} onClick={() => setAt(id)} className={chip(at === id)}>{label}</button>
            ))}
          </div>
          <label className="block text-sm text-slate-300">
            <span className="flex justify-between"><span>How much longer</span><span className="tabular-nums">{Math.min(seconds, room)} s</span></span>
            <input type="range" min={5} max={room} step={1} value={Math.min(seconds, room)} onChange={(event) => setSeconds(Number(event.target.value))} aria-label="How much longer" className="min-h-11 w-full" />
          </label>
        </>
      ))}
      {change !== 'separate' && (
        <label className="block text-sm text-slate-300">
          {change === 'sheets' ? 'Words, exactly as they are sung' : 'Words of the whole song'}
          <textarea value={lyrics} onChange={(event) => setLyrics(event.target.value)} rows={8} placeholder="Empty when nobody sings" className={`${box} mt-1`} />
        </label>
      )}
      <button type="button" disabled={busy || !ready} onClick={send} className={main}>
        {busy ? <Loader2 size={18} className="animate-spin" /> : <Music size={18} />} {about.action}
      </button>
    </div>
  );
}

function OneSong({ workspaceId, song, songs, sheets, onOrdered }: { workspaceId: string; song: WorkspaceSong; songs: WorkspaceSong[]; sheets: SongSheet[]; onOrdered: (path?: string) => void }) {
  const [tab, setTab] = useState<'about' | 'talk' | 'mix' | 'steps' | SongChange>('about');
  const [marked, setMarked] = useState<Marked | null>(null);
  const [length, setLength] = useState(song.details?.duration_s ?? 0);
  const sound = useQuery({
    queryKey: ['studio', 'sound', workspaceId, song.path, song.made_at],
    queryFn: () => api.fetchWorkspaceFileRaw(workspaceId, song.path),
    staleTime: Infinity,
    gcTime: 60_000,
  });
  const change = useMutation({
    mutationFn: (request: SongChangeRequest) => api.changeWorkspaceSong(workspaceId, request),
    onSuccess: (_made, request) => {
      toast.success(request.change === 'sheets' ? 'The notes are being written. It takes a few minutes.' : 'It is being made and will be a new song in the list.');
      onOrdered();
    },
    onError: (error) => toast.error(errorText(error, 'The song could not be changed')),
  });
  const mix = useMutation({
    mutationFn: ({ tracks, name, format }: { tracks: MixTrack[]; name: string; format: MixFormat }) => api.mixWorkspaceSongs(workspaceId, tracks, name, format),
    onSuccess: (made) => {
      toast.success(`Saved as ${songName(made.path)}`);
      onOrdered(made.path);
    },
    onError: (error) => toast.error(errorText(error, 'The mix could not be made')),
  });
  const save = () => {
    if (!sound.data) return;
    saveBlob(sound.data, song.path).catch((error) => toast.error(errorText(error, 'The song could not be saved')));
  };
  const lyrics = song.details?.lyrics;
  const talk = song.details?.voices && song.details.lines ? song.details : null;
  const heard = song.details?.words_heard;
  return (
    <div className="space-y-4" data-testid="one-song">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="break-words text-xl font-semibold text-white">{songName(song.path)}</h2>
          <p className="text-sm text-slate-400">{songLine(song)}</p>
        </div>
        <button type="button" onClick={save} disabled={!sound.data} aria-label="Save on this device" className="glass-button grid h-11 w-11 shrink-0 place-items-center disabled:opacity-50"><Download size={18} /></button>
      </div>
      {sound.data ? (
        <SongPlayer sound={sound.data} name={songName(song.path)} marked={tab === 'section' ? marked : null} onMark={tab === 'section' ? setMarked : undefined} onLength={setLength} />
      ) : sound.isError ? (
        <p role="alert" className="text-sm text-rose-300">{errorText(sound.error, 'The song could not be opened')}</p>
      ) : (
        <p className="flex h-24 items-center gap-2 text-sm text-slate-400"><Loader2 size={18} className="animate-spin" /> Opening the song</p>
      )}
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="What to do with the song">
        {[{ id: 'about' as const, label: 'Words' }, ...(talk ? [{ id: 'talk' as const, label: 'Edit the podcast' }] : CHANGES), { id: 'mix' as const, label: 'Mix and export' }, { id: 'steps' as const, label: 'How it was made' }].map((one) => (
          <button key={one.id} type="button" role="tab" aria-selected={tab === one.id} onClick={() => setTab(one.id)} className={chip(tab === one.id)}>{one.label}</button>
        ))}
      </div>
      {tab === 'about' ? (
        <div className="space-y-3 text-sm">
          {song.prompt && <p className="text-slate-400">{song.prompt}</p>}
          {heard?.missing?.length ? <p className="text-amber-300">Not clear when listening: {heard.missing.join(', ')}</p> : null}
          {song.details?.warnings?.map((warning) => <p key={warning} className="text-amber-300">{warning}</p>)}
          <p className="whitespace-pre-wrap text-base leading-relaxed text-slate-200" data-testid="song-words">{lyrics && lyrics !== '[Instrumental]' ? lyrics : 'No words were kept with this one.'}</p>
        </div>
      ) : tab === 'talk' && talk ? (
        <EditTalk key={song.made_at} workspaceId={workspaceId} song={song} details={talk} songs={songs} sound={sound.data} onOrdered={() => onOrdered()} />
      ) : tab === 'mix' ? (
        <MixDesk key={song.path} songs={songs} first={song.path} busy={mix.isPending} onMix={(tracks, name, format) => mix.mutate({ tracks, name, format })} />
      ) : tab === 'steps' ? (
        <SongSteps workspaceId={workspaceId} path={song.path} />
      ) : (
        <>
          {tab === 'sheets' && <SongSheets workspaceId={workspaceId} sheets={sheets.filter((sheet) => sheet.details.source === song.path)} onChanged={() => onOrdered()} />}
          {tab !== 'talk' && <ChangeSong key={tab} song={song} change={tab} marked={marked} length={length} busy={change.isPending} onMark={setMarked} onChange={(request) => change.mutate(request)} />}
        </>
      )}
    </div>
  );
}

/** The workspace's songs: write new ones, listen, change a part, mix, export. */
export default function MusicStudio({ workspaceId, onClose }: { workspaceId: string; onClose: () => void }) {
  const client = useQueryClient();
  const [chosen, setChosen] = useState<string | null>(null); // a path, '' for a new song, or TALK
  const list = useQuery({
    queryKey: ['studio', 'songs', workspaceId],
    queryFn: () => api.workspaceSongs(workspaceId),
    refetchInterval: (query) => (query.state.data?.making.some((order) => order.status !== 'error') ? 4000 : false),
  });
  const refresh = () => client.invalidateQueries({ queryKey: ['studio', 'songs', workspaceId] });
  const forget = useMutation({
    mutationFn: (id: string) => api.forgetWorkspaceSong(workspaceId, id),
    onSuccess: refresh,
    onError: (error) => toast.error(errorText(error, 'It could not be taken back')),
  });
  const songs = list.data?.songs ?? [];
  const making = list.data?.making ?? [];
  const song = songs.find((one) => one.path === chosen);
  const detail = chosen === '' || chosen === TALK || song;

  return (
    <Modal isOpen onClose={onClose} title="Music studio" fullScreen>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain" data-testid="music-studio">
      <div className="mx-auto grid w-full max-w-6xl gap-6 p-4 pb-[calc(1.5rem+env(safe-area-inset-bottom))] sm:p-6 lg:grid-cols-[20rem_1fr]">
        <div className={`space-y-2 ${detail ? 'hidden lg:block' : ''}`}>
          <button type="button" onClick={() => setChosen('')} className={main}><Plus size={18} /> New song</button>
          <button type="button" onClick={() => setChosen(TALK)} className="glass-button flex min-h-12 w-full items-center justify-center gap-2 px-4 font-semibold"><Mic size={18} /> New podcast</button>
          {making.map((order) => (
            <div key={order.id} className="flex min-h-14 items-center gap-3 rounded-2xl border border-white/10 p-3" data-testid="song-order">
              {order.status === 'error' ? <X size={18} className="shrink-0 text-rose-300" /> : <Loader2 size={18} className="shrink-0 animate-spin text-indigo-300" />}
              <div className="min-w-0 flex-1">
                <p className="break-words text-slate-200">{songName(order.path)}</p>
                <p className={`text-sm ${order.status === 'error' ? 'text-rose-300' : 'text-slate-400'}`} role="status">{orderLine(order)}</p>
              </div>
              {(order.status === 'error' || order.status === 'queued') && (
                <button type="button" onClick={() => forget.mutate(order.id)} aria-label={`Take ${songName(order.path)} off the list`} className="grid h-11 w-11 shrink-0 place-items-center text-slate-400 hover:text-white"><X size={18} /></button>
              )}
            </div>
          ))}
          {songs.map((one) => (
            <button key={one.path} type="button" onClick={() => setChosen(one.path)} aria-current={one.path === chosen} className={`flex min-h-14 w-full items-center gap-3 rounded-2xl border p-3 text-left ${one.path === chosen ? 'border-indigo-400/60 bg-indigo-500/20' : 'border-white/10 hover:bg-white/5'}`}>
              <Music size={18} className="shrink-0 text-indigo-300" />
              <span className="min-w-0"><span className="block break-words text-slate-200">{songName(one.path)}</span><span className="block text-sm text-slate-400">{songLine(one)}</span></span>
            </button>
          ))}
          {list.isError && <p role="alert" className="text-sm text-rose-300">{errorText(list.error, 'The songs could not be loaded')}</p>}
          {list.isSuccess && !songs.length && !making.length && <p className="p-3 text-sm text-slate-400">No songs yet. Write the first one, or put a sound file into this workspace.</p>}
        </div>
        <div className={detail ? '' : 'hidden lg:block'}>
          {detail && <button type="button" onClick={() => setChosen(null)} className="mb-2 flex min-h-11 items-center gap-2 text-sm text-slate-300 lg:hidden"><ArrowLeft size={18} /> All songs</button>}
          {chosen === '' ? <NewSong workspaceId={workspaceId} onOrdered={() => { setChosen(null); void refresh(); }} />
            : chosen === TALK ? <NewTalk workspaceId={workspaceId} songs={songs} onOrdered={() => { setChosen(null); void refresh(); }} />
            : song ? <OneSong key={song.path} workspaceId={workspaceId} song={song} songs={songs} sheets={list.data?.sheets ?? []} onOrdered={(path) => { void refresh().then(() => path && setChosen(path)); }} />
              : <p className="hidden p-6 text-slate-400 lg:block">Choose a song to listen to it and to change it.</p>}
        </div>
      </div>
      </div>
    </Modal>
  );
}
