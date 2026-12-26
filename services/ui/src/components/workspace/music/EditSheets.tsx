import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Loader2, Minus, Pause, Play, Plus, Save, Trash2, Undo2 } from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../../ui/Modal';
import NumberField from '../../ui/NumberField';
import { confirmDialog } from '../../ui/confirmDialog';
import { errorText } from '../../../lib/errorText';
import { songName, type SongSheet } from '../../../lib/songs';
import { addNote, changeNote, chordsOf, noteLength, notesOfBar, pitchName, playBar, sheetChanges, type NoteChange, type Score, type ScoreNote } from '../../../lib/sheets';
import { api } from '../../../services/api';

const box = 'glass-input min-h-11 w-full min-w-0 px-3 py-2 text-base';
const small = 'glass-button grid min-h-11 min-w-11 place-items-center px-2 text-sm disabled:opacity-40';

function Step({ label, value, onLess, onMore, less, more }: { label: string; value: string; onLess: () => void; onMore: () => void; less: string; more: string }) {
  return (
    <div className="flex items-center gap-1" role="group" aria-label={label}>
      <button type="button" onClick={onLess} aria-label={less} className={small}><Minus size={16} /></button>
      <span className="min-w-20 text-center text-sm text-slate-200">{value}</span>
      <button type="button" onClick={onMore} aria-label={more} className={small}><Plus size={16} /></button>
    </div>
  );
}

function BarNotes({ score, notes, bar, onNotes }: { score: Score; notes: ScoreNote[]; bar: number; onNotes: (notes: ScoreNote[]) => void }) {
  const change = (at: number, what: NoteChange) => {
    const next = changeNote(notes, at, what, score.starts[score.starts.length - 1]);
    if (next) onNotes(next);
    else toast.error('There is no room for that: another note is next to it.');
  };
  const more = () => {
    const next = addNote(score, notes, bar);
    if (next) onNotes(next);
    else toast.error('This bar is full. Make a note shorter first.');
  };
  const here = notesOfBar(score, notes, bar);
  return (
    <div className="space-y-2">
      {here.map(({ note, at }, place) => (
        <div key={at} className="space-y-2 rounded-xl border border-white/10 p-2" data-testid="sheet-note">
          <div className="flex items-end gap-2">
            <label className="block min-w-0 flex-1 text-sm text-slate-300">
              Note {place + 1}, words
              <input value={note.text ?? ''} maxLength={60} placeholder="held from the note before" onChange={(event) => onNotes(notes.map((one, index) => (index === at ? { ...one, text: event.target.value } : one)))} className={`${box} mt-1`} />
            </label>
            <button type="button" onClick={() => onNotes(notes.filter((_, index) => index !== at))} aria-label={`Delete note ${place + 1}`} className={small}><Trash2 size={16} /></button>
          </div>
          <div className="flex flex-wrap gap-2">
            <Step label={`Height of note ${place + 1}`} value={pitchName(score, note.pitch)} less="Lower" more="Higher" onLess={() => change(at, 'lower')} onMore={() => change(at, 'higher')} />
            <Step label={`Length of note ${place + 1}`} value={noteLength(note.stop - note.start)} less="Shorter" more="Longer" onLess={() => change(at, 'shorter')} onMore={() => change(at, 'longer')} />
            <Step label={`Place of note ${place + 1}`} value={`beat ${(note.start - score.starts[bar]) / 4 + 1}`} less="Earlier" more="Later" onLess={() => change(at, 'earlier')} onMore={() => change(at, 'later')} />
          </div>
        </div>
      ))}
      {!here.length && <p className="text-sm text-slate-400">Nobody sings in this bar.</p>}
      <button type="button" onClick={more} className="glass-button flex min-h-11 items-center gap-2 px-4 text-sm"><Plus size={16} aria-hidden /> Add a note</button>
    </div>
  );
}

