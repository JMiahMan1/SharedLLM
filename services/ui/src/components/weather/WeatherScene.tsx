import { useEffect, useId, useMemo, useState } from 'react';
import { sceneFor, type MoonPhase, type WeatherResponse, type WeatherSceneDescriptor } from '../../lib/weather';

interface WeatherSceneProps {
  forecast: WeatherResponse;
  /** Optional epoch seconds override (useful for deterministic testing). */
  now?: number;
  /** Compact mode for the dashboard widget (fewer particles, simpler clouds). */
  compact?: boolean;
  className?: string;
}

const STARS = [
  { x: 18, y: 18, r: 1.1, delay: '0s', dur: '3.4s' },
  { x: 46, y: 34, r: 0.9, delay: '0.7s', dur: '4.1s' },
  { x: 82, y: 20, r: 1.3, delay: '1.2s', dur: '3.8s' },
  { x: 118, y: 42, r: 0.8, delay: '0.3s', dur: '4.5s' },
  { x: 156, y: 16, r: 1.2, delay: '1.9s', dur: '3.2s' },
  { x: 194, y: 30, r: 1.0, delay: '0.9s', dur: '4.0s' },
  { x: 232, y: 22, r: 1.3, delay: '1.5s', dur: '3.6s' },
  { x: 268, y: 38, r: 0.9, delay: '0.2s', dur: '4.3s' },
  { x: 304, y: 18, r: 1.1, delay: '1.1s', dur: '3.7s' },
  { x: 342, y: 28, r: 1.2, delay: '0.5s', dur: '4.2s' },
  { x: 376, y: 19, r: 0.9, delay: '1.7s', dur: '3.5s' },
  { x: 64, y: 58, r: 0.8, delay: '1.4s', dur: '4.4s' },
  { x: 138, y: 64, r: 1.0, delay: '0.6s', dur: '3.9s' },
  { x: 214, y: 54, r: 0.8, delay: '2.0s', dur: '4.6s' },
  { x: 292, y: 60, r: 1.0, delay: '0.8s', dur: '3.8s' },
  { x: 358, y: 52, r: 0.8, delay: '1.3s', dur: '4.1s' },
];

const CLOUD_SLOTS = [
  { left: '-4%', top: '12%', width: 140, scale: 1.0, delay: '0s' },
  { left: '28%', top: '8%', width: 165, scale: 1.15, delay: '-7s' },
  { left: '62%', top: '16%', width: 150, scale: 0.95, delay: '-14s' },
  { left: '12%', top: '28%', width: 130, scale: 0.88, delay: '-4s' },
  { left: '48%', top: '26%', width: 155, scale: 1.05, delay: '-11s' },
  { left: '76%', top: '30%', width: 125, scale: 0.85, delay: '-17s' },
];

const PARTICLES = Array.from({ length: 28 }, (_, i) => ({
  leftPct: ((i * 37 + 11) % 96) + 2,
  delay: `${((i * 0.23) % 1.8).toFixed(2)}s`,
  durOffset: (i % 5) * 0.14,
  size: i % 3 === 0 ? 3 : 2,
}));

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = () => setReduced(mq.matches);
    onChange();
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);

  return reduced;
}

function useDocumentHidden(): boolean {
  const [hidden, setHidden] = useState(() =>
    typeof document !== 'undefined' ? document.visibilityState === 'hidden' : false,
  );

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const onVis = () => setHidden(document.visibilityState === 'hidden');
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  return hidden;
}

