import { Sunrise, Sunset } from 'lucide-react';
import { formatClock, parseLocalIsoTs } from '../../lib/weather';

/**
 * The daylight arc: sunrise and sunset times either side of a semicircle,
 * with the sun at its place along it. Used on the detail tile and in the
 * sun detail sheet.
 */
export default function SunArc({
  sunriseIso,
  sunsetIso,
  nowTs,
  offsetSeconds,
  use24h,
  labelClassName = 'text-xs text-slate-300',
  ariaLabel = 'Sunrise and sunset',
}: {
  sunriseIso: string | null;
  sunsetIso: string | null;
  nowTs: number;
  offsetSeconds: number;
  use24h: boolean;
  labelClassName?: string;
  ariaLabel?: string;
}) {
  const sunrise = parseLocalIsoTs(sunriseIso, offsetSeconds);
  const sunset = parseLocalIsoTs(sunsetIso, offsetSeconds);
  if (sunrise == null && sunset == null) {
    return (
      <div
        className="flex min-h-[52px] items-center justify-center rounded-lg border border-dashed border-white/10 px-2 text-center text-[11px] leading-snug text-slate-400"
        data-testid="sun-arc"
        role="img"
        aria-label={ariaLabel}
      >
        Sunrise and sunset not reported
      </div>
    );
  }
  let progress = 0;
  let daytime = false;
  if (sunrise != null && sunset != null && sunset > sunrise) {
    daytime = nowTs >= sunrise && nowTs <= sunset;
    progress = Math.max(0, Math.min(1, (nowTs - sunrise) / (sunset - sunrise)));
  }
  const angle = Math.PI * (1 - progress);
  const sunX = 60 + 50 * Math.cos(angle);
  const sunY = 50 - 50 * Math.sin(angle);

  return (
    <div className="space-y-2" data-testid="sun-arc" role="img" aria-label={ariaLabel}>
      <svg viewBox="0 0 120 58" className="mx-auto h-14 w-full max-w-[170px]" aria-hidden="true">
        <line x1="6" y1="50" x2="114" y2="50" stroke="currentColor" strokeOpacity="0.2" strokeWidth="1.5" />
        <path
          d="M 10 50 A 50 50 0 0 1 110 50"
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.25"
          strokeWidth="2"
          strokeDasharray="3 3"
        />
        {daytime && <circle cx={sunX} cy={sunY} r="5" className="fill-amber-300" />}
      </svg>
      <div className={`flex items-center justify-between ${labelClassName}`}>
        <span className="flex items-center gap-1">
          <Sunrise size={13} className="text-amber-300" aria-hidden="true" />
          {sunrise != null ? formatClock(sunrise, offsetSeconds, use24h) : '-'}
        </span>
        <span className="flex items-center gap-1">
          <Sunset size={13} className="text-orange-300" aria-hidden="true" />
          {sunset != null ? formatClock(sunset, offsetSeconds, use24h) : '-'}
        </span>
      </div>
    </div>
  );
}
