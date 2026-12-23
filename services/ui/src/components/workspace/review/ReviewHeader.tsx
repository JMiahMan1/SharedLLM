import { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { CuratorDiffResponse } from '../../../types/curator';

export default function ReviewHeader({
  jobId,
  title,
  why,
  question,
  diff,
  review,
}: {
  jobId: string;
  title?: string;
  why?: string;
  question?: string;
  diff?: CuratorDiffResponse | null;
  review?: CuratorReviewItem | null;
}) {
  const resolvedTitle = review?.title ?? title ?? diff?.title ?? 'Code review';
  const resolvedWhy = review?.why ?? why ?? diff?.brief ?? 'A change is ready for you to look over before it goes in.';
  const resolvedQuestion = review?.question ?? question ?? 'Do you want this change to go in as it is?';
  const files = review?.files_changed ?? diff?.totals.files ?? 0;
  const additions = review?.additions ?? diff?.totals.additions ?? 0;
  const deletions = review?.deletions ?? diff?.totals.deletions ?? 0;
  const [showDetails, setShowDetails] = useState(false);

  return (
    <header className="px-4 py-3 sm:px-6 sm:py-4 border-b border-white/10 bg-slate-950/80 shrink-0">
      <p className="text-[11px] text-slate-500 mb-1">
        Job <span className="font-mono text-slate-400 break-all">{jobId}</span>
      </p>
      <h1 className="text-xl sm:text-3xl font-bold text-white leading-tight">{resolvedTitle}</h1>
      
      {/* Mobile: folded block with question first, details behind "More" */}
      <div className="mt-3 sm:hidden">
        <div className="rounded-xl border border-amber-500/20 bg-amber-500/[0.06] px-3 py-2">
          <p className="text-[10px] font-black uppercase tracking-widest text-amber-300/80">What you need to decide</p>
          <p className="mt-0.5 text-sm text-amber-50 leading-5">{resolvedQuestion}</p>
        </div>
        <button
          type="button"
          onClick={() => setShowDetails(!showDetails)}
          className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-slate-300 hover:text-white rounded-lg bg-white/5 border border-white/10 pointer-coarse:min-h-11"
          aria-expanded={showDetails}
          aria-controls="review-header-details"
        >
          {showDetails ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          <span>{showDetails ? 'Less' : 'More'}</span>
          <span className="text-slate-500">Why / Size</span>
        </button>
        {showDetails && (
          <div id="review-header-details" className="mt-2 space-y-2 animate-fade-up">
            <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2">
              <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Why a person is needed</p>
              <p className="mt-0.5 text-sm text-slate-200 leading-5">{resolvedWhy}</p>
            </div>
            <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2">
              <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">How big this change is</p>
              <p className="mt-0.5 text-sm text-slate-200">
                <span className="font-semibold text-white">{files}</span> {files === 1 ? 'file' : 'files'}
                <span className="mx-2 text-slate-600">·</span>
                <span className="text-emerald-300 font-semibold">+{additions}</span>
                <span className="mx-1 text-slate-600">/</span>
                <span className="text-rose-300 font-semibold">-{deletions}</span>
                <span className="ml-1 text-slate-400">lines</span>
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Desktop: three-column grid */}
      <div className="mt-3 grid gap-2 sm:gap-3 sm:grid-cols-3 hidden sm:grid">
        <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 sm:p-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Why a person is needed</p>
          <p className="mt-0.5 sm:mt-1 text-sm text-slate-200 leading-5 sm:leading-6">{resolvedWhy}</p>
        </div>
        <div className="rounded-xl border border-amber-500/20 bg-amber-500/[0.06] px-3 py-2 sm:p-3">
          <p className="text-[10px] font-black uppercase tracking-widest text-amber-300/80">What you need to decide</p>
          <p className="mt-0.5 sm:mt-1 text-sm text-amber-50 leading-5 sm:leading-6">{resolvedQuestion}</p>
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
