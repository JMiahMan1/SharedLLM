import { ChevronDown, ChevronRight, FileCode2, FolderClosed } from 'lucide-react';
import type { CuratorDiffFile } from '../../../types/curator';

function isTestFile(path: string): boolean {
  return /(^|\/)(__tests__|tests?|specs?|e2e)\//.test(path) || /\.(test|spec)\.[^/]+$/.test(path);
}

function basename(path: string): string {
  const parts = path.split('/');
  return parts[parts.length - 1] || path;
}

function dirLabel(path: string): string {
  const parts = path.split('/');
  if (parts.length <= 1) return '';
  return parts.slice(0, -1).join('/');
}

function StatusMark({ status }: { status: CuratorDiffFile['status'] }) {
  if (status === 'added') return <span className="w-5 text-center text-[var(--diff-add-fg)] font-bold" aria-label="Added">+</span>;
  if (status === 'deleted') return <span className="w-5 text-center text-[var(--diff-del-fg)] font-bold" aria-label="Removed">−</span>;
  if (status === 'renamed') return <span className="w-5 text-center text-sky-300 font-bold" aria-label="Renamed">{"\u2192"}</span>;
  return <span className="w-5 text-center text-amber-300 font-bold" aria-label="Changed">~</span>;
}

function ChangeBar({ additions, deletions }: { additions: number; deletions: number }) {
  const total = Math.max(additions + deletions, 1);
  const addPct = (additions / total) * 100;
  const delPct = (deletions / total) * 100;
  return (
    <div className="mt-1 flex h-1.5 w-full overflow-hidden rounded-full bg-white/10" aria-hidden="true">
      <div className="bg-[var(--diff-add-bg)]" style={{ width: `${addPct}%` }} />
      <div className="bg-[var(--diff-del-bg)]" style={{ width: `${delPct}%` }} />
    </div>
  );
}

export default function ReviewFileList({
  files,
  selectedPath,
  viewed,
  onSelect,
  showFolded,
  onToggleFolded,
}: {
  files: CuratorDiffFile[];
  selectedPath: string;
  viewed: Set<string>;
  onSelect: (path: string) => void;
  showFolded: boolean;
  onToggleFolded: () => void;
}) {
  const mainFiles = files.filter((f) => !f.generated && !isTestFile(f.path));
  const foldedFiles = files.filter((f) => f.generated || isTestFile(f.path));
  const viewedCount = files.filter((f) => viewed.has(f.path)).length;

  const renderFile = (f: CuratorDiffFile) => {
    const active = f.path === selectedPath;
    const seen = viewed.has(f.path);
    return (
      <button
        key={f.path}
        type="button"
        onClick={() => onSelect(f.path)}
        className={`w-full text-left rounded-lg px-2.5 py-2 border transition-colors pointer-coarse:min-h-11 ${
          active
            ? 'bg-indigo-600/15 border-indigo-500/40 text-white'
            : 'bg-transparent border-transparent hover:bg-white/[0.04] text-slate-300'
        }`}
        aria-current={active ? 'true' : undefined}
        aria-label={`${basename(f.path)}${seen ? ', viewed' : ', not viewed yet'}`}
      >
        <div className="flex items-start gap-2 min-w-0">
          <StatusMark status={f.status} />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 min-w-0">
              <span className={`truncate text-sm ${active ? 'font-semibold' : ''}`}>{basename(f.path)}</span>
              {seen && !active ? <span className="shrink-0 text-[10px] text-slate-500">viewed</span> : null}
            </div>
            <p className="truncate text-[11px] text-slate-500 mt-0.5">{dirLabel(f.path) || 'project root'}</p>
            <div className="mt-1 flex items-center gap-2 text-[11px]">
              <span className="text-[var(--diff-add-fg)]">+{f.additions}</span>
              <span className="text-[var(--diff-del-fg)]">-{f.deletions}</span>
            </div>
            <ChangeBar additions={f.additions} deletions={f.deletions} />
          </div>
        </div>
      </button>
    );
  };

  return (
    <div className="flex flex-col min-h-0" data-testid="review-file-list">
      <div className="px-3 py-3 border-b border-white/10">
        <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Files in this change</p>
        <p className="text-xs text-slate-400 mt-1" aria-live="polite">
          <span className="font-semibold text-slate-200">{viewedCount}</span> of {files.length} {files.length === 1 ? 'file' : 'files'} viewed
        </p>
      </div>
      <div className="flex-1 overflow-y-auto p-2 space-y-1 min-h-0">
        {mainFiles.map(renderFile)}
        {foldedFiles.length > 0 && (
          <div className="pt-2 mt-2 border-t border-white/10">
            <button
              type="button"
              onClick={onToggleFolded}
              className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg text-sm text-slate-400 hover:text-slate-200 hover:bg-white/[0.04] pointer-coarse:min-h-11"
              aria-expanded={showFolded}
            >
              {showFolded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              <FolderClosed size={14} />
              <span>Tests and generated files ({foldedFiles.length})</span>
            </button>
            {showFolded && <div className="mt-1 space-y-1">{foldedFiles.map(renderFile)}</div>}
          </div>
        )}
        {files.length === 0 && (
          <div className="px-3 py-6 text-sm text-slate-500 text-center">
            <FileCode2 size={24} className="mx-auto mb-2 text-slate-600" />
            No files in this change.
          </div>
        )}
      </div>
    </div>
  );
}
