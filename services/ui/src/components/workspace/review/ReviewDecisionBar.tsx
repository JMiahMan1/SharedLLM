import { useState } from 'react';
import { CheckCircle2, MessageSquare, Pencil, Send, XCircle } from 'lucide-react';
import type { CuratorComment } from '../../../types/curator';

export type ReviewDecision = 'approve' | 'change' | 'send_back' | 'disapprove';

export default function ReviewDecisionBar({
  canAct,
  busy,
  openComments,
  onApprove,
  onChangeCode,
  onSendBack,
  onDisapprove,
}: {
  canAct: boolean;
  busy: boolean;
  openComments: CuratorComment[];
  onApprove: () => void;
  onChangeCode: () => void;
  onSendBack: (message: string) => void;
  onDisapprove: (reason: string) => void;
}) {
  const [mode, setMode] = useState<'idle' | 'send_back' | 'disapprove'>('idle');
  const [message, setMessage] = useState('');
  const [reason, setReason] = useState('');
  const [confirmDisapprove, setConfirmDisapprove] = useState(false);

  if (!canAct) {
    return (
      <div className="sticky bottom-0 z-50 border-t border-white/10 bg-slate-950/95 backdrop-blur px-4 py-3 pb-clear-bottom-bar shadow-[0_-8px_24px_rgba(0,0,0,0.35)]">
        <p className="text-sm text-slate-300 text-center">You can read this review, but you cannot make a decision on it.</p>
      </div>
    );
  }

  const unresolved = openComments.filter((c) => !c.resolved);

  return (
    <div
      className="sticky bottom-0 z-50 border-t border-white/10 bg-slate-950/95 backdrop-blur px-3 sm:px-4 py-3 pb-clear-bottom-bar shadow-[0_-8px_24px_rgba(0,0,0,0.35)]"
      aria-label="Review decision"
      data-testid="review-decision-bar"
    >
      {mode === 'send_back' ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-semibold text-white">Send back to AI</p>
            <button type="button" onClick={() => setMode('idle')} className="text-sm text-slate-400 hover:text-white px-2 py-1 pointer-coarse:min-h-11">Cancel</button>
          </div>
          {unresolved.length > 0 ? (
            <div className="rounded-lg border border-white/10 bg-black/20 p-3 max-h-32 overflow-auto">
              <p className="text-[11px] font-semibold text-slate-400 mb-2">Open comments that will be sent</p>
              <ul className="space-y-1.5">
                {unresolved.map((c) => (
                  <li key={c.id} className="text-xs text-slate-300">
                    <span className="font-mono text-slate-400">{c.path}{c.line ? `:${c.line}` : ''}</span>
                    <span className="text-slate-500"> — </span>
                    <span className="break-words">{c.body || c.suggestion || '(suggested change)'}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-xs text-slate-400">No open comments yet. Add a message so the AI knows what to change.</p>
          )}
          <label className="block">
            <span className="text-[11px] text-slate-400">Message to the AI</span>
            <textarea
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              rows={3}
              className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-amber-500/50"
              placeholder="Explain what should be different."
              aria-label="Message to the AI"
              autoFocus
            />
          </label>
          <div className="flex justify-end">
            <button
              type="button"
              disabled={busy || (!message.trim() && unresolved.length === 0)}
              onClick={() => { onSendBack(message.trim()); setMode('idle'); setMessage(''); }}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-amber-500/20 border border-amber-500/40 text-amber-100 font-semibold hover:bg-amber-500/30 disabled:opacity-50 pointer-coarse:min-h-11"
            >
              <Send size={15} /> Send back to AI
            </button>
          </div>
        </div>
      ) : mode === 'disapprove' ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-semibold text-white">Disapprove this change</p>
            <button type="button" onClick={() => { setMode('idle'); setConfirmDisapprove(false); }} className="text-sm text-slate-400 hover:text-white px-2 py-1 pointer-coarse:min-h-11">Cancel</button>
          </div>
          <label className="block">
            <span className="text-[11px] text-slate-400">Reason for disapproving</span>
            <textarea
              value={reason}
              onChange={(e) => { setReason(e.target.value); setConfirmDisapprove(false); }}
              rows={3}
              className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-rose-500/50"
              placeholder="Say why this should not go in."
              aria-label="Reason for disapproving"
              autoFocus
            />
          </label>
          {confirmDisapprove ? (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 flex flex-col sm:flex-row sm:items-center gap-3 justify-between">
              <p className="text-sm text-rose-100">This will mark the change as disapproved. Are you sure?</p>
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setConfirmDisapprove(false)} className="px-3 py-2 text-sm rounded-lg border border-white/10 text-slate-200 hover:bg-white/5 pointer-coarse:min-h-11">Go back</button>
                <button
                  type="button"
                  disabled={busy || !reason.trim()}
                  onClick={() => { onDisapprove(reason.trim()); setMode('idle'); setReason(''); setConfirmDisapprove(false); }}
                  className="px-3 py-2 text-sm rounded-lg bg-rose-600/30 border border-rose-500/40 text-rose-100 font-semibold hover:bg-rose-600/40 disabled:opacity-50 pointer-coarse:min-h-11"
                >
                  Yes, disapprove
                </button>
              </div>
            </div>
          ) : (
            <div className="flex justify-end">
              <button
                type="button"
                disabled={!reason.trim()}
                onClick={() => setConfirmDisapprove(true)}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-100 font-semibold hover:bg-rose-500/25 disabled:opacity-50 pointer-coarse:min-h-11"
              >
                <XCircle size={15} /> Disapprove
              </button>
            </div>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <p className="text-[11px] text-slate-500 hidden sm:block">Choose what should happen to this change.</p>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onApprove}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold shadow-lg shadow-emerald-900/20 disabled:opacity-50 pointer-coarse:min-h-11 min-h-[44px] text-sm"
            >
              <CheckCircle2 size={16} />
              <span className="hidden sm:inline">Approve</span>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onChangeCode}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2.5 rounded-xl bg-sky-600/15 border border-sky-500/30 text-sky-100 font-semibold hover:bg-sky-600/25 disabled:opacity-50 pointer-coarse:min-h-11 min-h-[44px] text-sm"
            >
              <Pencil size={14} />
              <span className="hidden sm:inline">Change code</span>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setMode('send_back')}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-100 font-semibold hover:bg-amber-500/20 disabled:opacity-50 pointer-coarse:min-h-11 min-h-[44px] text-sm"
            >
              <MessageSquare size={14} />
              <span className="hidden sm:inline">Send back</span>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setMode('disapprove')}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-100 font-semibold hover:bg-rose-500/20 disabled:opacity-50 pointer-coarse:min-h-11 min-h-[44px] text-sm"
            >
              <XCircle size={14} />
              <span className="hidden sm:inline">Disapprove</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
