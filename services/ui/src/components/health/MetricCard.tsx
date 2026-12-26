import { useId, type ReactNode } from 'react';
import { ChevronRight, type LucideIcon } from 'lucide-react';

interface Props {
  title: string;
  icon?: LucideIcon;
  /** The one number the card is about, already formatted. */
  value?: ReactNode;
  /** Small unit after the value, e.g. "steps". */
  unit?: string;
  /** One line under the number saying what it means or what is missing. */
  caption?: ReactNode;
  /** The card's own visual, such as rings or a chart. */
  children?: ReactNode;
  /** A small row of facts under the visual. */
  footer?: ReactNode;
  /** Enter the matching detail page. Omit in edit mode. */
  onOpen?: () => void;
  /** Screen-reader name for the tap target; defaults to "Open <title>". */
  openLabel?: string;
  /** Edit-mode buttons, kept outside the tap target. */
  editControls?: ReactNode;
  /** Keep children/footer outside the tap-target button when they contain interactive controls. */
  interactiveChildren?: boolean;
  className?: string;
  testId?: string;
}

/**
 * The shared base for every dashboard metric card.
 *
 * One glass panel, a quiet title, a big tabular number and an optional visual.
 * The whole body is the tap target, which is why edit controls live in the
 * header instead: a button cannot contain another button. The body keeps a
 * 44px minimum height so a small card is still touchable on a phone.
 */
export default function MetricCard({
  title,
  icon: Icon,
  value,
  unit,
  caption,
  children,
  footer,
  onOpen,
  openLabel,
  editControls,
  interactiveChildren = false,
  className = '',
  testId,
}: Props) {
  const headingId = useId();

  const summary = (value != null || caption != null || onOpen != null) && (
    <div className="flex items-start justify-between gap-2">
      <div className="min-w-0">
        {value != null && (
          <p className="text-4xl font-bold leading-none tracking-tight tabular-nums text-white">
            {value}
            {unit && <span className="ml-1.5 text-sm font-medium text-slate-400">{unit}</span>}
          </p>
        )}
        {caption != null && (
          <p className={`text-xs leading-snug text-slate-400 ${value != null ? 'mt-1.5' : ''}`}>
            {caption}
          </p>
        )}
      </div>
      {onOpen && (
        <ChevronRight
          size={18}
          aria-hidden
          className="mt-0.5 shrink-0 text-slate-500 transition-colors group-hover:text-slate-300"
        />
      )}
    </div>
  );

  const body = (
    <div className="mt-2 flex min-w-0 flex-1 flex-col gap-3">
      {summary}
      {children}
      {footer}
    </div>
  );

  return (
    <section
      className={`glass-panel flex h-full flex-col rounded-2xl border border-white/10 p-4 sm:p-5 ${className}`}
      aria-labelledby={headingId}
      data-testid={testId}
    >
      <div className="flex items-start justify-between gap-2">
        <h3
          id={headingId}
          className="flex min-w-0 items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400"
        >
          {Icon && (
            <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md bg-white/10 text-slate-200">
              <Icon size={14} aria-hidden />
            </span>
          )}
          <span className="break-words [overflow-wrap:anywhere]">{title}</span>
        </h3>
        {editControls}
      </div>

      {onOpen && !interactiveChildren ? (
        <button
          type="button"
          onClick={onOpen}
          aria-label={openLabel ?? `Open ${title}`}
          className="group flex min-h-11 flex-1 flex-col rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white/50 pointer-coarse:min-h-11"
        >
          {body}
        </button>
      ) : onOpen && interactiveChildren ? (
        <div className="mt-2 flex min-w-0 flex-1 flex-col gap-3">
          <button
            type="button"
            onClick={onOpen}
            aria-label={openLabel ?? `Open ${title}`}
            className="group flex min-h-11 w-full flex-col rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white/50 pointer-coarse:min-h-11"
          >
            {summary}
          </button>
          {children}
          {footer}
        </div>
      ) : (
        <div className="flex min-h-11 flex-1 flex-col">{body}</div>
      )}
    </section>
  );
}
