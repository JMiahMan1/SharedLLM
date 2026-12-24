import { useState } from 'react';
import { MessageSquarePlus, Sparkles, X } from 'lucide-react';

export default function ReviewCommentBox({
  lineText,
  initialBody,
  initialSuggestion,
  onSave,
  onCancel,
}: {
  lineText: string;
  initialBody?: string;
  initialSuggestion?: string;
  onSave: (body: string, suggestion?: string) => void;
  onCancel: () => void;
}) {
  const [body, setBody] = useState(initialBody ?? '');
  const [suggestion, setSuggestion] = useState<string | null>(
    initialSuggestion !== undefined ? initialSuggestion : null,
  );

  const canSave = body.trim().length > 0 || (suggestion !== null && suggestion.trim().length > 0);

  return (
    <div className="mx-2 my-2 rounded-xl border border-indigo-500/30 bg-slate-900/95 p-3 shadow-lg" role="group" aria-label="Add comment">
      <div className="flex items-center justify-between gap-2 mb-2">
        <p className="text-xs font-semibold text-slate-200 flex items-center gap-2">
          <MessageSquarePlus size={14} className="text-indigo-300" />
          Comment on this line
        </p>
        <button
          type="button"
          onClick={onCancel}
          className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/10 pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center"
          aria-label="Close comment box"
        >
          <X size={14} />
        </button>
      </div>
      <label className="block">
        <span className="text-[11px] text-slate-400">Your comment</span>
        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={3}
          className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/60"
          placeholder="Say what needs to change, or why."
          aria-label="Comment"
          autoFocus
        />
      </label>

      {suggestion !== null ? (
        <label className="block mt-3">
          <span className="text-[11px] text-slate-400">Suggested replacement for this line</span>
          <textarea
            value={suggestion}
            onChange={(e) => setSuggestion(e.target.value)}
            rows={3}
            className="mt-1 w-full rounded-lg border border-emerald-500/20 bg-emerald-950/20 px-3 py-2 text-sm font-mono text-emerald-50 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/50"
            aria-label="Suggested change"
          />
        </label>
      ) : (
        <button
          type="button"
          onClick={() => setSuggestion(lineText)}
          className="mt-3 inline-flex items-center gap-2 text-xs text-indigo-200 hover:text-white px-2 py-1.5 rounded-lg hover:bg-white/5 pointer-coarse:min-h-11"
        >
          <Sparkles size={13} /> Suggest a change
        </button>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2 justify-end">
        <button
          type="button"
          onClick={onCancel}
          className="px-3 py-2 text-sm rounded-lg border border-white/10 text-slate-300 hover:bg-white/5 pointer-coarse:min-h-11"
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={() => onSave(body.trim(), suggestion ?? undefined)}
          disabled={!canSave}
          className="px-3 py-2 text-sm rounded-lg bg-indigo-600/30 border border-indigo-500/40 text-indigo-100 font-semibold hover:bg-indigo-600/40 disabled:opacity-50 pointer-coarse:min-h-11"
        >
          Save comment
        </button>
      </div>
    </div>
  );
}
