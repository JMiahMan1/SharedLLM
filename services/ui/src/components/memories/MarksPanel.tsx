import { useState } from 'react';
import { Loader2, Send, Trash2 } from 'lucide-react';
import type { MemoryMarks } from '../../types/api';

/** "Molly", "Molly and Sam", "Molly, Sam and Kim". */
function names(list: string[]): string {
  return list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} and ${list[list.length - 1]}`;
}

/** Who loves this picture and what the family wrote under it. */
export default function MarksPanel({ marks, failed, own, busy, onRetry, onWrite, onErase, onAddFace, onRenameFace, onRemoveFace }: {
  marks?: MemoryMarks;
  failed: boolean;
  /** One's own picture: nobody else sees this. */
  own: boolean;
  busy: boolean;
  onRetry: () => void;
  /** Settles to true when it was kept, so that nobody's words are lost. */
  onWrite: (text: string) => Promise<boolean>;
  onErase: (id: number) => void;
  onAddFace: (name: string) => Promise<boolean>;
  onRenameFace: (id: number, name: string) => Promise<boolean>;
  onRemoveFace: (id: number) => void;
}) {
  const [text, setText] = useState('');
  const [person, setPerson] = useState('');
  const [editing, setEditing] = useState<number | null>(null);
  const [editName, setEditName] = useState('');
  const send = async () => {
    if (text.trim() && await onWrite(text.trim())) setText('');
  };
  const addPerson = async () => {
    const name = person.trim();
    if (name && await onAddFace(name)) setPerson('');
  };
  const saveRename = async (id: number) => {
    const name = editName.trim();
    if (name && await onRenameFace(id, name)) setEditing(null);
  };
  return (
    <div className="space-y-3" data-testid="memory-words">
      <p className="text-xs text-slate-400">{own ? 'This is your own photo. Only you see this.' : 'Everyone in the family sees this.'}</p>
      {failed && !marks && (
        <p role="alert" className="text-sm text-rose-200">
          This could not be loaded. <button type="button" onClick={onRetry} className="min-h-11 px-2 font-semibold underline">Try again</button>
        </p>
      )}
      {!marks && !failed && <Loader2 size={18} className="animate-spin text-slate-300" aria-label="Loading" />}
      {marks && marks.hearts.length > 0 && <p className="break-words text-sm text-rose-200">Loved by {names(marks.hearts)}</p>}
      {marks && marks.words.length > 0 && (
        <ul className="space-y-2">
          {marks.words.map((line) => (
            <li key={line.id} className="flex items-start gap-2 rounded-xl bg-white/5 py-2 pl-3 pr-1">
              <div className="min-w-0 flex-1 py-1">
                <p className="text-xs font-semibold text-slate-300">
                  {line.name} <span className="font-normal text-slate-400">{new Date(line.at * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}</span>
                </p>
                <p className="whitespace-pre-wrap break-words text-sm text-white">{line.text}</p>
              </div>
              {line.may_erase && (
                <button type="button" onClick={() => onErase(line.id)} disabled={busy} aria-label={`Take back: ${line.text.slice(0, 40)}`} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-slate-300 hover:bg-white/10">
                  <Trash2 size={16} aria-hidden />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="space-y-2 rounded-xl border border-white/10 bg-white/5 p-3" data-testid="memory-faces">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">People in this photo</p>
        {marks && (marks.faces?.length ?? 0) > 0 ? (
          <ul className="flex flex-wrap gap-2">
            {(marks.faces ?? []).map((face) => (
              <li key={face.id} className="flex items-center gap-1 rounded-full bg-slate-900 pl-3 pr-1 text-sm text-slate-100">
                {editing === face.id ? (
                  <form className="flex items-center gap-1" onSubmit={(event) => { event.preventDefault(); void saveRename(face.id); }}>
                    <input value={editName} onChange={(event) => setEditName(event.target.value)} maxLength={60} aria-label={`Rename ${face.name}`} className="min-h-9 w-28 rounded-full bg-slate-800 px-3 text-sm text-white" />
                    <button type="submit" disabled={busy || !editName.trim()} className="min-h-9 rounded-full bg-rose-600 px-3 text-xs font-semibold text-white disabled:opacity-40">Save</button>
                    <button type="button" onClick={() => setEditing(null)} className="min-h-9 px-2 text-xs text-slate-300">Cancel</button>
                  </form>
                ) : (
                  <>
                    <button type="button" onClick={() => { setEditing(face.id); setEditName(face.name); }} className="min-h-9 py-1 text-left hover:underline" aria-label={`Rename ${face.name}`}>{face.name}</button>
                    <button type="button" onClick={() => onRemoveFace(face.id)} disabled={busy} aria-label={`Remove ${face.name}`} className="flex h-9 w-9 items-center justify-center rounded-full text-slate-300 hover:bg-white/10"><Trash2 size={14} aria-hidden /></button>
                  </>
                )}
              </li>
            ))}
          </ul>
        ) : marks ? <p className="text-xs text-slate-400">No one has been named in this photo yet.</p> : null}
        <form className="flex items-center gap-2" onSubmit={(event) => { event.preventDefault(); void addPerson(); }}>
          <input
            value={person} onChange={(event) => setPerson(event.target.value)} maxLength={60} aria-label="Add a person" placeholder="Who is in this photo?"
            className="min-h-11 min-w-0 flex-1 rounded-xl border border-white/15 bg-slate-900 px-3 text-base text-white placeholder:text-slate-400"
          />
          <button type="submit" disabled={busy || !person.trim()} aria-label="Add person" className="min-h-11 rounded-xl bg-rose-600 px-3 text-sm font-semibold text-white disabled:opacity-40">
            {busy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : 'Add'}
          </button>
        </form>
      </div>
      <form className="flex items-end gap-2" onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <textarea
          value={text} onChange={(event) => setText(event.target.value)} maxLength={500} rows={2} aria-label="Write something about this photo"
          placeholder="Who, where, what was so funny?"
          className="min-w-0 flex-1 resize-none rounded-xl border border-white/15 bg-slate-900 px-3 py-2 text-base text-white placeholder:text-slate-400"
        />
        <button type="submit" disabled={busy || !text.trim()} aria-label="Add" className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-rose-600 text-white disabled:opacity-40">
          {busy ? <Loader2 size={18} className="animate-spin" aria-hidden /> : <Send size={18} aria-hidden />}
        </button>
      </form>
    </div>
  );
}
