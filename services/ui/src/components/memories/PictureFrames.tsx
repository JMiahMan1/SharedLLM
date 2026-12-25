import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Image as Picture, Loader2, Plus } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { PictureFrame } from '../../types/api';

const FIELD = 'mt-1 min-h-11 w-full min-w-0 rounded-xl border border-white/10 bg-slate-950/60 px-3 text-base text-white';
const QUIET = 'min-h-11 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15 disabled:opacity-50';
const MAIN = 'flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-50';

function OneFrame({ frame, parent, onChanged }: { frame: PictureFrame; parent: boolean; onChanged: () => void }) {
  const [doing, setDoing] = useState<'rename' | 'forget' | null>(null);
  const [name, setName] = useState(frame.name);
  const [busy, setBusy] = useState(false);
  const run = async (what: () => Promise<unknown>, sorry: string) => {
    setBusy(true);
    try {
      await what();
      setDoing(null);
      onChanged();
    } catch (error) {
      toast.error(errorText(error, sorry));
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="rounded-xl border border-white/10 bg-slate-950/40 p-3" data-testid="picture-frame">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Picture size={20} className="shrink-0 text-rose-300" aria-hidden />
        <div className="min-w-0 flex-1 basis-40">
          <p className="break-words text-sm font-semibold text-white">{frame.name}</p>
          <p className="break-words text-xs text-slate-400">{frame.last_result || 'Ready for photos'}</p>
        </div>
        {parent && !doing && (
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => { setName(frame.name); setDoing('rename'); }} className={QUIET} aria-label={`Rename ${frame.name}`}>Rename</button>
            <button type="button" onClick={() => setDoing('forget')} className={QUIET} aria-label={`Remove ${frame.name}`}>Remove</button>
          </div>
        )}
      </div>
      {doing === 'rename' && (
        <form className="mt-3 space-y-3" onSubmit={(event) => { event.preventDefault(); void run(() => api.renameFrame(frame.id, name.trim()), 'The name could not be changed'); }}>
          <label className="block text-sm text-slate-200">New name<input value={name} maxLength={80} onChange={(event) => setName(event.target.value)} className={FIELD} /></label>
          <div className="flex flex-wrap gap-2">
            <button type="submit" disabled={busy || !name.trim()} className={MAIN}>Save</button>
            <button type="button" onClick={() => setDoing(null)} className={QUIET}>Cancel</button>
          </div>
        </form>
      )}
      {doing === 'forget' && (
        <div className="mt-3 space-y-3 text-sm text-slate-200">
          <p>Remove {frame.name}? Photos already on it stay there. To send more later, it needs a new code.</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => void run(() => api.forgetFrame(frame.id), 'The frame could not be removed')} className={MAIN}>Remove it</button>
            <button type="button" onClick={() => setDoing(null)} className={QUIET}>Keep it</button>
          </div>
        </div>
      )}
    </li>
  );
}

/** The household's Frameo frames. Everyone may send photos to them; parents add and remove them. */
export default function PictureFrames() {
  const { user } = useAuth();
  const parent = Boolean(user?.is_admin || user?.family_role === 'father' || user?.family_role === 'mother');
  const cache = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [sorry, setSorry] = useState('');
  const frames = useQuery({ queryKey: ['picture-frames'], queryFn: () => api.getFrames(), staleTime: 60_000, retry: false });
  const again = () => void cache.invalidateQueries({ queryKey: ['picture-frames'] });

  if (frames.isPending || (!parent && !frames.data?.length)) return null;

  const pair = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setSorry('');
    try {
      const made = await api.pairFrame(name.trim(), code);
      toast.success(`${made.name} is ready for photos`);
      setAdding(false);
      setName('');
      again();
    } catch (error) {
      setSorry(errorText(error, 'The frame could not be added'));
    } finally {
      setCode(''); // a code is good for one try
      setBusy(false);
    }
  };

  return (
    <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="picture-frames-heading" data-testid="picture-frames">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-48">
          <h2 id="picture-frames-heading" className="text-base font-semibold text-white">Picture frames</h2>
          <p className="text-xs text-slate-400">Open a photo, tap More, and send it to a Frameo frame.</p>
        </div>
        {parent && !adding && !frames.isError && (
          <button type="button" onClick={() => setAdding(true)} className={`${QUIET} flex items-center gap-2`}><Plus size={16} className="shrink-0" aria-hidden /> Add a frame</button>
        )}
      </div>
      {frames.isError && (
        <div className="mt-3 text-sm text-slate-300" role="alert">
          <p>The picture frames cannot be reached right now.</p>
          <button type="button" onClick={() => void frames.refetch()} className={`${QUIET} mt-2`}>Try again</button>
        </div>
      )}
      {adding && (
        <form onSubmit={(event) => void pair(event)} className="mt-3 space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-3">
          <p className="text-sm text-slate-200">On the frame, open the menu and choose to add a friend. It shows a code that is good for a short time.</p>
          <label className="block text-sm text-slate-200">Code on the frame
            <input value={code} onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 8))} inputMode="numeric" autoComplete="off" className={`${FIELD} text-lg tracking-widest`} />
          </label>
          <label className="block text-sm text-slate-200">What to call it
            <input value={name} maxLength={80} onChange={(event) => setName(event.target.value)} placeholder="Living room" className={FIELD} />
          </label>
          {sorry && <p role="alert" className="text-sm text-rose-200">{sorry}</p>}
          <div className="flex flex-wrap gap-2">
            <button type="submit" disabled={busy || code.length !== 8 || !name.trim()} className={MAIN}>
              {busy && <Loader2 size={16} className="animate-spin" aria-hidden />}{busy ? 'Waiting for the frame' : 'Add'}
            </button>
            <button type="button" disabled={busy} onClick={() => { setAdding(false); setSorry(''); }} className={QUIET}>Cancel</button>
          </div>
        </form>
      )}
      {Boolean(frames.data?.length) && (
        <ul className="mt-3 space-y-2">{frames.data?.map((frame) => <OneFrame key={frame.id} frame={frame} parent={parent} onChanged={again} />)}</ul>
      )}
    </section>
  );
}
