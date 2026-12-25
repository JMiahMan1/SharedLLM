import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Image as Picture, Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import { api } from '../../services/api';
import type { MemoryPhoto } from '../../types/api';

/** One button for each picture frame of the household; nothing at all when there is none. */
export default function SendToFrame({ photo, className }: { photo: MemoryPhoto; className: string }) {
  const cache = useQueryClient();
  const [sending, setSending] = useState<string[]>([]);
  const frames = useQuery({ queryKey: ['picture-frames'], queryFn: () => api.getFrames(), staleTime: 60_000, retry: false });

  // The frame may take a minute to answer: the rest of the viewer goes on, and the answer comes as a message.
  const send = async (frame: { id: string; name: string }, key: string) => {
    setSending((all) => [...all, key]);
    try {
      const { status } = await api.sendMemoryToFrame(frame.id, photo);
      toast.success(status === 'queued' ? `${frame.name} is off right now. It gets the photo when it is on again.` : `${frame.name} has the photo`);
    } catch (error) {
      toast.error(errorText(error, `The photo could not be sent to ${frame.name}`));
    } finally {
      setSending((all) => all.filter((one) => one !== key));
      void cache.invalidateQueries({ queryKey: ['picture-frames'] });
    }
  };

  return (frames.data ?? []).filter((frame) => frame.paired).map((frame) => {
    const key = `${frame.id}:${photo.source}:${photo.id}`;
    const busy = sending.includes(key);
    return (
      <button key={frame.id} type="button" disabled={busy} onClick={() => void send(frame, key)} className={className}>
        {busy ? <Loader2 size={18} className="shrink-0 animate-spin" aria-hidden /> : <Picture size={18} className="shrink-0" aria-hidden />}
        <span className="min-w-0 break-words">
          {busy ? `Sending to ${frame.name}` : `Send to ${frame.name}`}
          <span className="block text-xs font-normal text-slate-400">Shows it on the picture frame.</span>
        </span>
      </button>
    );
  });
}