function Editor({ workspaceId, sheet, score, onDone }: { workspaceId: string; sheet: SongSheet; score: Score; onDone: () => void }) {
  const [title, setTitle] = useState(score.title);
  const [bpm, setBpm] = useState<number | null>(score.bpm);
  const [transpose, setTranspose] = useState(0);
  const [chords, setChords] = useState<Record<number, string>>({});
  const [sections, setSections] = useState<Record<number, string>>({});
  const [notes, setNotes] = useState(score.notes);
  const [open, setOpen] = useState<number | null>(null);
  const [playing, setPlaying] = useState<number | null>(null);
  const stopRef = useRef<(() => void) | null>(null);
  useEffect(() => () => stopRef.current?.(), []);
  const changes = sheetChanges(score, { title, bpm, transpose, chords, sections, notes });
  const touched = Object.keys(changes).length > 0;
  const save = useMutation({
    mutationFn: (undo: boolean) => api.changeWorkspaceSheets(workspaceId, sheet.path, undo ? { undo: true } : changes),
    onSuccess: (_done, undo) => {
      toast.success(undo ? 'Everything is back to how it was heard.' : 'The sheet music is written anew.');
      onDone();
    },
    onError: (error) => toast.error(errorText(error, 'The sheet music could not be changed')),
  });
  const chordsIn = (bar: number) => chords[bar] ?? chordsOf(score, bar);
  /** An empty bar goes on with the last chord before it. */
  const sounding = (bar: number): string => {
    for (let at = bar; at >= 0; at -= 1) if (chordsIn(at).trim()) return at === bar ? chordsIn(at) : chordsIn(at).trim().split(/\s+/).at(-1) ?? '';
    return '';
  };
  const listen = (bar: number) => {
    stopRef.current?.();
    if (playing === bar) return;
    stopRef.current = playBar(score, notes, bar, sounding(bar), bpm || score.bpm, () => {
      stopRef.current = null;
      setPlaying((now) => (now === bar ? null : now));
    });
    setPlaying(bar);
  };
  const undo = async () => {
    if (await confirmDialog({ title: 'Back to how it was heard?', body: 'All changes made by hand to this sheet music are taken back.', confirmLabel: 'Take them back', danger: true })) save.mutate(true);
  };
  return (
    <div className="space-y-4" data-testid="edit-sheets">
      <label className="block text-sm text-slate-300">Title<input value={title} maxLength={120} onChange={(event) => setTitle(event.target.value)} className={`${box} mt-1`} /></label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm text-slate-300">Beats a minute<NumberField value={bpm} onValue={setBpm} inputMode="numeric" className={`${box} mt-1`} /></label>
        <div className="text-sm text-slate-300">
          Key {score.key}, all higher or lower
          <div className="mt-1"><Step label="All higher or lower" value={transpose ? `${transpose > 0 ? '+' : ''}${transpose} half ${Math.abs(transpose) === 1 ? 'step' : 'steps'}` : 'as it is'} less="All lower" more="All higher" onLess={() => setTranspose((now) => Math.max(-12, now - 1))} onMore={() => setTranspose((now) => Math.min(12, now + 1))} /></div>
        </div>
      </div>
      <p className="text-sm text-slate-400">Several chords in a bar are written like: Am G. An empty bar goes on with the chord before it.</p>
      <ol className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {score.starts.slice(0, -1).map((_, bar) => {
          const words = notesOfBar(score, notes, bar).map(({ note }) => note.text).filter(Boolean).join(' ');
          const part = sections[bar] ?? score.sections[bar] ?? '';
          return (
            <li key={bar} className={`space-y-2 rounded-2xl border p-3 ${open === bar ? 'border-indigo-400/60 bg-indigo-500/10 sm:col-span-2 xl:col-span-3' : 'border-white/10'}`} data-testid="sheet-bar">
              <p className="break-words text-sm text-slate-400">Bar {bar + 1}{part ? ` | ${part}` : ''}</p>
              <div className="flex items-end gap-2">
                <label className="block min-w-0 flex-1 text-sm text-slate-300">Chords<input value={chordsIn(bar)} maxLength={60} autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(event) => setChords((all) => ({ ...all, [bar]: event.target.value }))} className={`${box} mt-1`} /></label>
                <button type="button" onClick={() => listen(bar)} aria-label={playing === bar ? `Stop bar ${bar + 1}` : `Play bar ${bar + 1}`} className={small}>{playing === bar ? <Pause size={16} /> : <Play size={16} />}</button>
                <button type="button" onClick={() => setOpen(open === bar ? null : bar)} aria-expanded={open === bar} aria-label={`Notes of bar ${bar + 1}`} className={small}>{open === bar ? 'Close' : 'Notes'}</button>
              </div>
              <p className="break-words text-sm text-slate-300">{words || 'No words'}</p>
              {open === bar && (
                <>
                  <label className="block text-sm text-slate-300">Part that begins here<input value={part} maxLength={60} placeholder="Verse, Chorus, Bridge" onChange={(event) => setSections((all) => ({ ...all, [bar]: event.target.value }))} className={`${box} mt-1`} /></label>
                  <BarNotes score={score} notes={notes} bar={bar} onNotes={setNotes} />
                </>
              )}
            </li>
          );
        })}
      </ol>
      {sheet.details.edited && <button type="button" disabled={save.isPending} onClick={() => void undo()} className="glass-button flex min-h-12 w-full items-center justify-center gap-2 px-4 text-sm font-semibold sm:w-auto"><Undo2 size={16} aria-hidden /> Back to how it was heard</button>}
      <div className={`flex flex-col rounded-2xl border border-white/10 bg-slate-900 p-2 sm:flex-row sm:justify-end ${touched ? 'sticky bottom-0' : ''}`}>
        <button type="button" disabled={!touched || save.isPending} onClick={() => save.mutate(false)} className="flex min-h-12 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-6 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50">
          {save.isPending ? <Loader2 size={18} className="animate-spin" /> : <Save size={18} />} Write it anew
        </button>
      </div>
    </div>
  );
}

/** Sheet music, bar by bar, to be corrected by hand. */
export default function EditSheets({ workspaceId, sheet, onClose, onChanged }: { workspaceId: string; sheet: SongSheet; onClose: () => void; onChanged: () => void }) {
  const score = useQuery({
    queryKey: ['studio', 'score', workspaceId, sheet.path, sheet.made_at],
    queryFn: () => api.workspaceScore(workspaceId, sheet.path),
    staleTime: Infinity,
    gcTime: 0,
  });
  return (
    <Modal isOpen onClose={onClose} title={`Change ${songName(sheet.path)}`} fullScreen>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="mx-auto w-full max-w-6xl p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] sm:p-6">
          {score.data ? <Editor workspaceId={workspaceId} sheet={sheet} score={score.data} onDone={() => { onChanged(); onClose(); }} />
            : score.isError ? <p role="alert" className="py-6 text-sm text-rose-300">{errorText(score.error, 'The sheet music could not be opened')}</p>
              : <p className="flex h-24 items-center gap-2 text-sm text-slate-400"><Loader2 size={18} className="animate-spin" /> Opening the notes</p>}
        </div>
      </div>
    </Modal>
  );
}
