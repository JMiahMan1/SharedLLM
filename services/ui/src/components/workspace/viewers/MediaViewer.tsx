import { useState } from 'react';
import { NotShown } from './NotShown';

/** Sound or video, and a plain word when this device has no player for it. */
export function MediaViewer({ url, name, video }: { url: string; name: string; video: boolean }) {
  const [failed, setFailed] = useState(false);
  const title = name.split('/').pop();
  if (failed) {
    const ext = /\.([^./]+)$/.exec(name)?.[1]?.toLowerCase();
    return <NotShown>This {video ? 'video' : 'sound'} can not be played here: the file is damaged, or this device has no player for {ext ? `.${ext}` : 'its kind'}. Download it to play it in another app.</NotShown>;
  }
  return (
    <div className="flex h-full w-full items-center justify-center p-4">
      {video
        ? <video controls playsInline src={url} aria-label={title} onError={() => setFailed(true)} className="max-h-full max-w-full rounded-lg bg-black" />
        : <audio controls src={url} aria-label={title} onError={() => setFailed(true)} className="w-full max-w-2xl" />}
    </div>
  );
}
