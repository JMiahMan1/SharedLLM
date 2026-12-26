import { Check } from 'lucide-react';
import type { TextChange } from '../../lib/writingHelp';

const BUTTON = 'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-4 text-sm font-semibold';

/** A better version beside the person's own words: struck out what goes, highlighted what comes. */
export default function ImproveText({ text, marked, taken, note, onTake, onTakeAll, onKeep }: {
  text: string;
  marked: TextChange[];
  taken: TextChange[];
  /** What was left as it is, and why. */
  note?: string;
  onTake: (change: TextChange) => void;
  onTakeAll: () => void;
  onKeep: () => void;
}) {
  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const change of [...marked].sort((a, b) => a.start - b.start)) {
    parts.push(text.slice(at, change.start));
    at = change.end;
    if (taken.includes(change)) {
      parts.push(<span key={change.start}>{change.improved}</span>);
      continue;
    }
    parts.push(
      <span key={change.start}>
        {change.original && <del className="text-slate-400">{change.original}</del>}
        {change.original && change.improved && ' '}
        <button
          type="button"
          onClick={() => onTake(change)}
          aria-label={change.improved ? `Take: ${change.improved}` : `Leave out: ${change.original}`}
          className="min-h-11 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-left font-medium leading-normal text-emerald-300 hover:bg-emerald-500/20"
        >
          {change.improved || 'leave out'}
        </button>
      </span>,
    );
  }
  parts.push(text.slice(at));

  return (
    <section aria-label="Suggested improvement" className="mt-3 rounded-xl border border-white/10 bg-white/5 p-3">
      <h3 className="text-sm font-semibold text-white">Suggested improvement</h3>
      <p className="mt-0.5 text-xs text-slate-400">Tap a highlighted part to take only that one.</p>
      <div className="mt-2 max-h-80 overflow-y-auto whitespace-pre-wrap break-words text-base leading-[2.75rem] text-white">{parts}</div>
      {note && <p className="mt-2 text-sm text-amber-300">{note}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" onClick={onTakeAll} className={`${BUTTON} bg-emerald-600 text-white hover:bg-emerald-500`}>
          <Check size={16} className="shrink-0" aria-hidden /> Use this
        </button>
        <button type="button" onClick={onKeep} className={`${BUTTON} border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10`}>
          {taken.length ? 'Done' : 'Keep mine'}
        </button>
      </div>
    </section>
  );
}
