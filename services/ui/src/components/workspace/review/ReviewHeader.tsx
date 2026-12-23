import type { CuratorReview, CuratorDiffResponse } from '../../../types/curator';

export default function ReviewHeader({
  jobId,
  review,
  diff,
}: {
  jobId: string;
  review: CuratorReview | null;
  diff: CuratorDiffResponse | null;
}) {
  const title = review?.title || diff?.title || 'Code review';
  const why = review?.why || diff?.brief || 'A change is ready for you to look over before it goes in.';
  const question = review?.question || 'Do you want this change to go in as it is?';
  const files = review?.files_changed ?? diff?.totals.files ?? 0;
  const additions = review?.additions ?? diff?.totals.additions ?? 0;
  const deletions = review?.deletions ?? diff?.totals.deletions ?? 0;

  return (
    <header className="px-4 py-3 sm:px-6 sm:py-4 border-b border-white/10 bg-slate-950/80 shrink-0">
      <p className="text-[11px] text-slate-500 mb-1">
        Job <span className="font-mono text-slate-400 break-all">{jobId}</span>
      </p>
      <h1 className="text-xl sm:text-3xl font-bold text-white leading-tight">{title}</h1>
      <div className="mt-3 grid gap-2 sm:gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 sm:p-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Why a person is needed</p>
          <p className="mt-0.5 sm:mt-1 text-sm text-slate-200 leading-5 sm:leading-6">{why}</p>
        </div>
        <div className="rounded-xl border border-amber-500/20 bg-amber-500/[0.06] px-3 py-2 sm:p-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-amber-300/80">What you need to decide</p>
          <p className="mt-0.5 sm:mt-1 text-sm text-amber-50 leading-5 sm:leading-6">{question}</p>
        </div>
        <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 sm:p-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">How big this change is</p>
          <p className="mt-0.5 sm:mt-1 text-sm text-slate-200">
            <span className="font-semibold text-white">{files}</span> {files === 1 ? 'file' : 'files'}
            <span className="mx-2 text-slate-600">·</span>
            <span className="text-emerald-300 font-semibold">+{additions}</span>
            <span className="mx-1 text-slate-600">/</span>
            <span className="text-rose-300 font-semibold">-{deletions}</span>
            <span className="ml-1 text-slate-400">lines</span>
          </p>
        </div>
      </div>
    </header>
  );
}
