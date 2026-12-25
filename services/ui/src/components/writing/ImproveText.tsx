import { Undo2, X, Check } from 'lucide-react';

interface MarkedChange {
  start: number;
  end: number;
  original: string;
  improved: string;
}

interface ImproveTextProps {
  original: string;
  improved: string;
  marked: MarkedChange[];
  replaceStart: number;
  replaceEnd: number;
  improveBusy: boolean;
  improveUndo: string | null;
  setImproveResult: (result: null | { original: string; improved: string; marked: MarkedChange[]; replaceStart: number; replaceEnd: number }) => void;
  setImproveUndo: (undo: string | null) => void;
  setImproveNotice: (notice: string | null) => void;
  /** Apply one marked change at the given body range. Returns true when applied. */
  onApplyChange: (bodyStart: number, bodyEnd: number, original: string, improved: string) => boolean;
  /** Apply all remaining changes at once. */
  onApplyAll: () => void;
  /** Restore the exact former body text. */
  onUndo: () => void;
  /** Reject all changes and close the pane. */
  onClose: () => void;
}

/**
 * Renders the improve result pane with inline marked changes: each changed
 * span shows the original text struck through and the improved text
 * underlined, with a per-change "take this" button. A global "Use this"
 * applies every remaining change; "Keep mine" rejects them all; "Undo"
 * restores the exact former text until the next manual change.
 */
export default function ImproveText({
  original,
  marked,
  replaceStart,
  improveBusy,
  improveUndo,
  setImproveResult,
  setImproveUndo,
  setImproveNotice,
  onApplyChange,
  onApplyAll,
  onUndo,
  onClose,
}: ImproveTextProps) {
  const takeChange = (change: MarkedChange) => {
    const bodyStart = replaceStart + change.start;
    const bodyEnd = replaceStart + change.end;
    if (!onApplyChange(bodyStart, bodyEnd, change.original, change.improved)) {
      return;
    }
    setImproveResult(null);
    setImproveNotice('Change applied to your message.');
  };

  const handleUndo = () => {
    onUndo();
    setImproveUndo(null);
    setImproveResult(null);
    setImproveNotice('Improvement undone.');
  };

  // Render the original text with inline marked changes:
  // each changed span shows ~~original~~<u>improved</u> with a take button.
  const changes = marked.slice().sort((a, b) => a.start - b.start);
  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const [i, change] of changes.entries()) {
    if (change.start > at) {
      parts.push(<span key={`t-${at}`}>{original.slice(at, change.start)}</span>);
    }
    parts.push(
      <span key={`m-${i}`} className="inline">
        <span className="line-through">{change.original}</span>{' '}
        <span className="underline text-emerald-300">{change.improved}</span>{' '}
        <button
          type="button"
          onClick={() => takeChange(change, i)}
          disabled={improveBusy}
          className="min-h-8 min-w-8 rounded border border-white/20 bg-white/5 px-1.5 text-xs font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40"
          aria-label={`Take this improvement: ${change.improved}`}
        >
          Take
        </button>
      </span>,
    );
    at = change.end;
  }
  if (at < original.length) {
    parts.push(<span key={`tail-${at}`}>{original.slice(at)}</span>);
  }

  return (
    <div className="mt-3 grid gap-2">
      <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider">Suggested improvement</p>
      <div className="relative rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white whitespace-pre-wrap break-words">
        <p className="mb-1 text-xs text-slate-400">Original with changes</p>
        {parts.length > 0 ? parts : <span>{original}</span>}
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {improveUndo ? (
          <button
            type="button"
            onClick={handleUndo}
            className="min-h-11 flex items-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-slate-300 hover:bg-white/5"
          >
            <Undo2 size={14} className="shrink-0" aria-hidden /> Undo
          </button>
        ) : (
          <button
            type="button"
            onClick={onClose}
            className="min-h-11 flex items-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-slate-300 hover:bg-white/5"
          >
            <X size={14} className="shrink-0" aria-hidden />
          </button>
        )}
        <button
          type="button"
          onClick={onApplyAll}
          disabled={improveBusy}
          className="min-h-11 flex items-center gap-1.5 rounded-xl bg-emerald-500 border border-emerald-400 px-3 text-xs font-semibold text-emerald-900 hover:bg-emerald-400 disabled:opacity-50"
        >
          <Check size={14} className="shrink-0" aria-hidden /> Use this
        </button>
        <button
          type="button"
          onClick={onClose}
          disabled={improveBusy}
          className="min-h-11 flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40"
        >
          Keep mine
        </button>
      </div>
    </div>
  );
}