function MoonDisc({ cx, cy, moon, id }: { cx: number; cy: number; moon: MoonPhase; id: string }) {
  const illum = Math.max(0, Math.min(100, moon.illumination ?? 50));
  const phase = (moon.phase ?? '').toLowerCase();
  const waxing = phase.includes('waxing') || phase.includes('first');
  const full = illum >= 92 || phase === 'full moon';
  const newMoon = illum <= 8 || phase === 'new moon';
  const r = 13;
  const haloId = `${id}-moon-halo`;

  // Inner terminator x-radius scales smoothly from r (crescent) to -r (gibbous)
  const litFrac = illum / 100;
  const rx = Math.abs(1 - 2 * litFrac) * r;
  const gibbous = litFrac > 0.5;
  const sweepTerminator = waxing ? (gibbous ? 1 : 0) : (gibbous ? 0 : 1);
  const sweepOuter = waxing ? 1 : 0;
  const haloOpacity = newMoon ? 0.05 : 0.14;

  return (
    <g data-testid="scene-moon" data-moon-phase={moon.phase} data-moon-illumination={String(moon.illumination)}>
      <defs>
        <radialGradient id={haloId} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#e0e7ff" stopOpacity={String(haloOpacity)} />
          <stop offset="55%" stopColor="#c7d2fe" stopOpacity={String(Number((haloOpacity * 0.45).toFixed(3)))} />
          <stop offset="100%" stopColor="#e0e7ff" stopOpacity="0" />
        </radialGradient>
      </defs>
      <circle cx={cx} cy={cy} r={r * 2.1} fill={`url(#${haloId})`} />
      <circle cx={cx} cy={cy} r={r} fill="#1e293b" stroke="#cbd5e1" strokeOpacity="0.3" strokeWidth="1" />
      {full && <circle cx={cx} cy={cy} r={r} fill="#f1f5f9" opacity="0.95" />}
      {!full && !newMoon && (
        <path
          d={`M ${cx} ${cy - r} A ${r} ${r} 0 0 ${sweepOuter} ${cx} ${cy + r} A ${rx.toFixed(2)} ${r} 0 0 ${sweepTerminator} ${cx} ${cy - r} Z`}
          fill="#f1f5f9"
          opacity="0.95"
        />
      )}
    </g>
  );
}

function SunDisc({
  cx,
  cy,
  phase,
  cloudOpacity = 0,
  id,
}: {
  cx: number;
  cy: number;
  phase: WeatherSceneDescriptor['phase'];
  cloudOpacity?: number;
  id: string;
}) {
  const warm = phase === 'dawn' || phase === 'dusk';
  const dim = cloudOpacity > 0.65 ? 0.78 : 1;
  const bloomId = `${id}-sun-bloom`;
  const coronaId = `${id}-sun-corona`;
  const discId = `${id}-sun-disc`;

  const bloomStops = warm
    ? [
        { offset: '0%', color: '#fb923c', opacity: 0.32 * dim },
        { offset: '35%', color: '#f59e0b', opacity: 0.16 * dim },
        { offset: '68%', color: '#f59e0b', opacity: 0.05 * dim },
        { offset: '100%', color: '#f59e0b', opacity: 0 },
      ]
    : [
        { offset: '0%', color: '#fde047', opacity: 0.24 * dim },
        { offset: '35%', color: '#fef08a', opacity: 0.12 * dim },
        { offset: '68%', color: '#fef08a', opacity: 0.04 * dim },
        { offset: '100%', color: '#fef08a', opacity: 0 },
      ];

  const coronaStops = warm
    ? [
        { offset: '0%', color: '#fdba74', opacity: 0.5 * dim },
        { offset: '38%', color: '#fb923c', opacity: 0.24 * dim },
        { offset: '68%', color: '#f59e0b', opacity: 0.08 * dim },
        { offset: '100%', color: '#f59e0b', opacity: 0 },
      ]
    : [
        { offset: '0%', color: '#fef9c3', opacity: 0.42 * dim },
        { offset: '38%', color: '#fde047', opacity: 0.2 * dim },
        { offset: '68%', color: '#fde047', opacity: 0.06 * dim },
        { offset: '100%', color: '#fde047', opacity: 0 },
      ];

  const discStops = warm
    ? [
        { offset: '0%', color: '#fffef5', opacity: 1 },
        { offset: '58%', color: '#ffedd5', opacity: 0.99 },
        { offset: '88%', color: '#fb923c', opacity: 0.88 },
        { offset: '100%', color: '#f97316', opacity: 0 },
      ]
    : [
        { offset: '0%', color: '#fffef5', opacity: 1 },
        { offset: '58%', color: '#fef9c3', opacity: 0.99 },
        { offset: '88%', color: '#fde047', opacity: 0.88 },
        { offset: '100%', color: '#facc15', opacity: 0 },
      ];

  return (
    <g data-testid="scene-sun">
      <defs>
        <radialGradient id={bloomId} cx="50%" cy="50%" r="50%">
          {bloomStops.map((stop) => (
            <stop
              key={stop.offset}
              offset={stop.offset}
              stopColor={stop.color}
              stopOpacity={String(Number(stop.opacity.toFixed(3)))}
            />
          ))}
        </radialGradient>
        <radialGradient id={coronaId} cx="50%" cy="50%" r="50%">
          {coronaStops.map((stop) => (
            <stop
              key={stop.offset}
              offset={stop.offset}
              stopColor={stop.color}
              stopOpacity={String(Number(stop.opacity.toFixed(3)))}
            />
          ))}
        </radialGradient>
        <radialGradient id={discId} cx="50%" cy="50%" r="50%">
          {discStops.map((stop) => (
            <stop
              key={stop.offset}
              offset={stop.offset}
              stopColor={stop.color}
              stopOpacity={String(Number(stop.opacity.toFixed(3)))}
            />
          ))}
        </radialGradient>
      </defs>
      <circle cx={cx} cy={cy} r="64" fill={`url(#${bloomId})`} />
      <circle cx={cx} cy={cy} r="26" fill={`url(#${coronaId})`} />
      <circle cx={cx} cy={cy} r="13.5" fill={`url(#${discId})`} />
    </g>
  );
}

