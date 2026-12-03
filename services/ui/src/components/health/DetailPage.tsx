import type { ReactNode } from 'react';
import DetailHeader from './DetailHeader';

interface Props {
  title: string;
  /** The short range label shown beside the title, e.g. "Week". */
  rangeLabel?: string;
  /** A short line under the title when the page has no date range. */
  subtitle?: string;
  /** Test id for the page section, e.g. `steps-detail`. */
  testId: string;
  onBack?: () => void;
  /** The metric's main content: value, controls and history chart. */
  children: ReactNode;
  /** Secondary content shown beside the main column on a wide screen. */
  aside?: ReactNode;
}

/**
 * The shared frame for every metric detail page.
 *
 * On a phone it is one column. From the tablet up, the chart and controls keep
 * two thirds of the width and the timeline, lists and leaderboards move into a
 * narrower column beside them, so a desktop window is never one stretched
 * column of very wide bars. The page itself stays centred and capped at the
 * same width as the Health hub.
 */
export default function DetailPage({
  title,
  rangeLabel,
  subtitle,
  testId,
  onBack,
  children,
  aside,
}: Props) {
  return (
    <section
      className="mx-auto w-full min-w-0 max-w-6xl space-y-4 pb-12 sm:space-y-5"
      data-testid={testId}
    >
      <DetailHeader title={title} rangeLabel={rangeLabel} subtitle={subtitle} onBack={onBack} />

      <div className="grid min-w-0 gap-4 sm:gap-5 md:grid-cols-3">
        <div className="min-w-0 space-y-4 sm:space-y-5 md:col-span-2">{children}</div>
        {aside && <aside className="min-w-0 space-y-4 sm:space-y-5">{aside}</aside>}
      </div>
    </section>
  );
}