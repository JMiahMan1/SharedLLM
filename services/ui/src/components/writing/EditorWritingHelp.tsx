import { Loader2, Sparkles, SpellCheck } from 'lucide-react';
import type { EditorImprove } from '../../lib/writingHelp/useEditorImprove';
import { PHONE_QUERY, useMediaQuery } from '../../hooks/useMediaQuery';
import Modal from '../ui/Modal';
import ImproveText from './ImproveText';

/** The two switches of the writing help in the head of a document editor. */
export function WritingHelpButtons({ spelling, improve }: {
  spelling: { available: boolean; on: boolean; toggle: () => void };
  improve: EditorImprove;
}) {
  return (
    <div className="-my-1.5 ml-auto flex flex-wrap items-center justify-end gap-1">
      {spelling.available && (
        <button
          type="button" role="switch" aria-checked={spelling.on} aria-label="Spelling help" onClick={spelling.toggle}
          className={`flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-sm font-medium hover:bg-white/10 ${spelling.on ? 'text-emerald-300' : 'text-slate-400'}`}
        >
          <SpellCheck size={16} className="shrink-0" aria-hidden /> Spelling {spelling.on ? 'on' : 'off'}
        </button>
      )}
      <button
        type="button" disabled={improve.busy} onClick={improve.improve}
        // The marked words stay marked, and a phone's keyboard stays open.
        onMouseDown={(event) => event.preventDefault()}
        className="flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-slate-200 hover:bg-white/10 disabled:opacity-50"
      >
        {improve.busy ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : <Sparkles size={16} className="shrink-0" aria-hidden />}
        {improve.busy ? 'Improving...' : 'Improve my text'}
      </button>
    </div>
  );
}

/** What came of it: the offer, a fault or the way back. */
export function WritingHelpAnswer({ improve }: { improve: EditorImprove }) {
  const phone = useMediaQuery(PHONE_QUERY);
  if (!improve.error && !improve.offer && !improve.notice) return null;
  const offer = improve.offer && <ImproveText {...improve.offer} onTake={improve.take} onTakeAll={improve.takeAll} onKeep={improve.keepMine} />;
  if (phone && offer) {
    // Between the tools and the bottom bar a phone has no room left for it.
    return (
      <Modal isOpen onClose={improve.keepMine} title="Improve my text">
        {improve.error && <p className="text-sm text-rose-300" role="alert">{improve.error}</p>}
        {offer}
      </Modal>
    );
  }
  return (
    <div className="border-b border-white/10 bg-[#0c1120] px-3 pb-3">
      {improve.error && <p className="pt-2 text-sm text-rose-300" role="alert">{improve.error}</p>}
      {offer}
      {improve.notice && (
        <p className="flex flex-wrap items-center gap-x-2 text-sm text-emerald-300" role="status">
          <span className="py-2">{improve.notice}</span>
          {improve.canUndo && <button type="button" onClick={improve.undo} className="min-h-11 px-2 font-semibold underline">Undo</button>}
        </p>
      )}
    </div>
  );
}