/**
 * Layered, animated SVG/CSS weather scene driven by the current forecast.
 * Decorative (`aria-hidden`) with a contrast scrim so foreground text stays legible.
 */
export function WeatherScene({ forecast, now, compact = false, className = '' }: WeatherSceneProps) {
  const reducedMotion = useReducedMotion();
  const tabHidden = useDocumentHidden();
  const scene = useMemo(() => sceneFor(forecast, now), [forecast, now]);
  const rawId = useId();
  const sceneId = rawId.replace(/:/g, '');

  const animate = !reducedMotion;
  const arcX = 44 + 312 * scene.celestial.position;
  const arcY = 142 - 98 * Math.sin(Math.PI * scene.celestial.position);

  const cloudLimit = compact ? Math.min(3, scene.clouds.count) : scene.clouds.count;
  const cloudDriftSec = Math.round(34 - scene.clouds.driftSpeed * 18); // 16s..34s

  const precipKind = scene.precipitation.kind;
  const maxParticles = compact ? 10 : 26;
  const particleCount = precipKind === 'none'
    ? 0
    : Math.max(compact ? 4 : 8, Math.round(maxParticles * scene.precipitation.intensity));
  const particles = PARTICLES.slice(0, particleCount);

  const warmWindows = scene.phase === 'night' || scene.phase === 'dusk' || scene.thunder.active;
  const hillBack = scene.phase === 'night' ? '#0b1324' : '#132136';
  const hillFront = scene.phase === 'night' ? '#070c18' : '#0d1829';

  return (
    <div
      aria-hidden="true"
      data-testid="weather-scene"
      data-scene-phase={scene.phase}
      data-reduced-motion={reducedMotion ? 'true' : 'false'}
      data-paused={tabHidden ? 'true' : 'false'}
      className={`pointer-events-none absolute inset-0 overflow-hidden select-none ${tabHidden ? 'ws-paused' : ''} ${className}`}
      style={{
        background: `linear-gradient(165deg, ${scene.sky.top} 0%, ${scene.sky.mid} 55%, ${scene.sky.bottom} 100%)`,
      }}
    >
      {/* Horizon glow */}
      <div
        className="absolute inset-x-0 bottom-0 h-2/3 opacity-40"
        style={{
          background: `radial-gradient(ellipse 80% 60% at ${Math.round(20 + scene.celestial.position * 60)}% 95%, ${scene.sky.horizonGlow} 0%, transparent 70%)`,
        }}
      />

      {/* Sky SVG: stars, sun/moon arc, and landscape silhouette */}
      <svg
        viewBox="0 0 400 180"
        preserveAspectRatio="xMidYMid slice"
        className="absolute inset-0 h-full w-full"
      >
        {/* Stars */}
        {scene.stars.visible && (
          <g data-scene-layer="stars" opacity={scene.stars.opacity}>
            {(compact ? STARS.slice(0, 8) : STARS).map((s, idx) => (
              <circle
                key={idx}
                cx={s.x}
                cy={s.y}
                r={s.r}
                fill="#e2e8f0"
                className={animate ? 'ws-anim' : undefined}
                style={animate ? { animation: `ws-twinkle ${s.dur} ease-in-out ${s.delay} infinite`, transformOrigin: `${s.x}px ${s.y}px` } : undefined}
              />
            ))}
          </g>
        )}

        {/* Celestial body (sun or moon along real arc) */}
        <g data-scene-layer={scene.celestial.body}>
          {scene.celestial.body === 'sun' ? (
            <SunDisc cx={arcX} cy={arcY} phase={scene.phase} cloudOpacity={scene.clouds.opacity} id={sceneId} />
          ) : (
            <MoonDisc cx={arcX} cy={arcY} moon={scene.celestial.moon} id={sceneId} />
          )}
        </g>

        {/* Lightning bolt when thunderstorm is active */}
        {scene.thunder.active && (
          <g
            data-scene-layer="thunder"
            className={animate ? 'ws-anim' : undefined}
            style={animate ? { animation: 'ws-lightning-flash 5.5s ease-in-out infinite' } : { opacity: 0.45 }}
          >
            <rect x="0" y="0" width="400" height="180" fill="#e0e7ff" opacity="0.22" />
            <path
              d="M286 24 L270 64 L283 64 L264 108 L294 58 L280 58 Z"
              fill="#f8fafc"
              opacity="0.9"
            />
          </g>
        )}

        {/* Original rolling hills & home silhouette */}
        <g data-scene-layer="landscape">
          <path
            d="M0 148 Q95 124 205 142 T400 136 L400 180 L0 180 Z"
            fill={hillBack}
            opacity="0.85"
          />
          <path
            d="M0 160 Q120 144 245 158 T400 150 L400 180 L0 180 Z"
            fill={hillFront}
          />
          {/* Small Jarvis home silhouette */}
          <g transform="translate(318, 137)">
            <rect x="18" y="3" width="3.5" height="7" fill={hillFront} />
            <polygon points="0,12 13,2 26,12" fill={hillFront} />
            <rect x="3" y="12" width="20" height="14" fill={hillFront} />
            <rect
              x="7"
              y="15"
              width="4.5"
              height="4.5"
              rx="0.5"
              fill={warmWindows ? '#fbbf24' : '#94a3b8'}
              opacity={warmWindows ? 0.85 : 0.25}
            />
            <rect
              x="14.5"
              y="15"
              width="4.5"
              height="4.5"
              rx="0.5"
              fill={warmWindows ? '#fcd34d' : '#94a3b8'}
              opacity={warmWindows ? 0.75 : 0.25}
            />
          </g>
        </g>
      </svg>

      {/* Drifting clouds */}
      {cloudLimit > 0 && (
        <div className="absolute inset-0" data-scene-layer="clouds">
          {CLOUD_SLOTS.slice(0, cloudLimit).map((slot, idx) => {
            const fill = scene.clouds.stormy
              ? '#334155'
              : scene.phase === 'night'
                ? '#1e293b'
                : scene.phase === 'dawn' || scene.phase === 'dusk'
                  ? '#94a3b8'
                  : '#e2e8f0';
            return (
              <svg
                key={idx}
                viewBox="0 0 120 52"
                className={`absolute ${animate ? 'ws-anim' : ''}`}
                style={{
                  left: slot.left,
                  top: slot.top,
                  width: compact ? `${Math.round(slot.width * 0.65)}px` : `${slot.width}px`,
                  opacity: scene.clouds.opacity,
                  ...(animate
                    ? { animation: `ws-cloud-drift ${cloudDriftSec + idx * 3}s ease-in-out ${slot.delay} infinite` }
                    : undefined),
                }}
              >
                <path
                  d="M24 42 H94 A14 14 0 0 0 96 14 A20 20 0 0 0 58 10 A16 16 0 0 0 28 18 A12 12 0 0 0 24 42 Z"
                  fill={fill}
                />
              </svg>
            );
          })}
        </div>
      )}

      {/* Fog bands */}
      {scene.fog.active && (
        <div className="absolute inset-0" data-scene-layer="fog" style={{ opacity: scene.fog.opacity }}>
          {[0, 1, 2].map((band) => (
            <div
              key={band}
              className={`absolute inset-x-0 h-10 rounded-full bg-gradient-to-r from-transparent via-slate-200/25 to-transparent blur-md ${animate ? 'ws-anim' : ''}`}
              style={{
                top: `${28 + band * 22}%`,
                ...(animate
                  ? { animation: `ws-fog-drift ${14 + band * 4}s ease-in-out ${band * -3}s infinite` }
                  : undefined),
              }}
            />
          ))}
        </div>
      )}

      {/* Precipitation particles */}
      {particleCount > 0 && (
        <div
          className="absolute inset-0"
          data-scene-layer="precipitation"
          data-precip-kind={precipKind}
        >
          {particles.map((p, idx) => {
            const hideOnSmall = idx >= Math.ceil(particleCount / 2);
            const visibilityClass = hideOnSmall ? 'hidden sm:block' : '';
            if (precipKind === 'snow') {
              return (
                <span
                  key={idx}
                  className={`absolute top-0 rounded-full bg-white/85 ${visibilityClass} ${animate ? 'ws-anim' : ''}`}
                  style={{
                    left: `${p.leftPct}%`,
                    width: `${p.size + 1}px`,
                    height: `${p.size + 1}px`,
                    top: animate ? undefined : `${(idx * 17) % 85}%`,
                    ...(animate
                      ? { animation: `ws-snow-fall ${(3.2 + p.durOffset * 3).toFixed(2)}s linear ${p.delay} infinite` }
                      : undefined),
                  }}
                />
              );
            }
            const isDrizzle = precipKind === 'drizzle';
            const isSleet = precipKind === 'sleet';
            const streakH = isDrizzle ? 10 : isSleet ? 11 : 16;
            const dur = (isDrizzle ? 1.35 : 0.85) + p.durOffset;
            return (
              <span
                key={idx}
                className={`absolute top-0 rounded-full ${isSleet ? 'bg-cyan-100/80' : 'bg-sky-200/70'} ${visibilityClass} ${animate ? 'ws-anim' : ''}`}
                style={{
                  left: `${p.leftPct}%`,
                  width: isSleet ? '2px' : '1.5px',
                  height: `${streakH}px`,
                  top: animate ? undefined : `${(idx * 19) % 82}%`,
                  transform: animate ? undefined : 'rotate(10deg)',
                  ...(animate
                    ? { animation: `ws-rain-fall ${dur.toFixed(2)}s linear ${p.delay} infinite` }
                    : undefined),
                }}
              />
            );
          })}
        </div>
      )}

      {/* Soft scrim for WCAG AA text contrast. Inline, not a utility gradient,
          because a theme's light scheme would remap the slate shades to a pale
          surface and leave the foreground text unreadable. */}
      <div
        className="absolute inset-0"
        style={{ background: 'linear-gradient(90deg, rgba(2, 6, 23, 0.68) 0%, rgba(2, 6, 23, 0.38) 50%, rgba(2, 6, 23, 0.55) 100%)' }}
      />
    </div>
  );
}
