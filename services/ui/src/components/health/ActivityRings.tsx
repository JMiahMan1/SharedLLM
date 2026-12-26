import { ringSpec, stepZone, ZONE_STYLES } from '../../lib/healthRanges';
import type { RingSpec as ComputedRing } from '../../lib/healthRanges';
import { DEFAULT_STEP_GOAL } from '../../lib/healthMetrics';

export interface RingInput {
  id: string;
  label: string;
  actual: number;
  goal: number | null | undefined;
  unit: string;
  /** Overrides the zone-derived ring colour (e.g. for distance). */
  tone?: 'under' | 'low' | 'on' | 'high';
}

interface Props {
  rings: RingInput[];
  /** The user's own median daily steps, when there is enough history. */
  baseline?: number | null;
  defaultGoal?: number;
  /** True when there is too little history for the zone labels to mean much. */
  thin?: boolean;
  /** How many days a fair comparison needs. From the server, never assumed. */
  baselineMinDays?: number | null;
  /**
   * Ring diameter in px. The Health page uses the default; the dashboard widget
   * passes a smaller one so the same component serves both. Sizing here rather
   * than in a second ring implementation is deliberate; the two surfaces must
   * not be able to drift apart.
   */
  size?: number;
  /**
   * Render the "needs N days of history" note. Default true.
   *
   * A compact caller that already says this itself turns it off: in a small cell
   * the note is a whole extra wrapped line, which pushed the widget's freshness
   * line out of the card entirely.
   */
  showThinNote?: boolean;
  /**
   * Share the row evenly and let the rings shrink to fit, instead of wrapping.
   * The dashboard card uses this so three rings stay side by side in a narrow
   * column rather than stacking into a tall, sparse card.
   */
  fit?: boolean;
}

const SIZE = 132;
const STROKE = 10;
/** Below this the unit label and the gap crowd the ring in a narrow cell. */
const COMPACT_BELOW = 110;

function geometry(size: number) {
  const stroke = Math.max(6, Math.round(size * (STROKE / SIZE)));
  const radius = (size - stroke) / 2;
  return { stroke, radius, circumference: 2 * Math.PI * radius };
}

/** One ring. The arc is drawn in SVG so it scales with its container. */
function Ring({
  spec,
  color,
  unit,
  size,
  showUnit,
  fit,
}: {
  spec: ComputedRing;
  color: string;
  unit: string;
  size: number;
  showUnit: boolean;
  fit: boolean;
}) {
  const { stroke, radius, circumference } = geometry(size);
  const dash = (spec.percent / 100) * circumference;
  const numberSize = size >= 120 ? 'text-2xl' : 'text-lg';
  return (
    <div
      className={`relative aspect-square shrink-0 ${fit ? 'w-full [container-type:inline-size]' : ''}`}
      style={fit ? { maxWidth: size } : { width: size, height: size }}
    >
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        className={`-rotate-90 ${fit ? 'h-auto w-full' : ''}`}
        role="presentation"
        aria-hidden="true"
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          strokeWidth={stroke}
          // The track has to be visible on light themes too: white/10 vanishes
          // on a paper background, which made a barely-filled ring unreadable.
          style={{ stroke: 'var(--ht-progress-track, rgba(255,255,255,0.10))' }}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={`${dash} ${circumference - dash}`}
          className={color}
          style={{ transition: 'stroke-dasharray 400ms ease-out' }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span
          className={`${numberSize} font-bold text-white tabular-nums leading-none`}
          // In a narrow column the number shrinks with its ring, with room left for enlarged text.
          style={fit ? { fontSize: `min(1.125rem, ${Math.round(95 / spec.actual.toLocaleString().length)}cqw)` } : undefined}
        >
          {spec.actual.toLocaleString()}
        </span>
        {showUnit && (
          <span className="text-xs uppercase tracking-wider text-slate-400 mt-1">{unit}</span>
        )}
      </div>
    </div>
  );
}

/**
 * Activity rings, the Fitbit pattern.
 *
 * The visual is a bonus, not the message: the percentage and the remainder are
 * always present as text, because a ring alone is unreadable to a screen
 * reader and ambiguous at a glance. The `aria-label` on the group states the
 * same fact the rings draw, so a screen reader is not told less than a sighted
 * user is shown.
 */
export default function ActivityRings({
  rings,
  baseline = null,
  defaultGoal = DEFAULT_STEP_GOAL,
  thin = false,
  baselineMinDays = null,
  size = SIZE,
  showThinNote = true,
  fit = false,
}: Props) {
  if (!rings.length) return null;

  const specs = rings.map((r) => {
    const ring = ringSpec(r.actual, r.goal, defaultGoal);
    // Without a baseline there is nothing to compare against, so no zone label:
    // stepZone's 'on' fallback would claim "On your usual pace" at 0 steps.
    const zone = r.tone ?? (baseline && baseline > 0 ? stepZone(r.actual, baseline) : null);
    return { ring, color: ZONE_STYLES[zone ?? 'on'].ring, zone, input: r };
  });

  const compact = size < COMPACT_BELOW;

  return (
    <div
      data-testid="activity-rings"
      className={
        fit
          ? 'grid w-full items-start gap-2'
          : `flex flex-wrap items-center justify-center ${compact ? 'gap-1' : 'gap-6'}`
      }
      style={fit ? { gridTemplateColumns: `repeat(${rings.length}, minmax(0, 1fr))` } : undefined}
      role="group"
      aria-label={specs
        .map((s) => `${s.input.label}: ${s.ring.actual.toLocaleString()} of ${s.ring.goal.toLocaleString()} ${s.input.unit}`)
        .join('; ')}
    >
      {specs.map((s) => (
        <div
          key={s.input.id}
          data-testid={`ring-${s.input.id}`}
          className={`flex flex-col items-center ${compact ? 'gap-1' : 'gap-2'}`}
        >
          <Ring spec={s.ring} color={s.color} unit={s.input.unit} size={size} showUnit={!compact} fit={fit} />
          <div className="text-center">
            <p className="text-xs font-medium text-slate-300">{s.input.label}</p>
            {s.zone && (
              <p className={`text-xs font-semibold ${ZONE_STYLES[s.zone].text}`} data-testid={`ring-zone-${s.input.id}`}>
                {ZONE_STYLES[s.zone].label}
              </p>
            )}
            {!thin && (
              <p className="text-xs text-slate-500 tabular-nums">
                {s.ring.reached
                  ? 'Goal met'
                  : `${s.ring.remaining.toLocaleString()} ${s.input.unit} to go`}
              </p>
            )}
          </div>
        </div>
      ))}

      {thin && showThinNote && (
        <p
          data-testid="rings-thin"
          className={`text-xs text-slate-400 text-left ${compact ? 'basis-full text-center' : 'max-w-[10rem]'}`}
        >
          {baselineMinDays
            ? `Needs ${baselineMinDays} days of history for a fair comparison`
            : 'Not enough history yet for a fair comparison'}
        </p>
      )}
    </div>
  );
}
