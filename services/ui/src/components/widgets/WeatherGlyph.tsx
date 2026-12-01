import { createElement } from 'react';
import { ICON_TONE, weatherIcon, type WeatherIcon, type MoonPhase } from '../../lib/weather';

/** Original SVG moon glyph whose lit crescent/disc reflects the phase illumination. */
export function MoonPhaseGlyph({
  size = 16,
  moonPhase,
  label,
  className = 'text-indigo-200',
}: {
  size?: number;
  moonPhase?: MoonPhase;
  label?: string;
  className?: string;
}) {
  const illum = moonPhase?.illumination ?? 50;
  const phase = (moonPhase?.phase ?? '').toLowerCase();
  const waxing = phase.includes('waxing') || phase.includes('first');
  const full = illum >= 92 || phase === 'full moon';
  const newMoon = illum <= 8 || phase === 'new moon';
  const aria = label ? { 'aria-label': label, role: 'img' as const } : { 'aria-hidden': true as const };

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      className={`shrink-0 ${className}`}
      data-testid="moon-phase-glyph"
      {...(moonPhase ? { 'data-moon-phase': moonPhase.phase, 'data-moon-illumination': String(moonPhase.illumination) } : {})}
      {...aria}
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.75" opacity={newMoon ? 0.55 : 0.9} />
      {full && <circle cx="12" cy="12" r="7.5" fill="currentColor" opacity="0.85" />}
      {!full && !newMoon && (
        <path
          d={waxing ? 'M12 3a9 9 0 0 1 0 18 6 9 0 0 0 0-18Z' : 'M12 3a9 9 0 0 0 0 18 6 9 0 0 1 0-18Z'}
          fill="currentColor"
          opacity="0.85"
        />
      )}
    </svg>
  );
}

/** The icon for a forecast condition, tinted by kind; a clear night is a moon with phase. */
export function WeatherGlyph({
  icon, isDay = true, size = 16, label, moonPhase,
}: { icon: WeatherIcon; isDay?: boolean; size?: number; label?: string; moonPhase?: MoonPhase }) {
  if (icon === 'clear' && !isDay) {
    return <MoonPhaseGlyph size={size} moonPhase={moonPhase} label={label} />;
  }
  if (icon === 'partly_cloudy' && !isDay) {
    const aria = label ? { 'aria-label': label, role: 'img' as const } : { 'aria-hidden': true as const };
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        className="shrink-0 text-indigo-200"
        data-testid="partly-cloudy-night-glyph"
        {...(moonPhase ? { 'data-moon-phase': moonPhase.phase, 'data-moon-illumination': String(moonPhase.illumination) } : {})}
        {...aria}
      >
        <path d="M16.5 4.5a5 5 0 0 0-4.8 6.4 5 5 0 0 1 6.2 4.8A5 5 0 0 0 16.5 4.5Z" fill="currentColor" opacity="0.8" />
        <path
          d="M7 18h9.5a3.5 3.5 0 0 0 .4-7 4.5 4.5 0 0 0-8.6-1A3.5 3.5 0 0 0 7 18Z"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  const iconElement = weatherIcon(icon, isDay, moonPhase);
  return createElement(iconElement, {
    size,
    className: `shrink-0 ${ICON_TONE[icon] ?? 'text-slate-300'}`,
    ...(label ? { 'aria-label': label, role: 'img' } : { 'aria-hidden': true }),
    ...(moonPhase ? { 'data-moon-phase': moonPhase.phase, 'data-moon-illumination': moonPhase.illumination.toString() } : {}),
  });
}
