import { useQuery } from '@tanstack/react-query';
import { Download, Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../../lib/errorText';
import { saveBlob } from '../../../lib/saveFile';
import { songName } from '../../../lib/songs';
import { api } from '../../../services/api';

/** How a sound was made, from the first song on: settings, words, and the order that makes it again. */
export default function SongSteps({ workspaceId, path }: { workspaceId: string; path: string }) {
  const steps = useQuery({
    queryKey: ['studio', 'song-steps', workspaceId, path],
    queryFn: () => api.workspaceSongSteps(workspaceId, path),
  });
  if (steps.isError) return <p role="alert" className="text-sm text-rose-300">{errorText(steps.error, 'The steps could not be loaded')}</p>;
  if (!steps.data) return <p className="flex h-24 items-center gap-2 text-sm text-slate-400"><Loader2 size={18} className="animate-spin" /> Looking up the steps</p>;
  const save = () => {
    saveBlob(new Blob([steps.data], { type: 'text/plain' }), `${songName(path)} - how it was made.txt`)
      .catch((error) => toast.error(errorText(error, 'The steps could not be saved')));
  };
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-400">Every step with its settings and words, and the order that makes it again.</p>
      <pre className="whitespace-pre-wrap break-words rounded-2xl border border-white/10 bg-white/5 p-4 font-sans text-sm leading-relaxed text-slate-200 [overflow-wrap:anywhere]" data-testid="song-steps">{steps.data}</pre>
      <button type="button" onClick={save} className="glass-button flex min-h-11 items-center justify-center gap-2 px-4 text-sm font-semibold"><Download size={16} aria-hidden /> Save as a file</button>
    </div>
  );
}
