import { useRef, useState } from 'react';
import { ImagePlus, Loader2 } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';

interface Outcome { added: File[]; there: File[]; failed: Array<{ file: File; why: string }> }

/** "1 photo", "2 videos", or "3 files" when it was some of each. */
function counted(files: File[]) {
  const videos = files.filter((file) => file.type.startsWith('video/')).length;
  const word = videos === 0 ? 'photo' : videos === files.length ? 'video' : 'file';
  return `${files.length} ${word}${files.length === 1 ? '' : 's'}`;
}

/** Choose pictures from this device; they go to the signed-in person's own Nextcloud, never to the family. */
export default function AddPhotos() {
  const input = useRef<HTMLInputElement>(null);
  const cache = useQueryClient();
  const [now, setNow] = useState<{ at: number; of: number; part: number } | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const add = async (files: File[]) => {
    if (!files.length) return;
    const made: Outcome = { added: [], there: [], failed: [] };
    setOutcome(null);
    for (const [index, file] of files.entries()) {
      setNow({ at: index + 1, of: files.length, part: 0 });
      try {
        const { new: added } = await api.addMemoryPhoto(file, (part) => setNow({ at: index + 1, of: files.length, part }));
        (added ? made.added : made.there).push(file);
      } catch (error) {
        made.failed.push({ file, why: errorText(error, 'It could not be sent.') });
      }
    }
    setNow(null);
    setOutcome(made);
    if (made.added.length) {
      void cache.invalidateQueries({ queryKey: ['memories-photos'] });
      void cache.invalidateQueries({ queryKey: ['memories-stories'] });
    }
  };

  return (
    <>
      <input
        ref={input} type="file" accept="image/*,video/*" multiple className="hidden" data-testid="add-photos-input"
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          event.target.value = '';
          void add(files);
        }}
      />
      <button
        type="button" disabled={Boolean(now)} onClick={() => input.current?.click()} data-testid="add-photos"
        className="flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15 disabled:opacity-70"
      >
        {now ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : <ImagePlus size={16} className="shrink-0" aria-hidden />}
        {now ? `${now.at} of ${now.of}, ${Math.round(now.part * 100)} %` : 'Add photos or videos'}
      </button>
      {outcome && (
        <div role="status" className="w-full rounded-xl border border-white/10 bg-slate-950/40 p-3 text-sm text-slate-200" data-testid="add-photos-outcome">
          {outcome.added.length > 0 && <p>{counted(outcome.added)} added to your own Nextcloud. Open one to share it with the family.</p>}
          {outcome.there.length > 0 && <p>{counted(outcome.there)} {outcome.there.length === 1 ? 'was' : 'were'} there already.</p>}
          {outcome.failed.length > 0 && (
            <div className="text-rose-200">
              <p>{counted(outcome.failed.map((one) => one.file))} not added. {outcome.failed[0].why}</p>
              <button type="button" onClick={() => void add(outcome.failed.map((one) => one.file))} className="mt-2 min-h-11 rounded-xl bg-white/10 px-4 font-semibold text-white">Try again</button>
            </div>
          )}
        </div>
      )}
    </>
  );
}
