import { AlertTriangle, ArrowDownToLine, FileDiff, GitBranch, GitCommit, Loader2, RefreshCw, UploadCloud } from 'lucide-react';
import type { GitLogEntry, GitStatusResponse } from '../../types/api';
import { changedFiles } from '../../lib/gitChanges';

const COLOUR = { New: 'text-emerald-300', Changed: 'text-amber-300', Deleted: 'text-red-300', Renamed: 'text-sky-300', Conflict: 'text-red-300' };
const second = 'flex min-h-11 items-center justify-center gap-2 rounded-lg border border-white/10 bg-white/5 px-2 text-sm font-medium text-slate-200 hover:bg-white/10 disabled:opacity-40';

/** What changed in the workspace since it was last committed, and what to do with it. */
export function GitPanel({ enabled, capable, status, log, busy, message, onMessage, onRefresh, onDiff, onFetch, onCommit, onPush, onOpen }: {
  enabled: boolean; capable: boolean; status: GitStatusResponse | null; log: GitLogEntry[]; busy: boolean;
  message: string; onMessage: (text: string) => void;
  onRefresh: () => void; onDiff: () => void; onFetch: () => void; onCommit: () => void; onPush: () => void; onOpen: (path: string) => void;
}) {
  if (!enabled) {
    return (
      <div className="flex-1 overflow-y-auto p-3">
        <h3 className="mb-3 text-sm font-semibold text-white">Changes</h3>
        <p className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/10 p-3 text-sm text-amber-300">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          {capable ? 'This workspace is not a Git repository.' : 'Git is not switched on for this workspace.'}
        </p>
      </div>
    );
  }
  const files = changedFiles(status?.porcelain);
  return (
    <div className="custom-scrollbar flex flex-1 flex-col gap-4 overflow-y-auto p-3" data-testid="ws-git-panel">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-white">Changes</h3>
          <p className="mt-1 flex items-start gap-1.5 text-sm text-slate-400">
            <GitBranch size={15} className="mt-0.5 shrink-0" /> <span className="min-w-0 break-words">{status?.branch || 'No branch yet'}</span>
          </p>
        </div>
        <button type="button" onClick={onRefresh} disabled={busy} aria-label="Refresh" title="Refresh" className="-mr-1 -mt-1 flex min-h-11 min-w-11 items-center justify-center rounded-lg text-slate-400 hover:text-white disabled:opacity-40">
          <RefreshCw size={16} className={busy ? 'animate-spin' : ''} />
        </button>
      </div>

      {files.length ? (
        <ul className="shrink-0 overflow-hidden rounded-xl border border-white/10" aria-label="Changed files">
          {files.map((file) => (
            <li key={file.path} className="border-b border-white/5 last:border-0">
              <button type="button" disabled={file.what === 'Deleted'} onClick={() => onOpen(file.path)} className="flex min-h-11 w-full items-center gap-3 px-3 py-2 text-left hover:bg-white/5 disabled:hover:bg-transparent">
                <span className="min-w-0 flex-1 break-words text-sm text-slate-200 [overflow-wrap:anywhere]">{file.path}</span>
                <span className={`shrink-0 text-xs font-medium ${COLOUR[file.what]}`}>{file.what}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-slate-400">{status?.porcelain ? 'Everything is committed.' : busy ? 'Looking for changes...' : 'Git did not answer. Refresh to try again.'}</p>
      )}

      {files.length > 0 && (
        <div className="space-y-2">
          <textarea
            value={message} onChange={(event) => onMessage(event.target.value)} rows={2} aria-label="Commit message" placeholder="What did you change?"
            className="w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-base text-white outline-none placeholder:text-slate-500 focus:border-indigo-500"
          />
          <button type="button" onClick={onCommit} disabled={busy || !message.trim()} className="flex min-h-11 w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-3 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-40">
            {busy ? <Loader2 size={16} className="animate-spin" /> : <GitCommit size={16} />} {files.length === 1 ? 'Commit 1 file' : `Commit ${files.length} files`}
          </button>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2">
        <button type="button" onClick={onDiff} disabled={busy} className={`${second} col-span-2`} title="Every changed line, in the editor"><FileDiff size={16} /> Show the differences</button>
        <button type="button" onClick={onFetch} disabled={busy} className={second}><ArrowDownToLine size={16} /> Fetch</button>
        <button type="button" onClick={onPush} disabled={busy} className={second}><UploadCloud size={16} /> Push</button>
      </div>

      {log.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-semibold text-white">Last commits</h3>
          <ol className="space-y-3">
            {log.map((entry) => (
              <li key={entry.commit} className="text-sm">
                <p className="break-words text-slate-200">{entry.message}</p>
                <p className="mt-0.5 text-xs text-slate-500"><span className="font-mono">{String(entry.commit || '').slice(0, 7)}</span>{entry.author ? `, ${entry.author}` : ''}</p>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}
