import { useEffect, useState } from 'react';
import { Download, Loader2, RotateCcw } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import { errorText } from '../../../lib/errorText';
import { saveBlob } from '../../../lib/saveFile';
import { useBackCloses } from '../../../hooks/useBackCloses';
import Modal from '../../ui/Modal';
import { FilePreview } from './FilePreview';

interface Props {
  workspaceId: string;
  path: string;
  onClose: () => void;
}

function Inside({ workspaceId, path, onClose }: Props) {
  useBackCloses(onClose);
  const [tries, setTries] = useState(0);
  const [file, setFile] = useState<{ blob: Blob; url: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let gone = false;
    let made: string | undefined;
    api.fetchWorkspaceFileRaw(workspaceId, path).then((blob) => {
      if (gone) return;
      made = URL.createObjectURL(blob);
      setFile({ blob, url: made });
    }).catch((e: unknown) => { if (!gone) setError(errorText(e, 'The file could not be loaded.')); });
    return () => {
      gone = true;
      if (made) URL.revokeObjectURL(made);
    };
  }, [workspaceId, path, tries]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1">
        {error ? (
          <div role="alert" className="flex h-full flex-col items-center justify-center gap-4 p-6 text-center text-sm text-slate-200">
            <p className="max-w-md [overflow-wrap:anywhere]">{error}</p>
            <button type="button" onClick={() => { setError(null); setTries(tries + 1); }} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-indigo-600 px-4 font-semibold text-white hover:bg-indigo-500"><RotateCcw size={16} /> Try again</button>
          </div>
        ) : file ? (
          <FilePreview url={file.url} name={path} />
        ) : (
          <div role="status" className="flex h-full items-center justify-center text-sm text-slate-300"><Loader2 size={16} className="mr-2 animate-spin" /> Loading the file...</div>
        )}
      </div>
      <div className="flex shrink-0 justify-end border-t border-white/10 p-2">
        <button
          type="button"
          disabled={!file}
          onClick={() => { if (file) saveBlob(file.blob, path).catch((e: unknown) => toast.error(errorText(e, 'Download failed'))); }}
          className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-white/10 bg-white/5 px-4 text-sm text-slate-100 hover:bg-white/10 disabled:opacity-40"
        >
          <Download size={16} /> Download
        </button>
      </div>
    </div>
  );
}

/** A file of a workspace in a window of its own. Escape, the cross and the phone's back button close it. */
export default function FilePreviewWindow({ file, onClose }: { file: { workspaceId: string; path: string } | null; onClose: () => void }) {
  return (
    <Modal isOpen={Boolean(file)} onClose={onClose} title={file?.path.split('/').pop()} fullScreen>
      {file && <Inside key={`${file.workspaceId}:${file.path}`} workspaceId={file.workspaceId} path={file.path} onClose={onClose} />}
    </Modal>
  );
}
