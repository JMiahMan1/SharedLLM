import { useNavigate } from 'react-router-dom';
import { ArrowLeft, Share2 } from 'lucide-react';
import toast from 'react-hot-toast';

interface Props {
  title: string;
  /** The short range label shown beside the title, e.g. "Week". */
  rangeLabel?: string;
  /** A short line under the title when the page has no date range. */
  subtitle?: string;
  onBack?: () => void;
}

/**
 * The detail page header: back, metric title, optional range chip and share.
 *
 * Matches the redesign's phone detail page: "[metric] [Back]" with a share
 * action. Back defaults to the browser's previous page so the detail sheet
 * dismisses naturally.
 */
export default function DetailHeader({ title, rangeLabel, subtitle, onBack }: Props) {
  const navigate = useNavigate();
  const goBack = onBack ?? (() => navigate(-1));

  const share = () => {
    try {
      void navigator.clipboard.writeText(window.location.href);
    } catch {
      // Clipboard not available; still tell the person something happened.
    }
    toast.success('Link copied');
  };

  return (
    <header className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" data-testid="detail-header">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={goBack}
            aria-label="Back"
            data-testid="detail-back"
            className="glass-button h-9 w-9 shrink-0 px-0 pointer-coarse:h-11 pointer-coarse:w-11"
          >
            <ArrowLeft size={15} />
          </button>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl sm:text-2xl font-bold text-white break-words [overflow-wrap:anywhere]">{title}</h1>
            {rangeLabel ? (
              <p className="mt-0.5 text-xs text-slate-400 uppercase tracking-wider font-semibold">
                Date range: {rangeLabel}
              </p>
            ) : subtitle ? (
              <p className="mt-0.5 text-xs text-slate-400 uppercase tracking-wider font-semibold">
                {subtitle}
              </p>
            ) : null}
          </div>
        </div>
        <button
          type="button"
          onClick={share}
          aria-label="Share"
          data-testid="detail-share"
          className="glass-button h-9 w-9 shrink-0 px-0 pointer-coarse:h-11 pointer-coarse:w-11"
        >
          <Share2 size={15} />
        </button>
      </div>
    </header>
  );
}
